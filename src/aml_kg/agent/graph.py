"""조사 순서도(LangGraph, ADR 0015).

gather(도구 3개) → draft(LLM) → check(인용) → save(draft) → approve(사람, interrupt) → 끝
check 실패 → draft 재시도(최대 MAX_TRIES). 끝내 실패면 failed.
외부 의존(도구·LLM·저장)은 Deps로 주입해 테스트는 가짜로 돈다. 라벨은 읽지 않는다.
State에는 평범한 값(str, dict, date)만 둔다. 체크포인터가 Fact 같은 우리 클래스를 저장하면
LangGraph가 경고하고 다음 버전부터 막기 때문이다. Fact는 노드 안에서만 되살린다.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from aml_kg.agent.facts import Fact, Pack, review

MAX_TRIES = 3
Decision = Literal["approved", "rejected"]


@dataclass
class Deps:
    gather: Callable[[str, date], list[Fact]]  # 도구 3개를 차례로 부른다
    draft: Callable[[str], str]  # 프롬프트 → 초안 본문
    save: Callable[[str, date, str, list[str]], Fact]  # tools.save_str_draft
    decide: Callable[[str, str], Fact]  # tools.decide_str_draft
    prompt: Callable[[list[Fact], list[str] | None], str]


class State(TypedDict, total=False):
    account: str
    alert_date: date
    facts: list[dict]  # Fact를 asdict한 것
    body: str
    problems: list[str]
    tries: int
    draft_id: str
    status: str  # draft | approved | rejected | failed


def build(deps: Deps, checkpointer=None):
    """순서도를 컴파일한다. checkpointer가 있어야 approve에서 멈췄다 이어갈 수 있다."""

    def gather(s: State) -> dict:
        facts = [asdict(f) for f in deps.gather(s["account"], s["alert_date"])]
        return {"facts": facts, "tries": 0, "problems": []}

    def draft(s: State) -> dict:
        body = deps.draft(deps.prompt(_pack(s).facts, s.get("problems") or None))
        return {"body": body, "tries": s.get("tries", 0) + 1}

    def check(s: State) -> Command[Literal["save", "draft", END]]:
        problems = review(s["body"], set(_pack(s).evidence_ids))
        if not problems:
            return Command(goto="save", update={"problems": []})
        if s["tries"] >= MAX_TRIES:
            return Command(goto=END, update={"problems": problems, "status": "failed"})
        return Command(goto="draft", update={"problems": problems})

    def save(s: State) -> dict:
        ids = _pack(s).evidence_ids
        fact = deps.save(s["account"], s["alert_date"], s["body"], ids)
        return {"draft_id": fact.id.split(":", 1)[1], "status": "draft"}

    def approve(s: State) -> dict:
        decision = interrupt({"draft_id": s["draft_id"], "body": s["body"]})
        deps.decide(s["draft_id"], decision)
        return {"status": decision}

    nodes = {"gather": gather, "draft": draft, "check": check, "save": save, "approve": approve}
    return _wire(nodes).compile(checkpointer=checkpointer or InMemorySaver())


def _pack(s: State) -> Pack:
    return Pack([Fact(**d) for d in s["facts"]])


def _wire(nodes: dict) -> StateGraph:
    g = StateGraph(State)
    for name, fn in nodes.items():
        g.add_node(name, fn)
    for a, b in [
        (START, "gather"),
        ("gather", "draft"),
        ("draft", "check"),
        ("save", "approve"),
        ("approve", END),
    ]:
        g.add_edge(a, b)
    return g


def config(account: str, alert_date: date) -> dict:
    return {"configurable": {"thread_id": f"{account}|{alert_date}"}}


def start(graph, account: str, alert_date: date) -> State:
    """approve에서 멈출 때까지 돈다. 결과 status가 draft면 사람 차례, failed면 초안 포기."""
    return graph.invoke({"account": account, "alert_date": alert_date}, config(account, alert_date))


def resume(graph, account: str, alert_date: date, decision: Decision) -> State:
    return graph.invoke(Command(resume=decision), config(account, alert_date))
