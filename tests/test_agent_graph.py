"""순서도를 가짜 의존(도구·LLM·저장)으로 끝까지 돌린다. 외부 서비스 없음."""

from datetime import date

from aml_kg.agent import graph
from aml_kg.agent.facts import Fact
from aml_kg.agent.llm import prompt

DAY = date(2022, 9, 9)
FACTS = [
    Fact("alert:1:A:2022-09-09", "alert", "점수 0.999"),
    Fact("tx:1", "transaction", "9,800달러"),
]
GOOD = "점수가 0.999다 [alert:1:A:2022-09-09]. 9,800달러를 보냈다 [tx:1]."
BAD = "점수가 높다. 돈을 보냈다 [tx:1]."
JUDGE = "점수가 0.999로 높다 [alert:1:A:2022-09-09]. 9,800달러를 보냈다 [tx:1]."


class Fake:
    def __init__(self, bodies: list[str]):
        self.bodies, self.saved, self.decided, self.prompts = bodies, [], [], []

    def gather(self, account, day):
        return FACTS

    def draft(self, text):
        self.prompts.append(text)
        return self.bodies.pop(0)

    def save(self, account, day, body, ids):
        self.saved.append((account, day, body, ids))
        return Fact("str:D-1", "str_draft", "")

    def decide(self, draft_id, status):
        self.decided.append((draft_id, status))
        return Fact(f"str:{draft_id}", "str_draft", status)

    def deps(self):
        return graph.Deps(self.gather, self.draft, self.save, self.decide, prompt)


def test_happy_path_stops_for_human_then_records_decision():
    fake = Fake([GOOD])
    g = graph.build(fake.deps())
    state = graph.start(g, "1:A", DAY)
    assert state["status"] == "draft" and state["draft_id"] == "D-1"
    assert fake.saved[0][3] == ["alert:1:A:2022-09-09", "tx:1"] and fake.decided == []
    final = graph.resume(g, "1:A", DAY, "rejected")
    assert final["status"] == "rejected" and fake.decided == [("D-1", "rejected")]


def test_uncited_draft_is_retried_with_problems_in_prompt():
    fake = Fake([BAD, GOOD])
    state = graph.start(graph.build(fake.deps()), "1:A", DAY)
    assert state["status"] == "draft" and state["tries"] == 2
    assert "1번째 문장 인용 없음" in fake.prompts[1] and "거부됐다" in fake.prompts[1]


def test_judgemental_draft_is_retried():
    fake = Fake([JUDGE, GOOD])
    state = graph.start(graph.build(fake.deps()), "1:A", DAY)
    assert state["status"] == "draft" and state["tries"] == 2
    assert "평가어 '높다'" in fake.prompts[1]


def test_gives_up_after_max_tries_without_saving():
    fake = Fake([BAD] * graph.MAX_TRIES)
    state = graph.start(graph.build(fake.deps()), "1:A", DAY)
    assert state["status"] == "failed" and fake.saved == [] and state["tries"] == graph.MAX_TRIES


def test_prompt_lists_every_fact_id():
    text = prompt(FACTS)
    assert "[alert:1:A:2022-09-09]" in text and "[tx:1]" in text and "근거" in text


def test_state_keeps_facts_as_plain_dicts_for_checkpointer():
    """체크포인터가 우리 클래스(Fact)를 저장하면 LangGraph가 경고한다. State에는 dict만."""
    state = graph.start(graph.build(Fake([GOOD]).deps()), "1:A", DAY)
    assert state["facts"] == [
        {"id": "alert:1:A:2022-09-09", "type": "alert", "text": "점수 0.999"},
        {"id": "tx:1", "type": "transaction", "text": "9,800달러"},
    ]
