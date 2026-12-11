"""특징 표: 날짜 조건·판정은 단위, SQL 정의는 Trino에 작은 거래 표를 넣어 손계산과 비교(통합)."""

from datetime import date

import pytest

from aml_kg import features


def test_where_is_true_for_full_and_bounded_for_sample():
    assert features.where(None, 1) == "true"
    assert features.where(date(2022, 9, 1), 1) == "ts < TIMESTAMP '2022-09-02 00:00:00'"


def test_passed_needs_exact_rows_no_nulls_ratio_in_unit_interval():
    ok = {"rows": 5, "null_rows": 0, "ratio_min": 0.0, "ratio_max": 1.0}
    assert features.passed(ok, 5)
    assert not features.passed(ok, 4)
    assert not features.passed({**ok, "null_rows": 1}, 5)
    assert not features.passed({**ok, "ratio_max": 1.5}, 5)
    assert not features.passed({"rows": 0, "null_rows": 0, "ratio_min": 0, "ratio_max": 0}, 0)


@pytest.mark.integration
def test_window_crosses_midnight_like_flink():
    """10:A: 09-01 23:00 송금, 09-02 01:00 9,500 송금, 02:30 수금. 24시간 창에 전날 거래가 든다."""
    conn = features.connect()
    tx = "t_features_tx"
    features.query(conn, f"DROP TABLE IF EXISTS {tx}")
    features.query(
        conn,
        f"""CREATE TABLE {tx} AS SELECT t.*, amount AS amount_paid, amount AS amount_received,
          'US Dollar' AS currency_paid, 'US Dollar' AS currency_received FROM (VALUES
          (TIMESTAMP '2022-09-01 23:00:00', '010', 'A', '011', 'B', DECIMAL '100.00'),
          (TIMESTAMP '2022-09-02 01:00:00', '010', 'A', '011', 'C', DECIMAL '9500.00'),
          (TIMESTAMP '2022-09-02 02:30:00', '011', 'B', '010', 'A', DECIMAL '50.00')
        ) AS t(ts, from_bank, from_account, to_bank, to_account, amount)""",
    )
    try:
        n = features.build(conn, tx=tx, table="t_features")
        rows = {
            (r[0], r[1]): r[2:]
            for r in features.query(conn, "SELECT * FROM t_features ORDER BY account, day")
        }
        assert n == 5  # 10:A 두 날 + 11:B 두 날 + 11:C 하루
    finally:
        features.query(conn, f"DROP TABLE IF EXISTS {tx}")
        features.query(conn, "DROP TABLE IF EXISTS t_features")
    a2 = rows[("10:A", date(2022, 9, 2))]
    assert tuple(map(float, a2[:5])) == (1, 9500, 1, 50, 2)  # 그날 요약
    assert tuple(map(float, a2[5:8])) == (2, 9600, 1)  # 24시간 창: 전날 23:00 송금 포함
    assert abs(a2[8] - 9500 / 9550) < 1e-5  # 2시간 창: 01:00 송금 + 02:30 수금(소수 6자리)
    assert tuple(map(float, rows[("10:A", date(2022, 9, 1))][5:9])) == (1, 100, 0, 1.0)
