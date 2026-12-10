"""재생기 변환 규칙 고정: 시간순 출력, tx_id=행 번호, 은행 코드 문자열, 금액 원문, 라벨 제거."""

from pathlib import Path

import pytest

from aml_kg.replay.reader import HEADER, read_tx, to_tx

SAMPLE = (
    ",".join(HEADER)
    + """
2022/09/01 00:20,010,8000EBD30,010,8000EBD30,3697.34,US Dollar,3697.34,US Dollar,Reinvestment,0
2022/09/01 00:20,03208,8000F4580,001,8000F5340,0.01,US Dollar,0.01,US Dollar,Cheque,0
2022/09/03 14:02,011,8000EBD30,022,8000F5340,9800.00,Euro,10500.50,US Dollar,ACH,1
"""
)


@pytest.fixture
def csv(tmp_path: Path) -> Path:
    p = tmp_path / "trans.csv"
    p.write_text(SAMPLE)
    return p


def test_first_row_matches_contract(csv: Path) -> None:
    tx = next(read_tx(csv))
    assert tx == {
        "tx_id": 1,
        "ts": "2022-09-01T00:20:00",
        "from_bank": "010",
        "from_account": "8000EBD30",
        "to_bank": "010",
        "to_account": "8000EBD30",
        "amount_paid": "3697.34",
        "currency_paid": "US Dollar",
        "amount_received": "3697.34",
        "currency_received": "US Dollar",
        "channel": "Reinvestment",
    }


def test_label_never_leaves_reader(csv: Path) -> None:
    for tx in read_tx(csv):
        assert "is_laundering" not in tx
        assert "Is Laundering" not in tx
    laundering = to_tx(3, SAMPLE.splitlines()[3].split(","))
    assert set(laundering) == set(next(read_tx(csv)))  # 라벨 1인 행도 같은 11필드


def test_bank_code_keeps_leading_zero_and_amounts_stay_text(csv: Path) -> None:
    rows = list(read_tx(csv))
    assert rows[1]["from_bank"] == "03208"
    assert rows[2]["amount_paid"] == "10500.50" and rows[2]["currency_paid"] == "US Dollar"
    assert rows[2]["amount_received"] == "9800.00" and rows[2]["currency_received"] == "Euro"


def test_start_and_limit(csv: Path) -> None:
    assert [tx["tx_id"] for tx in read_tx(csv, start=2)] == [2, 3]
    assert [tx["tx_id"] for tx in read_tx(csv, start=1, limit=2)] == [1, 2]
    assert [tx["tx_id"] for tx in read_tx(csv, start=3, limit=1)] == [3]


def test_rows_come_out_in_time_order_keeping_row_numbers(tmp_path: Path) -> None:
    lines = SAMPLE.splitlines()
    p = tmp_path / "shuffled.csv"
    p.write_text("\n".join([lines[0], lines[3], lines[1], lines[2]]) + "\n")  # 늦은 행이 먼저
    rows = list(read_tx(p))
    assert [tx["ts"] for tx in rows] == sorted(tx["ts"] for tx in rows)
    assert [tx["tx_id"] for tx in rows] == [2, 3, 1]  # 같은 분(00:20) 두 행은 파일 순서 유지


def test_wrong_header_fails_fast(tmp_path: Path) -> None:
    p = tmp_path / "bad.csv"
    p.write_text(",".join(HEADER[:-1]) + "\nx\n")
    with pytest.raises(ValueError, match="머리글"):
        next(read_tx(p))
