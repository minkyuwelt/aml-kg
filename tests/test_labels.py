"""라벨 적재기 규칙: tx_id=행 번호(재생기와 같음), 10열 키 매칭, 겹침·애매함, 라벨은 eval에만."""

from pathlib import Path

import pytest

from aml_kg.labels.match import Match, read_trans
from aml_kg.labels.patterns import read_patterns
from aml_kg.replay.reader import HEADER, read_tx

R1 = "2022/09/01 00:06,021174,800737690,012,80011F990,2848.96,Euro,2848.96,Euro,ACH"
R2 = "2022/09/01 00:20,010,8000EBD30,010,8000EBD30,3697.34,US Dollar,3697.34,US Dollar,Reinvestment"
R3 = "2022/09/03 14:02,011,8000EBD30,022,8000F5340,9800.00,Euro,10500.50,US Dollar,ACH"
R4 = "2022/09/02 09:00,001,A,002,B,1.00,Euro,1.00,Euro,Cash"  # Patterns에만 있고 Trans에 없음

TRANS = (
    ",".join(HEADER)
    + "\n"
    + "\n".join([R1 + ",1", R2 + ",0", R3 + ",1", R3 + ",1", R1 + ",1"])
    + "\n"
)
# 행 번호: 1=R1(사건1) 2=R2(정상) 3,4=R3(사건2, 같은 키 두 행) 5=R1(사건1과 같은 키, 겹침)
PATTERNS = f"""BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Max 16-degree Fan-Out
{R1},1
END LAUNDERING ATTEMPT - FAN-OUT

BEGIN LAUNDERING ATTEMPT - CYCLE:  Max 8 hops
{R3},1
{R4},1
END LAUNDERING ATTEMPT - CYCLE
"""


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    t, p = tmp_path / "trans.csv", tmp_path / "patterns.txt"
    t.write_text(TRANS)
    p.write_text(PATTERNS)
    return t, p


def test_patterns_parser(files: tuple[Path, Path]) -> None:
    pat = read_patterns(files[1])
    assert pat["pattern_id"].to_pylist() == [1, 2, 2]
    assert pat["pattern_type"].to_pylist() == ["FAN-OUT", "CYCLE", "CYCLE"]
    assert pat["from_bank"].to_pylist() == ["021174", "011", "001"]
    assert "is_laundering" not in pat.column_names


def test_patterns_parser_rejects_line_outside_block(tmp_path: Path) -> None:
    p = tmp_path / "bad.txt"
    p.write_text(R1 + ",1\n")
    with pytest.raises(ValueError, match="BEGIN 밖"):
        read_patterns(p)


def test_tx_id_matches_replayer_row_numbers(files: tuple[Path, Path]) -> None:
    trans = read_trans(files[0])
    # 재생기는 시간순으로 내지만 tx_id는 둘 다 파일 행 번호
    assert sorted(trans["tx_id"].to_pylist()) == sorted(tx["tx_id"] for tx in read_tx(files[0]))
    assert trans["from_bank"].to_pylist()[1] == "010"  # 문자열 유지, 앞 0 보존
    assert trans["amount_paid"].to_pylist()[2] == "10500.50"


def test_match_assigns_patterns_and_reports(files: tuple[Path, Path]) -> None:
    m = Match(read_trans(files[0]), read_patterns(files[1]))
    assert not m.ambiguous
    labels = m.tx_labels.to_pylist()
    assert [r["is_laundering"] for r in labels] == [True, False, True, True, True]
    assert [r["pattern_id"] for r in labels] == [1, None, 2, 2, 1]  # 겹친 라벨 1 행은 모두 귀속
    assert m.report["못 찾은 줄"] == 1  # R4
    assert m.report["여러 행과 겹친 줄"] == 2  # R1, R3
    assert m.report["사건 없는 라벨 1 거래"] == 0
    pats = m.patterns.to_pylist()
    assert [(p["pattern_id"], p["pattern_type"], p["tx_count"]) for p in pats] == [
        (1, "FAN-OUT", 1),
        (2, "CYCLE", 2),
    ]
    assert (
        str(pats[1]["ts_start"]) == "2022-09-02 09:00:00"
        and str(pats[1]["ts_end"]) == "2022-09-03 14:02:00"
    )


def test_orphan_label_counted(tmp_path: Path, files: tuple[Path, Path]) -> None:
    t = tmp_path / "t2.csv"
    t.write_text(",".join(HEADER) + "\n" + R1 + ",1\n" + R2 + ",1\n")
    m = Match(read_trans(t), read_patterns(files[1]))
    assert m.report["사건 없는 라벨 1 거래"] == 1
    assert m.tx_labels["pattern_id"].to_pylist() == [1, None]


def test_unlabeled_hit_is_ambiguous(tmp_path: Path, files: tuple[Path, Path]) -> None:
    t = tmp_path / "t3.csv"
    t.write_text(",".join(HEADER) + "\n" + R1 + ",1\n" + R1 + ",0\n")
    m = Match(read_trans(t), read_patterns(files[1]))
    assert m.ambiguous and m.report["라벨 0인데 사건에 걸린 거래"] == 1
    assert m.tx_labels["pattern_id"].to_pylist() == [None, None]
    assert m.tx_labels["is_laundering"].to_pylist() == [True, False]  # 라벨 자체는 그대로 쓴다


def test_labels_stay_out_of_the_stream() -> None:
    """ADR 0006: 라벨은 계약·Flink 잡·재생기에 없고, 재생기는 라벨 모듈을 import하지 않는다."""
    import aml_kg.replay.cli as replay_cli
    import aml_kg.replay.reader as replay_reader

    for mod in (replay_cli, replay_reader):
        assert "aml_kg.labels" not in Path(mod.__file__).read_text()
    for sql in Path("infra/flink/jobs").glob("*.sql"):
        assert "is_laundering" not in sql.read_text().lower()
    contract = Path("docs/architecture.md").read_text().split("### 5.1")[1].split("### 5.2")[0]
    assert "is_laundering" not in contract
