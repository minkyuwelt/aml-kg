"""Splink 매처(ADR 0019). m·u·사전 확률을 세거나 설계값으로 채운 설정 → 예측 → aml.name_matches.

항목 3개: 이름(완전 일치 > 단어 순서만 다름 > 편집 거리 ≤1 > Jaro-Winkler ≥0.95 > 다름. 한
항목 안의 수준이라 서로 중복 가산되지 않는다), 생년 일치, 국적 일치. 편집 거리(Levenshtein) 1은
"글자 하나만 다름"을 정확히 집는다. 유사도 0.9~0.95 수준은 없앴다(덧붙임 4): 이름을 붙여 재므로
앞 절반(이름)이 같고 성이 다른 남남이 이 구간에 들어와 거짓 매치의 54%를 냈다.
비지도 학습(EM·무작위 표집)은 하지 않는다(ADR 0019 덧붙임 2). 진짜 쌍이 수백뿐이라 EM이 이름 m을
거꾸로 배웠고, 실제 이름은 다양해서 무작위 1,000만 쌍에도 우연 일치가 0번이라 u를 못 쟀다. 대신
- m(진짜 쌍에서 각 수준이 나올 확률)은 설계값 DESIGN_M, 또는 사람이 판정한 Pairs 양성 쌍에서 센
  학습값(learn_m → data/match/m.json, ADR 0020),
- u(남남 쌍에서 우연히 같을 확률)는 값별 개수 곱의 합 ÷ 쌍 수로 **전수** 계산(coincidence_rate),
  편집 거리·유사도 수준은 무작위 1만 × 1만 쌍에서 rapidfuzz로 **측정**(similarity_u, 0.2초),
- 사전 확률은 1 ÷ 제재 이름 수: "이 고객이 명단에 있다면 어느 항목인가"를 묻는 심사 자세.
블로킹 5개: 정규화 이름, 첫 단어 앞 3자, 끝 단어 앞 3자, 이름 끝 3자, 단어 정렬 이름. 하나만 맞으면
비교한다. 정규화 이름·끝 3자는 덧붙임 3에서 추가(첫 단어가 2자 이하인 squash, 한 단어 이름 앞 3자의
typo가 비교조차 안 됐다).
설명은 항목별 match weight(log2 베이즈 인자)를 글로 푼 것이라 "왜 같은 사람인가"가 그대로 남는다.
"""

import json
import random
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd
import pyarrow as pa
import splink.comparison_level_library as cll
import splink.comparison_library as cl
from rapidfuzz.distance import JaroWinkler, Levenshtein
from rapidfuzz.process import cdist
from splink import DuckDBAPI, Linker, SettingsCreator, block_on

from aml_kg.match import BORDER, MATCH_PROB  # noqa: F401  cli가 model.MATCH_PROB로 읽는다

# 이름 수준별 m: 완전 일치, 단어 순서만 다름, 편집 거리 ≤1, Jaro-Winkler ≥0.95, 다름.
# 심은 변형(squash·swap·typo)에서 거꾸로 설계한 비교 수준(ADR 0019 3항)과 같은 논리의 설계값. 합 1.
NAME_M = (0.40, 0.20, 0.20, 0.10, 0.10)
U_SAMPLE = 10_000  # 편집 거리·유사도 u 측정용 무작위 표본(한쪽 크기). 1만 × 1만 = 1억 쌍
SEED = 0
# 진짜 쌍에서 생년·국적이 같을 확률. 명단의 생년은 여러 개거나 비어 있고 심은 300은 원래 합성값을
# 둬서 불일치라 "모르면 반반". 일치 +4~5비트, 불일치 -1비트 정도가 된다.
BIRTH_M = 0.5
NAT_M = 0.5


@dataclass(frozen=True)
class MParams:
    """진짜 쌍에서 각 수준이 나올 확률. name은 NAME_M과 같은 순서, 합 1."""

    name: tuple[float, ...]
    birth: float
    nat: float


