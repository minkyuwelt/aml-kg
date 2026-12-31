"""학습·점수용 행렬. 특징 표(aml.account_day_features)에 Neo4j 그래프 속성을 붙이고 시간으로 나눈다.

그래프 속성은 계좌 단위라 특징 표에 복사하지 않고 여기서 붙인다. 커뮤니티는 번호가 돌릴 때마다
바뀌므로 크기(community_size)만 쓴다. 라벨은 이 모듈이 아니라 labels.py가 붙인다.
"""

import logging
from collections import Counter
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.detect import garg
from aml_kg.eval.split import EVAL_START
from aml_kg.graph import store

logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)  # 속성 없음 경고는 메시지로 대신

TABLE = "account_day_features"
DAY_COLUMNS = (
    "cnt_out_day", "sum_out_day", "cnt_in_day", "sum_in_day", "n_counterparties_day",
    "cnt_non_usd_day", "cnt_24h", "sum_24h", "cnt_under_threshold_24h", "rapid_out_ratio_2h",
)  # fmt: skip
# 되돌아온 돈(ADR 0025). GNN의 계좌 특징(DAY_COLUMNS의 기간 합)에는 넣지 않는다: -1은 더할 수 없다
TABLE_COLUMNS = (*DAY_COLUMNS, "roundtrip_gap_h")
GRAPH_COLUMNS = ("pagerank", "community_size")
GNN_HIDDEN = 32  # detect/gnn.py가 쓴다. 여기 두는 이유: torch 없이도 열 이름을 알기 위해
GNN_COLUMNS = (*(f"gnn_{i}" for i in range(GNN_HIDDEN)), "gnn_score")
# 평균하는 GNN 수(ADR 0031). 센 값: seed 15개를 K개씩 묶어 🟢 폭 3%p·적중 폭 2건 이하인 가장 작은 K
# (1개 10.0%p·10건, 3개 0.2%p·2건. docs/runs/2026-12-30-gnn-seed-mac.md)
GNN_SEEDS = 3
GNN_QUERY = "MATCH (a:Account) WHERE a.gnn_score IS NOT NULL RETURN a.id AS id, a {.*} AS p"
GARG_QUERY = "MATCH (a:Account) WHERE a.garg_is_hub IS NOT NULL RETURN a.id AS id, a {.*} AS p"
GRAPH_QUERY = (
    "MATCH (a:Account) WHERE a.pagerank IS NOT NULL"
    " RETURN a.id AS id, a.pagerank AS pagerank, a.community AS c"
)


@dataclass(frozen=True)
class Matrix:
    keys: pa.Table  # account, day
    x: np.ndarray
    columns: tuple[str, ...]

    @property
    def is_eval(self) -> np.ndarray:
        start = pa.scalar(EVAL_START.date(), pa.date32())
        return pc.greater_equal(self.keys["day"], start).to_numpy(zero_copy_only=False)


def graph_features(driver) -> pa.Table:
    """계좌별 pagerank와 자기 커뮤니티 크기. GDS를 안 돌렸으면 0행."""
    rows, _, _ = driver.execute_query(GRAPH_QUERY)
    size = Counter(r["c"] for r in rows)
    return pa.table(
        {
            "account": [r["id"] for r in rows],
            "pagerank": pa.array([r["pagerank"] for r in rows], pa.float64()),
            "community_size": pa.array([size[r["c"]] for r in rows], pa.int64()),
        }
    )


def garg_features(driver) -> pa.Table:
    """계좌별 GARG 17열(garg.COLUMNS). 허브는 garg_is_hub만 있고 나머지 null. 없으면 0행."""
    rows, _, _ = driver.execute_query(GARG_QUERY)
    cols = {c: pa.array([r["p"].get(c) for r in rows], pa.float64()) for c in garg.COLUMNS}
    return pa.table({"account": [r["id"] for r in rows], **cols})


def gnn_columns(seed: int) -> tuple[str, ...]:
    """GNN seed 하나의 Neo4j 속성 이름 33개. seed 0은 GNN_COLUMNS 그대로, 나머지는 뒤에 _s<seed>."""
    return GNN_COLUMNS if seed == 0 else tuple(f"{c}_s{seed}" for c in GNN_COLUMNS)


