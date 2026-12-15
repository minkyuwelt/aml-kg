"""GARG 특징(ADR 0012): 교과서 스머핑 1점, 허브 집계, 17열(허브는 표시 + 결측). 장난감 그래프."""

import networkx as nx
import pyarrow as pa

from aml_kg.detect import garg


def smurf() -> nx.Graph:
    # A → m1, m2, m3 → B. A와 B는 직접 거래 없음, m끼리도 없음. 곁가지 x-y(점수 비교용).
    return nx.Graph(
        [("A", "m1"), ("A", "m2"), ("A", "m3"), ("m1", "B"), ("m2", "B"), ("m3", "B"), ("x", "y")]
    )


def test_pure_smurfing_scores_one_and_hubs_are_flagged_with_nan():
    g = smurf()
    f = garg.features(g, garg.measure(g, list(g.nodes), save=False), hubs={"HUB"})
    assert tuple(f.columns) == garg.COLUMNS and len(f) == g.number_of_nodes() + 1
    assert f.loc["A", "garg_score"] == 1.0 and f.loc["A", "garg_degree"] == 3
    assert f.loc["A", "garg_m2"] == 1.0 and f.loc["A", "garg_m3"] == 0.0
    assert f["garg_score"].dropna().between(-1, 1).all()
    assert f.loc["A", "garg_is_hub"] == 0 and f.loc["HUB", "garg_is_hub"] == 1
    assert f.loc["HUB", list(garg.COLUMNS[:-1])].isna().all()


def test_build_graph_drops_only_degrees_above_the_quantile():
    even = pa.table({"a": [f"a{i}" for i in range(50)], "b": [f"b{i}" for i in range(50)]})
    g, hubs = garg.build_graph(even)
    assert hubs == set() and g.number_of_nodes() == 100  # 전부 차수 1이면 허브 없음
    a = ["H"] * 30 + [f"a{i}" for i in range(70)]
    b = [f"h{i}" for i in range(30)] + [f"b{i}" for i in range(70)]
    skewed = pa.table({"a": a, "b": b})
    g, hubs = garg.build_graph(skewed)
    assert hubs == {"H"} and "H" not in g


def test_hub_impact_counts_touched_and_gone_patterns():
    laundering = pa.table(
        {"pattern_id": pa.array([1, 1, 2, 2, None], pa.int32()),
         "account": ["A", "m1", "H", "H2", "A"]}
    )  # fmt: skip
    assert garg.hub_impact({"A", "H", "H2"}, laundering) == (
        2,
        1,
    )  # 사건 1은 A만, 사건 2는 전부 허브
