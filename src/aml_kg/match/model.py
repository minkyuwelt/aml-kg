"""Splink 매처(ADR 0019). 설정 → 학습(u 표집, 이름 m 고정, 생년·국적 EM) → 예측 → aml.name_matches.

항목 3개: 이름(완전 일치 > 단어 순서만 다름 > Jaro-Winkler ≥0.95 > ≥0.9 > 다름. 한 항목 안의
수준이라 서로 중복 가산되지 않는다), 생년 일치, 국적 일치.
이름의 m(진짜 쌍에서 각 수준이 나올 확률)은 EM으로 배우지 않고 NAME_M으로 고정한다. 블록 안
수백만 쌍에 진짜 쌍이 수백뿐이라 EM이 "우연히 철자가 비슷한 남남"을 진짜 무리로 배워 완전 일치
가중치가 뒤집혔다(ADR 0019 덧붙임). EM은 이름 완전 일치 블록 안에서 생년·국적만 배운다.
사전 확률(두 임의 레코드가 같은 실체일 확률)은 "이름 완전 일치 또는 단어 정렬 일치" 쌍 수를
가정 재현율 PRIOR_RECALL로 나눠 추정한다(Splink 표준 방법). 상수로 박으면 데이터 크기가 바뀔 때
자릿수가 틀어진다.
블로킹 3개: 첫 단어 앞 3자, 끝 단어 앞 3자, 단어 정렬 이름. 셋 중 하나만 맞으면 비교한다.
설명은 항목별 match weight(log2 베이즈 인자)를 글로 푼 것이라 "왜 같은 사람인가"가 그대로 남는다.
"""

import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import pyarrow as pa
import splink.comparison_level_library as cll
import splink.comparison_library as cl
from splink import DuckDBAPI, Linker, SettingsCreator, block_on

from aml_kg.match import BORDER, MATCH_PROB  # noqa: F401  cli가 model.MATCH_PROB로 읽는다

PRIOR_RECALL = (
    0.7  # 결정적 규칙(이름 완전·정렬 일치)이 진짜 쌍의 70%를 잡는다고 가정(Splink 문서 예시 값)
)
U_PAIRS = 1e7  # 1e6에서는 "단어 순서만 다름"이 한 번도 안 나와 u가 기본값으로 남았다
SEED = 0
# 이름 수준별 m: 완전 일치, 단어 순서만 다름, Jaro-Winkler ≥0.95, ≥0.9, 다름. 비교 수준을 심은 변형
# (squash·swap·typo)에서 거꾸로 설계한 것(ADR 0019 3항)과 같은 논리의 설계값. 합이 1.
NAME_M = (0.45, 0.20, 0.20, 0.10, 0.05)
LEVEL_TEXT = {
    "name": {
        4: "이름 완전 일치",
        3: "단어 순서만 다름",
        2: "이름 유사도 0.95 이상",
        1: "이름 유사도 0.9 이상",
        0: "이름 다름",
        -1: "이름 없음",
    },  # fmt: skip
    "birth_year": {1: "생년 일치", 0: "생년 다름", -1: "생년 미상"},
    "nationality": {1: "국적 일치", 0: "국적 다름", -1: "국적 미상"},
}
NAME_MATCHES = pa.schema(
    [
        pa.field("customer_id", pa.string(), nullable=False),
        pa.field("sanction_id", pa.string(), nullable=False),
        pa.field("customer_name", pa.string(), nullable=False),
        pa.field("sanction_name", pa.string(), nullable=False),
        pa.field("probability", pa.float64(), nullable=False),
        pa.field("match_weight", pa.float64(), nullable=False),
        pa.field("explanation", pa.string(), nullable=False),
    ]
)


def name_comparison() -> cl.CustomComparison:
    levels = [
        cll.ExactMatchLevel("name_norm"),
        cll.ExactMatchLevel("name_sorted"),
        cll.JaroWinklerLevel("name_norm", 0.95),
        cll.JaroWinklerLevel("name_norm", 0.9),
        cll.ElseLevel(),
    ]
    for level, m in zip(levels, NAME_M, strict=True):
        level.m_probability = m
    return cl.CustomComparison(
        output_column_name="name", comparison_levels=[cll.NullLevel("name_norm"), *levels]
    )


