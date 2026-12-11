"""적중률@예산(ADR 0009): 손으로 센 값과 같아야 한다."""

from datetime import date, datetime

import pyarrow as pa

from aml_kg.eval import hit_rate
from aml_kg.eval.split import split

TS = pa.timestamp("us")


def ts(day: int, hour: int = 0) -> datetime:
    return datetime(2022, 9, day, hour)


def fixtures():
    # 사건 1 = tx 1(학습) · 사건 2 = tx 2(07일, 학습) + tx 3(08일) → 걸침 · 사건 3 = tx 4(10일)
    # 사건 4 = tx 5(12일) · tx 6 = 라벨 0(평가). 평가 라벨 1 거래 3건 → 예산 0.5/1/2/4배 = 1/3/6/12
    labels = pa.table(
        {
            "tx_id": pa.array([1, 2, 3, 4, 5, 6], pa.int64()),
            "is_laundering": [True, True, True, True, True, False],
            "pattern_id": pa.array([1, 2, 2, 3, 4, None], pa.int32()),
        }
    )
    patterns = pa.table(
        {
            "pattern_id": pa.array([1, 2, 3, 4], pa.int32()),
            "pattern_type": ["FAN-OUT", "CYCLE", "FAN-OUT", "CYCLE"],
        }
    )
    tx = pa.table(
        {
            "tx_id": pa.array([1, 2, 3, 4, 5, 6], pa.int64()),
            "ts": pa.array([ts(1), ts(7), ts(8, 9), ts(10), ts(12), ts(11)], TS),
            "from_bank": ["010", "010", "010", "020", "020", "030"],
            "from_account": ["A", "B", "B", "C", "D", "Z"],
            "to_bank": ["0011", "0011", "0011", "020", "020", "030"],
            "to_account": ["X", "X", "Y", "C2", "D2", "Z2"],
        }
    )
    return labels, patterns, tx


def alerts(rows: list[tuple[str, int, float]]) -> pa.Table:
    return pa.table(
        {
            "account": [r[0] for r in rows],
            "alert_date": pa.array([date(2022, 9, r[1]) for r in rows], pa.date32()),
            "score": pa.array([r[2] for r in rows], pa.float64()),
        }
    )


def test_laundering_days_strips_bank_zeros_and_expands_both_sides():
    labels, _, tx = fixtures()
    days = hit_rate.laundering_days(labels, tx).to_pylist()
    assert len(days) == 10  # 세탁 거래 5건 × 양쪽
    assert {"pattern_id": 2, "account": "10:B", "day": date(2022, 9, 8)} in days
    assert {"pattern_id": 2, "account": "11:Y", "day": date(2022, 9, 8)} in days


def test_select_takes_top_n_in_eval_period_only():
    a = alerts([("10:A", 1, 0.99), ("20:C", 10, 0.5), ("20:D", 12, 0.9), ("30:Z", 11, 0.7)])
    top = hit_rate.select(a, 2)["account"].to_pylist()
    assert top == ["20:D", "30:Z"]  # 09-01 경보는 학습 기간이라 제외


def test_report_matches_hand_count():
    labels, patterns, tx = fixtures()
    s = split(labels, patterns, tx.select(["tx_id", "ts"]))
    days = hit_rate.laundering_days(labels, tx)
    # 받은 계좌로 사건 3 적중, 사건 4는 날짜가 달라 빗나감, 사건 2(걸침)는 보낸 계좌로 적중
    a = alerts([("20:C2", 10, 0.9), ("20:D", 13, 0.8), ("10:B", 8, 0.7), ("30:Z", 11, 0.6)])
    r = hit_rate.report(s, a, days)
    main = {row["pattern_type"]: (row["hit"], row["eval"]) for row in r["main"]}
    assert main == {"CYCLE": (0, 1), "FAN-OUT": (1, 1), "전체": (1, 2)}  # 걸친 사건 2 제외
    full = {row["pattern_type"]: (row["hit"], row["eval"]) for row in r["all"]}
    assert full == {"CYCLE": (1, 2), "FAN-OUT": (1, 1), "전체": (2, 3)}
    # 예산 0.5배 = 1건: 상위 1건(20:C2)만 → 사건 3만 적중
    assert (r["budgets"][0.5]["hit"], r["budgets"][2]["hit"]) == (1, 1)


def test_wilson_bounds():
    low, high = hit_rate.wilson(1, 2)
    assert 0.0 < low < 0.5 < high < 1.0
    assert hit_rate.wilson(0, 0) == (0.0, 1.0)
    assert hit_rate.wilson(5, 5)[1] == 1.0


def test_misses_separates_unreachable_from_low_score():
    labels, patterns, tx = fixtures()
    tx = tx.append_column("currency_paid", pa.array(["US Dollar"] * 5 + ["Euro"]))
    tx = tx.append_column(
        "currency_received",
        pa.array(["US Dollar", "US Dollar", "US Dollar", "Euro", "Euro", "Euro"]),
    )
    s = split(labels, patterns, tx.select(["tx_id", "ts"]))
    days = hit_rate.laundering_days(labels, tx)
    # 예산 6건이라 경보 전부 선택. 사건 3(20:C)·2(10:B, 걸침) 적중, 사건 4(20:D)는 경보 없음
    a = alerts([("20:C", 10, 0.9), ("10:B", 8, 0.1)])
    feats = pa.table(
        {
            "account": ["20:C", "10:B"],
            "day": pa.array([date(2022, 9, 10), date(2022, 9, 8)], pa.date32()),
        }
    )
    rows = hit_rate.misses(s, a, days, feats, hit_rate.usd_tx(labels, tx))
    by_id = {r["pattern_id"]: r for r in rows}
    assert set(by_id) == {4}  # 사건 2는 10:B 09-08 경보로 적중, 사건 3 적중
    assert by_id[4]["feature_rows"] == 0 and by_id[4]["best_score"] is None  # 시험지에 없음
    assert (by_id[4]["tx"], by_id[4]["usd_tx"]) == (1, 1)


def test_misses_reports_best_rank_when_scored_low():
    labels, patterns, tx = fixtures()
    tx = tx.append_column("currency_paid", pa.array(["US Dollar"] * 6))
    tx = tx.append_column("currency_received", pa.array(["US Dollar"] * 6))
    s = split(labels, patterns, tx.select(["tx_id", "ts"]))
    days = hit_rate.laundering_days(labels, tx)
    # 예산 6건보다 많은 경보 7건. 사건 4의 20:D 09-12는 점수 최하위(7등)라 예산 밖
    a = alerts([(f"99:{i}", 9, 0.9 - i / 100) for i in range(6)] + [("20:D", 12, 0.01)])
    feats = pa.table({"account": ["20:D"], "day": pa.array([date(2022, 9, 12)], pa.date32())})
    rows = {
        r["pattern_id"]: r for r in hit_rate.misses(s, a, days, feats, hit_rate.usd_tx(labels, tx))
    }
    assert rows[4]["feature_rows"] == 1 and rows[4]["best_rank"] == 7
