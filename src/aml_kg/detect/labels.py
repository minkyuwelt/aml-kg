"""(계좌, 날짜) 라벨. eval.tx_labels를 읽는 유일한 탐지 모듈(safety 규칙: 라벨은 학습·평가 코드만).

세탁 거래 한 건 → (보낸 계좌, 날짜)·(받은 계좌, 날짜) 둘 다 1. 그 외 (계좌, 날짜)는 0.
달러 거래가 없는 (계좌, 날짜)는 특징 표에 행이 없어 모델이 못 본다. 그런 세탁 사건 수를 따로 센다.
"""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.eval.hit_rate import laundering_days

TX_COLUMNS = ("tx_id", "ts", "from_bank", "from_account", "to_bank", "to_account")


def laundering_keys() -> pa.Table:
    """세탁 거래의 (pattern_id, account, day) 행. 창고에서 읽는다."""
    labels = lake.read("eval", "tx_labels")
    return laundering_days(labels, lake.read("aml", "transactions", TX_COLUMNS))


def attach(keys: pa.Table, laundering: pa.Table) -> np.ndarray:
    """특징 표 키(account, day) 순서대로 0/1 라벨."""
    pos = laundering.select(["account", "day"]).group_by(["account", "day"]).aggregate([])
    pos = pos.append_column("y", pa.repeat(pa.scalar(1, pa.int8()), pos.num_rows))
    indexed = keys.append_column("i", pa.array(np.arange(keys.num_rows)))
    hit = indexed.join(pos, ["account", "day"], join_type="inner")
    y = np.zeros(keys.num_rows, dtype=np.int8)
    y[hit["i"].to_numpy()] = 1
    return y


def unreachable_patterns(keys: pa.Table, laundering: pa.Table) -> int:
    """세탁 사건 중 (계좌, 날짜)가 특징 표에 하나도 없는 사건 수(달러 외 거래만인 사건)."""
    have = keys.select(["account", "day"]).join(laundering, ["account", "day"], join_type="inner")
    reachable = set(pc.unique(have["pattern_id"]).to_pylist())
    every = set(pc.unique(laundering["pattern_id"]).to_pylist())
    return len((every - reachable) - {None})  # 사건 번호 없는 세탁 거래는 사건이 아니다
