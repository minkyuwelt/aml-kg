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


def test_usd_expression_converts_known_currencies_and_zeroes_the_rest():
    sql = features.usd("amount_paid", "currency_paid")
    assert "WHEN 'Euro' THEN 1.17178" in sql and "WHEN 'US Dollar' THEN 1 " in sql
    assert "WHEN 'Bitcoin' THEN 11881.95" in sql  # ADR 0028
    assert sql.endswith("ELSE 0 END AS DECIMAL(18, 2))") and len(features.RATES) == 15


@pytest.mark.integration
def test_window_crosses_midnight_like_flink():
    """10:A: 09-01 23:00 송금, 09-02 01:00 9,500 송금, 02:30 수금, 03:00 8,000유로·0.5비트코인 송금.

    24시간 창에 전날 거래가 든다. 유로는 달러로 환산돼(8,000 × 1.17178 = 9,374.24) 금액과
    "기준 금액 바로 아래"에 들고, 비트코인 0.5개는 5,940.98달러다(ADR 0026·0028).
    A→B(09-01 23:00)가 B→A(09-02 02:30)로 돌아왔다: 그날 두 계좌에 3.5시간, 나머지 -1(ADR 0025).
    """
    conn = features.connect()
    tx = "t_features_tx"
    features.query(conn, f"DROP TABLE IF EXISTS {tx}")
    features.query(
        conn,
        f"""CREATE TABLE {tx} AS SELECT t.*, amount AS amount_paid, amount AS amount_received,
          cur AS currency_paid, cur AS currency_received FROM (VALUES
          (TIMESTAMP '2022-09-01 23:00:00', '010', 'A', '011', 'B', DECIMAL '100.00', 'US Dollar'),
          (TIMESTAMP '2022-09-02 01:00:00', '010', 'A', '011', 'C', DECIMAL '9500.00', 'US Dollar'),
          (TIMESTAMP '2022-09-02 02:30:00', '011', 'B', '010', 'A', DECIMAL '50.00', 'US Dollar'),
          (TIMESTAMP '2022-09-02 03:00:00', '010', 'A', '011', 'D', DECIMAL '8000.00', 'Euro'),
          (TIMESTAMP '2022-09-02 03:00:00', '010', 'A', '011', 'E', DECIMAL '0.50', 'Bitcoin')
        ) AS t(ts, from_bank, from_account, to_bank, to_account, amount, cur)""",
    )
    try:
        n = features.build(conn, tx=tx, table="t_features")
        rows = {
            (r[0], r[1]): r[2:]
            for r in features.query(conn, "SELECT * FROM t_features ORDER BY account, day")
        }
        assert n == 7  # 10:A 두 날 + 11:B 두 날 + 11:C + 11:D + 11:E(비트코인만)
    finally:
        features.query(conn, f"DROP TABLE IF EXISTS {tx}")
        features.query(conn, "DROP TABLE IF EXISTS t_features")
    a2 = rows[("10:A", date(2022, 9, 2))]
    # 요약: 보낸 3건 9,500 + 9,374.24 + 5,940.98, 받은 1건 50, 상대 4, 달러 외 2
    assert tuple(map(float, a2[:6])) == (3, 24815.22, 1, 50, 4, 2)
    # 24시간 창(마지막 03:00 기준): 건수 4, 금액에 전날 100, 9,000~10,000은 달러 1건 + 유로 1건
    assert tuple(map(float, a2[6:9])) == (4, 24915.22, 2)
    assert abs(a2[9] - 24815.22 / 24865.22) < 1e-5  # 2시간 창(01:00~03:00)
    assert tuple(map(float, rows[("10:A", date(2022, 9, 1))][6:10])) == (1, 100, 0, 1.0)
    assert tuple(map(float, rows[("11:D", date(2022, 9, 2))][:6])) == (0, 0, 1, 9374.24, 1, 1)
    assert tuple(map(float, rows[("11:E", date(2022, 9, 2))][:6])) == (0, 0, 1, 5940.98, 1, 1)
    gap = {k: float(v[10]) for k, v in rows.items()}
    back = {("10:A", date(2022, 9, 2)), ("11:B", date(2022, 9, 2))}
    assert gap == {k: 3.5 if k in back else -1.0 for k in rows}