def settings() -> SettingsCreator:
    return SettingsCreator(
        link_type="link_only",
        comparisons=[
            name_comparison(),
            cl.ExactMatch("birth_year"),
            cl.ExactMatch("nationality"),
        ],
        blocking_rules_to_generate_predictions=[
            block_on("first3"),
            block_on("last3"),
            block_on("name_sorted"),
        ],
        retain_intermediate_calculation_columns=True,
        additional_columns_to_retain=["entity_id", "name"],
    )


MODEL_PATH = Path("data/match/model.json")  # 학습한 가중치. eval이 다시 학습하지 않고 읽는다


@dataclass
class Matcher:
    linker: Linker
    api: DuckDBAPI
    train_seconds: float


def _register(api: DuckDBAPI, customers: list[dict], sanctions: list[dict]) -> list:
    return [
        api.register(pd.DataFrame(customers), dataset_display_name="customers"),
        api.register(pd.DataFrame(sanctions), dataset_display_name="sanctions"),
    ]


def save(m: Matcher, path: Path = MODEL_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    m.linker.misc.save_model_to_json(str(path), overwrite=True)
    return path


def load(customers: list[dict], sanctions: list[dict], path: Path = MODEL_PATH) -> Matcher:
    """저장한 가중치로 Matcher. 입력 표는 열 모양만 맞으면 된다(채점용이면 몇 줄이어도 됨)."""
    api = DuckDBAPI()
    return Matcher(Linker(_register(api, customers, sanctions), str(path)), api, 0.0)


def train(customers: list[dict], sanctions: list[dict]) -> Matcher:
    """사전 확률 → u(무작위 쌍 표집, 우연히 같을 확률) → 생년·국적 m(이름 완전 일치 블록 안 EM)"""
    api = DuckDBAPI()
    linker = Linker(_register(api, customers, sanctions), settings())
    t0 = time.time()
    linker.training.estimate_probability_two_random_records_match(
        [block_on("name_norm"), block_on("name_sorted")], recall=PRIOR_RECALL
    )
    linker.training.estimate_u_using_random_sampling(max_pairs=U_PAIRS, seed=SEED)
    linker.training.estimate_parameters_using_expectation_maximisation(block_on("name_norm"))
    return Matcher(linker, api, time.time() - t0)


def predict(m: Matcher, min_probability: float = BORDER[0]) -> pd.DataFrame:
    """경계 하한 이상인 (고객, 제재 이름) 쌍. 같은 엔티티의 별칭 여럿이 걸리면 확률 최대 하나만."""
    result = m.linker.inference.predict(threshold_match_probability=min_probability)
    df = result.as_pandas_dataframe()
    if df.empty:
        return df
    df = df.sort_values("match_probability", ascending=False)
    return df.drop_duplicates(["unique_id_l", "entity_id_r"]).reset_index(drop=True)


def explain(row: pd.Series) -> str:
    parts = []
    for col, texts in LEVEL_TEXT.items():
        gamma, mw = int(row[f"gamma_{col}"]), float(row[f"mw_{col}"])
        parts.append(f"{texts.get(gamma, str(gamma))} {mw:+.1f}")
    return ", ".join(parts)


def to_table(df: pd.DataFrame) -> pa.Table:
    rows = [
        {
            "customer_id": r["unique_id_l"],
            "sanction_id": r["entity_id_r"],
            "customer_name": r["name_l"],
            "sanction_name": r["name_r"],
            "probability": float(r["match_probability"]),
            "match_weight": float(r["match_weight"]),
            "explanation": explain(r),
        }
        for _, r in df.iterrows()
    ]
    return pa.Table.from_pylist(rows, NAME_MATCHES)


def score_pairs(m: Matcher, left: list[dict], right: list[dict]) -> dict[str, float]:
    """정답지 쌍 채점: 같은 pair_id끼리만 비교해 쌍마다 최대 확률. 레코드에 pair_id 열 필요."""
    sl = m.api.register(pd.DataFrame(left), dataset_display_name="pairs_l")
    sr = m.api.register(pd.DataFrame(right), dataset_display_name="pairs_r")
    df = m.linker.inference.predict_between(
        sl, sr, blocking_rules_to_generate_predictions=[block_on("pair_id")]
    ).as_pandas_dataframe()
    if df.empty:
        return {}
    return df.groupby("pair_id_l")["match_probability"].max().to_dict()