ALL_GNN_COLUMNS = tuple(c for s in range(GNN_SEEDS) for c in gnn_columns(s))


def gnn_features(driver) -> pa.Table:
    """계좌별 GNN 33열 × GNN_SEEDS(ALL_GNN_COLUMNS). 안 돌렸으면 0행."""
    rows, _, _ = driver.execute_query(GNN_QUERY)
    cols = {c: pa.array([r["p"].get(c) for r in rows], pa.float64()) for c in ALL_GNN_COLUMNS}
    return pa.table({"account": [r["id"] for r in rows], **cols})


def gnn_members(m: Matrix) -> list[Matrix]:
    """GNN 열을 붙인 행렬 → seed마다 (나머지 열 + 그 seed의 33열) 행렬. 열 이름은 모두 같다.

    seed마다 XGBoost를 따로 학습해 점수를 평균한다(ADR 0031). 임베딩 열은 seed마다 뜻이 달라
    한 행렬에 섞지 않는다.
    """
    base = [i for i, c in enumerate(m.columns) if c not in ALL_GNN_COLUMNS]
    names = tuple(m.columns[i] for i in base) + GNN_COLUMNS
    return [
        Matrix(m.keys, m.x[:, base + [m.columns.index(c) for c in gnn_columns(s)]], names)
        for s in range(GNN_SEEDS)
    ]


ORDER = [("account", "ascending"), ("day", "ascending")]


def load(
    with_graph: bool, limit: int = 0, with_garg: bool = False, with_gnn: bool = False
) -> Matrix:
    """특징 표(+그래프 속성 +GARG/GNN 속성)를 행렬로. limit > 0이면 표본 N행.

    표본은 (account, day) 순으로 놓고 같은 간격으로 뽑는다. 앞 N행을 자르면 파일에 놓인 순서에 따라
    학습 기간 행이 하나도 안 뽑힐 수 있다(특징 표를 다시 만든 뒤 표본이 0 / 100,000이 된 일).

    행은 (account, day) 순이다. 조인은 돌릴 때마다 행 순서가 달라서, 정렬하지 않으면 같은 seed로도
    XGBoost가 다른 행을 뽑아 다른 모델이 된다(ADR 0029).
    """
    feats = lake.read("aml", TABLE)
    if 0 < limit < feats.num_rows:
        picks = np.linspace(0, feats.num_rows - 1, limit).astype(np.int64)
        feats = feats.sort_by(ORDER).take(picks)
    columns = TABLE_COLUMNS
    if with_graph:
        driver = store.connect()
        g = graph_features(driver)
        gg = garg_features(driver) if with_garg else None
        gnn = gnn_features(driver) if with_gnn else None
        driver.close()
        if g.num_rows == 0:
            raise SystemExit("Neo4j에 pagerank가 없다. `make gds`를 먼저 돌리거나 --no-graph")
        feats = feats.join(g, "account", join_type="left outer")
        columns = TABLE_COLUMNS + GRAPH_COLUMNS
        if with_garg:
            if gg.num_rows == 0:
                raise SystemExit("Neo4j에 garg_is_hub가 없다. `make garg`를 먼저")
            feats = feats.join(gg, "account", join_type="left outer")
            columns += garg.COLUMNS
        if with_gnn:
            if gnn.num_rows == 0 or gnn[ALL_GNN_COLUMNS[-1]].null_count == gnn.num_rows:
                raise SystemExit(f"Neo4j에 GNN {GNN_SEEDS}개의 gnn_score가 없다. `make gnn`을 먼저")
            feats = feats.join(gnn, "account", join_type="left outer")
            columns += ALL_GNN_COLUMNS
    feats = feats.sort_by(ORDER)
    x = np.column_stack(
        [feats[c].to_numpy(zero_copy_only=False).astype("float64") for c in columns]
    )
    base = len(TABLE_COLUMNS) + len(GRAPH_COLUMNS)  # garg·gnn 열의 NaN(허브·그래프 밖)은 결측으로
    x[:, :base] = np.nan_to_num(x[:, :base])
    return Matrix(feats.select(["account", "day"]), x, columns)
