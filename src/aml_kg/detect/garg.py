"""GARG-AML식 모양 특징(ADR 0012, Deprez 외 2025 식 8). 비교군 2.

계좌마다 2단계 이웃(나, 거래처, 거래처의 거래처)의 블록 밀도 3·크기 3 → 점수(-1~1, 1이 교과서
스머핑) → 거래처들의 점수·차수 요약. 무방향 그래프, 차수 상위 HUB_QUANTILE 허브 제거(논문 5.3절:
Louvain 축소는 세탁 간선 1/3을 지운다). 금액·시간은 보지 않는 기간 전체 계좌 고정값이며 Neo4j
Account.garg_* 에 저장한다. 제거된 허브는 garg_is_hub = 1만 쓰고 나머지는 비워(결측) "0점"과
"허브라서 없음"을 가른다. 1만 계좌마다 체크포인트(data/garg/, 커밋 안 함), --resume으로 잇는다.
"""

import time
from pathlib import Path

import networkx as nx
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
from garg_aml.features import build_features
from garg_aml.measures import UNDIRECTED_COLUMNS, block_measures
from garg_aml.scores import scores_from_measures

from aml_kg import lake
from aml_kg.eval.hit_rate import account_id

HUB_QUANTILE = 0.01
CHUNK = 10_000
CHECKPOINT_DIR = Path("data/garg")
MEASURE_COLUMNS = ("garg_m1", "garg_m2", "garg_m3", "garg_s1", "garg_s2", "garg_s3")
COLUMNS = (
    "garg_score", *MEASURE_COLUMNS,
    "garg_score_min", "garg_score_mean", "garg_score_max", "garg_score_std",
    "garg_degree", "garg_degree_min", "garg_degree_mean", "garg_degree_max", "garg_degree_std",
    "garg_is_hub",
)  # fmt: skip
WRITE = "UNWIND $rows AS r MATCH (a:Account {id: r.id}) SET a += r.props"


def pairs() -> pa.Table:
    """거래 표에서 (보낸 계좌, 받은 계좌) 고유 쌍. 자기 자신에게 보낸 것은 뺀다(대각선).

    (a, b) 순으로 정렬한다. 집계는 돌릴 때마다 행 순서가 달라 GNN 간선 순서가 바뀐다(ADR 0029).
    """
    tx = lake.read("aml", "transactions", ("from_bank", "from_account", "to_bank", "to_account"))
    t = pa.table(
        {"a": account_id(tx["from_bank"], tx["from_account"]),
         "b": account_id(tx["to_bank"], tx["to_account"])}
    )  # fmt: skip
    t = t.filter(pc.not_equal(t["a"], t["b"]))
    return t.group_by(["a", "b"]).aggregate([]).sort_by([("a", "ascending"), ("b", "ascending")])


def build_graph(p: pa.Table) -> tuple[nx.Graph, set[str]]:
    """무방향 그래프와 제거된 허브 집합. 허브 = 차수가 상위 HUB_QUANTILE 경계값보다 큰 계좌.

    패키지의 drop_hubs는 경계값과 같은 계좌도 지워 고른 그래프에서는 전부 지운다. 동률은 남긴다.
    """
    g = nx.Graph()
    g.add_edges_from(zip(p["a"].to_pylist(), p["b"].to_pylist(), strict=True))
    degrees = pd.Series(dict(g.degree()))
    hubs = set(degrees[degrees > degrees.quantile(1 - HUB_QUANTILE)].index)
    g.remove_nodes_from(hubs)
    return g, hubs


def hub_impact(hubs: set[str], laundering: pa.Table) -> tuple[int, int]:
    """허브 제거로 (계좌가 하나라도 빠지는 세탁 사건 수, 전부 빠지는 사건 수). 뒤가 0이어야 정상."""
    rows = laundering.filter(pc.is_valid(laundering["pattern_id"]))
    by = {}
    for pid, acct in zip(rows["pattern_id"].to_pylist(), rows["account"].to_pylist(), strict=True):
        by.setdefault(pid, []).append(acct in hubs)
    touched = sum(any(v) for v in by.values())
    gone = sum(all(v) for v in by.values())
    return touched, gone


def done_nodes() -> set[str]:
    """체크포인트에 이미 있는 계좌."""
    files = sorted(CHECKPOINT_DIR.glob("measures-*.parquet"))
    if not files:
        return set()
    return set(pd.concat(pd.read_parquet(f, columns=["node"]) for f in files)["node"])


def measure(graph: nx.Graph, nodes: list[str], save: bool, progress=None) -> pd.DataFrame:
    """계좌별 블록 밀도·크기. save면 CHUNK마다 parquet로 남긴다."""
    frames = []
    for start in range(0, len(nodes), CHUNK):
        chunk = nodes[start : start + CHUNK]
        rows = [block_measures(graph, n, include_sizes=True) for n in chunk]
        frame = pd.DataFrame(rows, columns=UNDIRECTED_COLUMNS)
        frame.insert(0, "node", chunk)
        if save:
            CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
            frame.to_parquet(CHECKPOINT_DIR / f"measures-{int(time.time() * 1000)}.parquet")
        frames.append(frame)
        if progress:
            progress(len(chunk))
    return pd.concat(frames) if frames else pd.DataFrame(columns=["node", *UNDIRECTED_COLUMNS])


def all_measures() -> pd.DataFrame:
    files = sorted(CHECKPOINT_DIR.glob("measures-*.parquet"))
    return pd.concat(pd.read_parquet(f) for f in files).drop_duplicates("node")


def features(graph: nx.Graph, measures: pd.DataFrame, hubs: set[str] = frozenset()) -> pd.DataFrame:
    """점수(식 8) + 밀도·크기 + 거래처 요약 + 허브 표시 = COLUMNS 17열, 계좌가 인덱스.

    허브 행은 garg_is_hub = 1이고 나머지 16열은 NaN(XGBoost는 결측을 따로 분기한다).
    """
    scores = scores_from_measures(measures)
    f = build_features(graph, scores)
    m = measures.set_index("node")[UNDIRECTED_COLUMNS]
    m.columns = MEASURE_COLUMNS
    out = pd.concat([f, m], axis=1)
    out.columns = [
        c.replace("GARGAML", "garg_score").replace("degree", "garg_degree") for c in out.columns
    ]
    out["garg_is_hub"] = 0.0
    hub_rows = pd.DataFrame({"garg_is_hub": 1.0}, index=sorted(hubs))
    return pd.concat([out, hub_rows])[list(COLUMNS)].astype("float64")


def write(driver, feats: pd.DataFrame) -> int:
    """Neo4j Account에 garg_* 속성으로(NaN은 빼서 속성 없음 = 결측). 계좌 수를 돌려준다."""
    records = [
        {"id": i, "props": {k: v for k, v in r.items() if v == v}}
        for i, r in zip(feats.index, feats.to_dict("records"), strict=True)
    ]
    for start in range(0, len(records), CHUNK):
        driver.execute_query(WRITE, rows=records[start : start + CHUNK])
    return len(records)
