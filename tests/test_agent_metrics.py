"""3중 지표(ADR 0009)를 가짜 초안·근거로 확인. LLM 없음."""

from aml_kg.agent import metrics
from aml_kg.agent.facts import Fact, uncited

FACTS = [
    Fact("alert:1:A:2022-09-09", "alert", "2022-09-09 점수 0.999 🔴"),
    Fact("tx:1", "transaction", "2022-09-09 20:33 12,530 USD 보냄"),
    Fact("tx:2", "transaction", "2022-09-09 06:56 8,923 EUR 받음"),
    Fact("feat:1:A:2022-09-09", "features", "거래 상대 4개, 2시간 내보낸 비율 0.50"),
]


def test_numbers_are_normalized():
    assert metrics.numbers("9 월 09 일 12,530 달러 0.50 [tx:123]") == {"9", "12530", "0.5"}


def test_citation_validity_counts_unknown_ids():
    r = metrics.citation_validity("A [tx:1]. B [tx:1][tx:99].", FACTS)
    assert (r.hit, r.total, r.rate) == (2, 3, 2 / 3)
    assert metrics.citation_validity("인용 없음.", FACTS).rate is None


def test_evidence_support_flags_numbers_missing_from_cited_facts():
    body = "9 월 9 일 12,530 달러를 보냈다 [tx:1]. 11 건의 거래가 있었다 [tx:1][tx:2]."
    checks = metrics.evidence_support(body, FACTS)
    assert checks[0].missing == ()
    assert checks[1].missing == ("11",)
    assert metrics.support_ratio(checks).rate == 0.5


def test_counterfactual_counts_only_facts_with_unique_numbers():
    body = "12,530 달러 [tx:1]. 8,923 유로 [tx:2]. 상대 4개 [feat:1:A:2022-09-09]."
    calls = []

    def regenerate(facts):
        calls.append({f.id for f in FACTS} - {f.id for f in facts})
        # tx:1을 빼도 12,530을 고집(불충실), 나머지는 사라짐(충실)
        return (
            "12,530 달러 [tx:2]."
            if "tx:1" in calls[-1]
            else "거래가 있었다 [alert:1:A:2022-09-09]."
        )

    r = metrics.counterfactual(body, FACTS, regenerate)
    assert (r.hit, r.total) == (2, 3) and len(calls) == 3


def test_unique_numbers_excludes_shared_date():
    assert metrics.unique_numbers(FACTS[1], FACTS) == {"20", "33", "12530"}


def test_real_drafts_multi_id_brackets_and_account_ids_are_not_numbers():
    """2026-12-31 맥 표본에서 멀쩡한데 걸린 문장들(Gemma 4 12B, Qwen3.5-9B)."""
    a, d = "70:1004288E8", "2022-09-09"
    facts = [
        Fact(f"alert:{a}:{d}", "alert", "점수 0.998, 구간 🔴, 모델 xgb_gnn"),
        Fact(f"feat:{a}:{d}#gnn_score", "contribution", "점수에 크게 기여한 열: gnn_score"),
        Fact("tx:455747", "tx", "09-01 04:24 210261:803DE64B0 → 210261:803DE64B0 418,498,269 Yen"),
    ]
    multi = f"점수는 0.998이며 gnn_score가 기여하였습니다 [alert:{a}:{d}, feat:{a}:{d}#gnn_score]."
    acct = (
        "계좌 210261:803DE64B0 는 9 월 1 일 4,184,982,69 엔을 자기 자신으로 송금했다 [tx:455747]."
    )
    wrong = "계좌는 9 월 1 일 999 엔을 보냈다 [tx:455747, tx:999]."
    checks = metrics.evidence_support(f"{multi} {acct} {wrong}", facts)
    assert [c.missing for c in checks] == [(), (), ("999",)]
    assert checks[0].cited == (f"alert:{a}:{d}", f"feat:{a}:{d}#gnn_score")
    v = metrics.citation_validity(f"{multi} {wrong}", facts)
    assert (v.hit, v.total) == (3, 4)  # tx:999는 모르는 id
    assert uncited(multi, {f.id for f in facts}) == []
    assert uncited(wrong, {f.id for f in facts}) == ["1번째 문장 모르는 id [tx:999]"]
    assert metrics.numbers("04:24에 1:2 비율") == {"4", "24", "1", "2"}  # 시각은 계좌 id가 아니다


def test_date_in_cited_id_counts_as_evidence_but_score_needs_its_own_fact():
    """2026-12-31 맥 표본(Gemma 4 12B): 날짜는 id에 있다. 점수는 경보 근거를 인용해야 한다."""
    a, d = "210261:803DE64B0", "2022-09-08"
    facts = [
        Fact(f"alert:{a}:{d}", "alert", "점수 0.942, 구간 🟡, 모델 xgb_gnn"),
        Fact(f"feat:{a}:{d}", "features", "24시간 1건 552달러, 2시간 내 내보낸 비율 1.00"),
        Fact(f"feat:{a}:{d}#gnn_score", "contribution", "점수에 크게 기여한 열: gnn_score"),
    ]
    dated = f"09월 08일 24시간 동안 1건 552달러를 보냈고 비율은 1.00입니다 [feat:{a}:{d}]."
    other_day = f"09월 07일 1건 552달러를 보냈습니다 [feat:{a}:{d}]."
    score = f"점수 0.942에 기여한 열은 gnn_score입니다 [feat:{a}:{d}#gnn_score]."
    checks = metrics.evidence_support(f"{dated} {other_day} {score}", facts)
    assert [c.missing for c in checks] == [(), ("7",), ("0.942",)]
