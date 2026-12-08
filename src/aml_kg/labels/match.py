"""Trans CSV를 통째로 읽어 라벨 표를 만들고, Patterns 거래 줄을 Trans 행과 맞춘다.

tx_id = CSV 행 번호(머리글 제외, 1부터). 재생기(aml_kg.replay.reader)와 같은 규칙이어야 조인이 된다.
매칭 키 = 10열 내용 전체(schema.KEY_COLUMNS). 같은 키의 Trans 행이 여럿이면:
  - 전부 라벨 1이면 모두 그 사건에 붙인다(데이터 생성 방식상 같은 사건으로 본다).
  - 라벨 0이 섞이거나 한 행이 두 사건에 걸리면 애매하다. pattern_id를 비우고 patterns는 보류.
"""

from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

from aml_kg.labels.schema import KEY_COLUMNS, LABEL_COLUMN, PATTERNS, TS_FORMAT, TX_LABELS
from aml_kg.replay.reader import read_tx

COLUMNS = [*KEY_COLUMNS, LABEL_COLUMN]
SEP = "\x1f"


def read_trans(path: Path) -> pa.Table:
    """Trans CSV 전체. 전부 문자열(금액·은행 코드 원문) + tx_id. 머리글은 재생기 리더가 검사."""
    next(read_tx(path, limit=1))
    table = pacsv.read_csv(
        path,
        read_options=pacsv.ReadOptions(column_names=COLUMNS, skip_rows=1),
        convert_options=pacsv.ConvertOptions(column_types=dict.fromkeys(COLUMNS, pa.string())),
    )
    return table.append_column("tx_id", pa.array(range(1, table.num_rows + 1), pa.int64()))


def _key(table: pa.Table) -> pa.Array:
    return pc.binary_join_element_wise(*[table[c] for c in KEY_COLUMNS], SEP)


@dataclass
class Match:
    tx_labels: pa.Table
    patterns: pa.Table
    report: dict[str, int]
    ambiguous: bool  # True면 patterns·pattern_id는 믿을 수 없다

    def __init__(self, trans: pa.Table, patterns: pa.Table) -> None:
        pat = patterns.append_column("key", _key(patterns))
        tx = pa.table(
            {
                "key": _key(trans),
                "tx_id": trans["tx_id"],
                "is_laundering": pc.equal(trans[LABEL_COLUMN], "1"),
            }
        )
        hits = tx.join(pat.select(["key", "pattern_id", "line_no"]), keys="key", join_type="inner")

        per_line = hits.group_by("line_no").aggregate([("tx_id", "count")])
        multi = pc.sum(pc.greater(per_line["tx_id_count"], 1)).as_py() or 0
        unlabeled = pc.sum(pc.invert(hits["is_laundering"])).as_py() or 0
        per_tx = hits.group_by("tx_id").aggregate([("pattern_id", "count_distinct")])
        two_patterns = pc.sum(pc.greater(per_tx["pattern_id_count_distinct"], 1)).as_py() or 0
        self.ambiguous = bool(unlabeled or two_patterns)

        laundering = pc.sum(tx["is_laundering"]).as_py() or 0
        matched_tx = per_tx.num_rows
        self.report = {
            "거래 행": trans.num_rows,
            "라벨 1 거래": laundering,
            "사건": pc.max(patterns["pattern_id"]).as_py() or 0,
            "사건 거래 줄": patterns.num_rows,
            "못 찾은 줄": patterns.num_rows - per_line.num_rows,
            "여러 행과 겹친 줄": multi,
            "라벨 0인데 사건에 걸린 거래": unlabeled,
            "두 사건에 걸린 거래": two_patterns,
            "사건 없는 라벨 1 거래": laundering - (matched_tx - unlabeled),
        }

        if self.ambiguous:
            pattern_id = pa.nulls(tx.num_rows, pa.int32())
        else:
            # 한 거래 = 사건 하나이므로 tx_id별 pattern_id는 유일하다. 그 값을 Trans 쪽에 붙인다.
            one = hits.group_by("tx_id").aggregate([("pattern_id", "min")])
            one = one.rename_columns(["tx_id", "pattern_id"])
            pattern_id = tx.select(["tx_id"]).join(one, keys="tx_id", join_type="left outer")
            pattern_id = pattern_id.sort_by("tx_id")["pattern_id"]
        self.tx_labels = pa.table(
            {"tx_id": tx["tx_id"], "is_laundering": tx["is_laundering"], "pattern_id": pattern_id},
            schema=TX_LABELS,
        )

        ts = pc.strptime(patterns["ts"], format=TS_FORMAT, unit="us")
        agg = (
            patterns.append_column("ts_parsed", ts)
            .group_by(["pattern_id", "pattern_type"])
            .aggregate([("line_no", "count"), ("ts_parsed", "min"), ("ts_parsed", "max")])
            .sort_by("pattern_id")
        )
        self.patterns = agg.rename_columns(PATTERNS.names).cast(PATTERNS)