DESIGN_M = MParams(NAME_M, BIRTH_M, NAT_M)
M_PATH = Path("data/match/m.json")  # learn_m 결과. run --learned가 읽는다
LEVEL_TEXT = {
    "name": {
        4: "이름 완전 일치",
        3: "단어 순서만 다름",
        2: "글자 하나 차이",
        1: "이름 유사도 0.95 이상",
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


def coincidence_rate(left: list[dict], right: list[dict], col: str) -> float:
    """두 표에서 col 값이 우연히 같은 쌍의 비율(None 제외). 값별 개수 곱의 합 ÷ 쌍 수. 전수 계산."""
    cl_, cr = Counter(r[col] for r in left if r[col]), Counter(r[col] for r in right if r[col])
    pairs = sum(cl_.values()) * sum(cr.values())
    same = sum(n * cr.get(k, 0) for k, n in cl_.items())
    return max(same, 1) / max(pairs, 1)  # 0이면 log2가 터지므로 "한 쌍"으로 바닥을 둔다


def similarity_u(customers: list[dict], sanctions: list[dict]) -> tuple[float, float]:
    """편집 거리 1, 유사도 ≥0.95 수준의 u: 무작위 U_SAMPLE × U_SAMPLE 쌍을 rapidfuzz로
    전부 재서 센다(완전·정렬 일치는 전수 계산이 있으니 뺀다). 1,000행씩 잘라 메모리를 아낀다.
    0번이면 한 쌍으로 바닥."""
    rng = random.Random(SEED)
    a = [r["name_norm"] for r in rng.sample(customers, min(U_SAMPLE, len(customers)))]
    b = [r["name_norm"] for r in rng.sample(sanctions, min(U_SAMPLE, len(sanctions)))]
    counts = [0, 0]
    for i in range(0, len(a), 1000):
        lev = cdist(a[i : i + 1000], b, scorer=Levenshtein.distance, score_cutoff=1, workers=-1)
        jw = cdist(a[i : i + 1000], b, scorer=JaroWinkler.normalized_similarity, score_cutoff=0.95)
        counts[0] += int((lev == 1).sum())
        counts[1] += int(((lev >= 2) & (jw >= 0.95)).sum())  # 편집 거리 0·1은 위 수준 몫
    pairs = len(a) * len(b)
    return tuple(max(n, 1) / pairs for n in counts)


def name_u(customers: list[dict], sanctions: list[dict]) -> tuple[float, ...]:
    """이름 수준별 u. 정렬 일치 수준은 '정렬은 같은데 완전 일치는 아닌' 쌍이라 차이를 쓴다."""
    exact = coincidence_rate(customers, sanctions, "name_norm")
    sorted_only = max(coincidence_rate(customers, sanctions, "name_sorted") - exact, exact / 10)
    sim = similarity_u(customers, sanctions)
    return (exact, sorted_only, *sim, 1 - exact - sorted_only - sum(sim))


def _with_params(levels: list, ms: tuple[float, ...], us: tuple[float, ...]) -> list:
    for level, m, u in zip(levels, ms, us, strict=True):
        level.m_probability, level.u_probability = m, u
    return levels


def name_comparison(ms: tuple[float, ...], us: tuple[float, ...]) -> cl.CustomComparison:
    levels = [
        cll.ExactMatchLevel("name_norm"),
        cll.ExactMatchLevel("name_sorted"),
        cll.LevenshteinLevel("name_norm", 1),
        cll.JaroWinklerLevel("name_norm", 0.95),
        cll.ElseLevel(),
    ]
    return cl.CustomComparison(
        output_column_name="name",
        comparison_levels=[cll.NullLevel("name_norm"), *_with_params(levels, ms, us)],
    )


def exact_comparison(col: str, m: float, u: float) -> cl.CustomComparison:
    levels = _with_params([cll.ExactMatchLevel(col), cll.ElseLevel()], (m, 1 - m), (u, 1 - u))
    return cl.CustomComparison(
        output_column_name=col, comparison_levels=[cll.NullLevel(col), *levels]
    )


def settings(customers: list[dict], sanctions: list[dict], m: MParams) -> SettingsCreator:
    """m·u·사전 확률이 전부 들어 있어 바로 예측한다."""
    return SettingsCreator(
        link_type="link_only",
        probability_two_random_records_match=1 / len(sanctions),
        comparisons=[
            name_comparison(m.name, name_u(customers, sanctions)),
            exact_comparison(
                "birth_year", m.birth, coincidence_rate(customers, sanctions, "birth_year")
            ),
            exact_comparison(
                "nationality", m.nat, coincidence_rate(customers, sanctions, "nationality")
            ),
        ],
        blocking_rules_to_generate_predictions=[
            block_on("name_norm"),
            block_on("first3"),
            block_on("last3"),
            block_on("right(name_norm, 3)"),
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


def train(customers: list[dict], sanctions: list[dict], m: MParams = DESIGN_M) -> Matcher:
    """u 전수 계산 + m(설계값 또는 학습값) + 사전 확률 1/이름 수로 설정을 채운다(수 초)."""
    api = DuckDBAPI()
    t0 = time.time()
    linker = Linker(_register(api, customers, sanctions), settings(customers, sanctions, m))
    return Matcher(linker, api, time.time() - t0)


def learn_m(matcher: Matcher, left: list[dict], right: list[dict], positives: set) -> MParams:
    """양성 쌍에서 수준별 빈도를 세어 m을 만든다(지도 학습, ADR 0020). 수준 판정은 예측과 같은 SQL.
    쌍마다 이름 조합 중 가장 높은 이름 수준 하나(예측도 엔티티당 최고 하나만 남긴다). 생년·국적은
    양쪽 다 아는 쌍만. 0번인 수준이 log2에서 터지지 않게 수준마다 1을 더해 센다(라플라스)."""
    df = _between(matcher, left, right)
    df = df[df["pair_id_l"].isin(positives) & (df["gamma_name"] >= 0)]
    best = df.sort_values("gamma_name", ascending=False).drop_duplicates("pair_id_l")
    top = len(NAME_M) - 1
    name = [int((best["gamma_name"] == top - i).sum()) + 1 for i in range(len(NAME_M))]

    def same_rate(col: str) -> float:
        known = best[best[f"gamma_{col}"] >= 0]
        return (int((known[f"gamma_{col}"] == 1).sum()) + 1) / (len(known) + 2)

    return MParams(
        tuple(n / sum(name) for n in name), same_rate("birth_year"), same_rate("nationality")
    )


def save_m(m: MParams, path: Path = M_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(m), indent=2))
    return path


def load_m(path: Path = M_PATH) -> MParams:
    d = json.loads(path.read_text())
    return MParams(tuple(d["name"]), d["birth"], d["nat"])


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


def _between(m: Matcher, left: list[dict], right: list[dict]) -> pd.DataFrame:
    """같은 pair_id끼리만 비교한 모든 이름 조합. 레코드에 pair_id 열 필요."""
    sl = m.api.register(pd.DataFrame(left))
    sr = m.api.register(pd.DataFrame(right))
    return m.linker.inference.predict_between(
        sl, sr, blocking_rules_to_generate_predictions=[block_on("pair_id")]
    ).as_pandas_dataframe()


def score_pairs(m: Matcher, left: list[dict], right: list[dict]) -> dict[str, float]:
    """정답지 쌍 채점: 쌍마다 최대 확률."""
    df = _between(m, left, right)
    if df.empty:
        return {}
    return df.groupby("pair_id_l")["match_probability"].max().to_dict()
