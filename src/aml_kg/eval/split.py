"""시간 분할과 경보 예산(ADR 0007·0009). 결과를 보기 전에 고정한 상수와 순수 함수.

학습 = ts < EVAL_START, 평가 = 그 이후 전부(09-18 꼬리 포함). 사건은 평가 기간에 라벨 1 거래가
하나라도 있으면 평가 사건이고, 양쪽에 다 있으면 "걸친 사건"으로 따로 센다.
경보 예산 N = 평가 기간 라벨 1 거래 수 × BUDGET_MULTIPLIERS(기본 2배, 나머지는 보조 표).
구간 경계(ADR 0011)는 평가 기간 앞쪽(보정, < CHECK_START)에서 정하고,
CHECK_START부터 새로 시작한 사건(확인)에서 놓침 0을 본다(ADR 0027).
"""

from dataclasses import dataclass
from datetime import datetime

import pyarrow as pa
import pyarrow.compute as pc

EVAL_START = datetime(2022, 9, 8)
# 8단계: 보정 09-08~09 / 확인 09-10~. 규칙: 평가 기간에 시작한 사건이 경계 앞뒤로 각각 40개 이상인
# 가장 늦은 날(69 / 44개, ADR 0027, docs/runs/2026-12-30-check-split-mac.md).
# 처음 값은 09-12였다(그 뒤에 시작한 사건 5개)
CHECK_START = datetime(2022, 9, 10)
BUDGET_MULTIPLIERS = (0.5, 1, 2, 4)
MAIN_BUDGET = 2
DEFAULT_MODEL = "xgb_gnn"  # 채택 규칙(ADR 0012 6항) 통과로 교체(ADR 0013). 전은 xgb_graph


@dataclass(frozen=True)
class Split:
    train_tx: int
    eval_tx: int
    train_laundering: int
    eval_laundering: int
    patterns: pa.Table  # pattern_id, pattern_type, n_train, n_eval, in_eval, straddles

    @property
    def budgets(self) -> dict[float, int]:
        return {m: int(self.eval_laundering * m) for m in BUDGET_MULTIPLIERS}

    def by_type(self) -> pa.Table:
        """pattern_type별 사건 수 / 평가 사건 수 / 걸친 사건 수."""
        return (
            self.patterns.group_by("pattern_type")
            .aggregate([("pattern_id", "count"), ("in_eval", "sum"), ("straddles", "sum")])
            .rename_columns(["pattern_type", "patterns", "eval_patterns", "straddling"])
            .sort_by("pattern_type")
        )


def split(labels: pa.Table, patterns: pa.Table, tx_ts: pa.Table) -> Split:
    """세 표를 tx_id·pattern_id로 이어 구간별 수와 사건별 평가 포함 여부를 낸다."""
    rows = labels.join(tx_ts, "tx_id")
    is_eval = pc.greater_equal(rows["ts"], pa.scalar(EVAL_START, pa.timestamp("us")))
    rows = rows.append_column("is_eval", is_eval)
    laundering = rows.filter(rows["is_laundering"])
    n_eval = pc.sum(is_eval).as_py()
    per_pattern = (
        laundering.filter(pc.is_valid(laundering["pattern_id"]))
        .group_by("pattern_id")
        .aggregate([("is_eval", "sum"), ("is_eval", "count")])
    )
    n_eval_col = per_pattern["is_eval_sum"]
    n_train_col = pc.subtract(per_pattern["is_eval_count"], n_eval_col)
    per_pattern = pa.table(
        {
            "pattern_id": per_pattern["pattern_id"],
            "n_train": n_train_col,
            "n_eval": n_eval_col,
            "in_eval": pc.greater(n_eval_col, 0),
            "straddles": pc.and_(pc.greater(n_eval_col, 0), pc.greater(n_train_col, 0)),
        }
    )
    per_pattern = patterns.select(["pattern_id", "pattern_type"]).join(per_pattern, "pattern_id")
    return Split(
        train_tx=rows.num_rows - n_eval,
        eval_tx=n_eval,
        train_laundering=laundering.num_rows - pc.sum(laundering["is_eval"]).as_py(),
        eval_laundering=pc.sum(laundering["is_eval"]).as_py(),
        patterns=per_pattern.sort_by("pattern_id"),
    )
