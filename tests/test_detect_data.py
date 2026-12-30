"""학습 행렬과 거래 쌍의 순서(ADR 0029): 입력 순서가 달라도 결과가 같아야 한다. 외부 서비스 없음."""

from datetime import date

import numpy as np
import pyarrow as pa

from aml_kg.detect import data, garg


def feats(order: list[int]) -> pa.Table:
    rows = [
        ("1:B", date(2022, 9, 2), 2.0),
        ("1:A", date(2022, 9, 9), 3.0),
        ("1:A", date(2022, 9, 1), 1.0),
    ]
    cols = {c: [rows[i][2] for i in order] for c in data.TABLE_COLUMNS}
    return pa.table(
        {
            "account": [rows[i][0] for i in order],
            "day": pa.array([rows[i][1] for i in order], pa.date32()),
            **cols,
        }
    )


def graph() -> pa.Table:
    return pa.table({"account": ["1:B", "1:A"], "pagerank": [0.2, 0.1], "community_size": [4, 3]})


class Driver:
    def close(self) -> None:
        pass


def load(monkeypatch, order: list[int]) -> data.Matrix:
    monkeypatch.setattr(data.lake, "read", lambda *a, **k: feats(order))
    monkeypatch.setattr(data.store, "connect", Driver)
    monkeypatch.setattr(data, "graph_features", lambda driver: graph())
    return data.load(with_graph=True)


def test_load_rows_are_sorted_by_account_and_day_whatever_the_input_order(monkeypatch):
    a, b = load(monkeypatch, [0, 1, 2]), load(monkeypatch, [2, 0, 1])
    assert a.keys["account"].to_pylist() == ["1:A", "1:A", "1:B"]
    assert a.keys["day"].to_pylist() == [date(2022, 9, 1), date(2022, 9, 9), date(2022, 9, 2)]
    assert a.keys.equals(b.keys) and np.array_equal(a.x, b.x)
    # 첫 열은 특징 값(1, 3, 2), 끝 두 열은 계좌로 붙인 pagerank·community_size
    assert a.x[:, 0].tolist() == [1.0, 3.0, 2.0]
    assert a.x[:, -2:].tolist() == [[0.1, 3.0], [0.1, 3.0], [0.2, 4.0]]
    assert a.is_eval.tolist() == [False, True, False]


def test_pairs_are_unique_sorted_and_without_self_loops(monkeypatch):
    def tx(order: list[int]) -> pa.Table:
        rows = [("02", "B", "01", "A"), ("01", "A", "02", "B"), ("01", "A", "01", "A"),
                ("01", "A", "02", "B"), ("01", "A", "03", "C")]  # fmt: skip
        names = ("from_bank", "from_account", "to_bank", "to_account")
        return pa.table({n: [rows[i][j] for i in order] for j, n in enumerate(names)})

    out = []
    for order in ([0, 1, 2, 3, 4], [4, 3, 2, 1, 0]):
        monkeypatch.setattr(garg.lake, "read", lambda *a, order=order, **k: tx(order))
        out.append(garg.pairs())
    assert out[0].equals(out[1])
    assert list(zip(out[0]["a"].to_pylist(), out[0]["b"].to_pylist(), strict=True)) == [
        ("1:A", "2:B"), ("1:A", "3:C"), ("2:B", "1:A"),
    ]  # fmt: skip
