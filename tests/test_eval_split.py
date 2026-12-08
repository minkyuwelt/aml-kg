"""시간 분할 규칙(ADR 0007·0009): 경계 포함, 걸친 사건, 패턴별 집계, 경보 예산."""

from datetime import datetime

import pyarrow as pa

from aml_kg.eval.split import EVAL_START, split

TS = pa.timestamp("us")


def ts(day: int, hour: int = 0) -> datetime:
    return datetime(2022, 9, day, hour)


def tables():
    # 사건 1 = tx 1,2 (학습만) · 사건 2 = tx 3(07일), 4(08일 00시 = 평가, 경계 포함) → 걸침
    # 사건 3 = tx 5 (평가) · tx 6 = 라벨 0
    labels = pa.table(
        {
            "tx_id": pa.array([1, 2, 3, 4, 5, 6], pa.int64()),
            "is_laundering": [True, True, True, True, True, False],
            "pattern_id": pa.array([1, 1, 2, 2, 3, None], pa.int32()),
        }
    )
    patterns = pa.table(
        {
            "pattern_id": pa.array([1, 2, 3], pa.int32()),
            "pattern_type": ["FAN-OUT", "CYCLE", "FAN-OUT"],
        }
    )
    tx_ts = pa.table(
        {
            "tx_id": pa.array([1, 2, 3, 4, 5, 6], pa.int64()),
            "ts": pa.array([ts(1), ts(2), ts(7, 23), ts(8), ts(10), ts(18)], TS),
        }
    )
    return labels, patterns, tx_ts


def test_boundary_and_counts() -> None:
    s = split(*tables())
    assert datetime(2022, 9, 8) == EVAL_START
    assert (s.train_tx, s.eval_tx) == (3, 3)
    assert (s.train_laundering, s.eval_laundering) == (3, 2)


def test_patterns_in_eval_and_straddling() -> None:
    s = split(*tables())
    rows = {r["pattern_id"]: r for r in s.patterns.to_pylist()}
    assert [rows[i]["in_eval"] for i in (1, 2, 3)] == [False, True, True]
    assert [rows[i]["straddles"] for i in (1, 2, 3)] == [False, True, False]
    assert (rows[2]["n_train"], rows[2]["n_eval"]) == (1, 1)


def test_by_type_and_budgets() -> None:
    s = split(*tables())
    by_type = {r["pattern_type"]: r for r in s.by_type().to_pylist()}
    assert (by_type["FAN-OUT"]["patterns"], by_type["FAN-OUT"]["eval_patterns"]) == (2, 1)
    assert by_type["CYCLE"]["straddling"] == 1
    assert s.budgets == {0.5: 1, 1: 2, 2: 4, 4: 8}
