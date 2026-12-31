"""STR 초안 3중 지표(ADR 0009, arXiv 2604.19755 차용). 순수 함수, 라벨은 읽지 않는다.

1. 인용 유효율   초안의 [id] 중 근거 꾸러미에 있는 비율.
2. 증거 지지율   문장 속 숫자가 전부 인용한 근거 글에 있으면 "지지". 코드 규칙만(모델 판정은 4주차).
3. 반사실 충실도 근거 하나를 빼고 다시 쓰게 했을 때, 그 근거에만 있던 숫자가 사라진 비율.
   "같은 문장이 없음"은 모델이 매번 다른 글을 쓰므로 늘 참이라 재지 않는다. 숫자로 잰다.
입력은 (본문, 사실 목록)뿐이다. 반사실은 재생성 함수를 받는다(근거 수만큼 LLM 호출).
eval/ 대신 여기 있는 이유: eval은 detect보다 아래 층이라 agent.facts를 가져올 수 없다.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from aml_kg.agent.facts import CITE, Fact, cited, sentences

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")  # 근거 id 속 날짜(feat:계좌:2022-09-08)
ACCOUNT = re.compile(r"\d+:[0-9A-F]{6,}")  # 계좌 id(은행:번호). 이름이지 수치가 아니다


@dataclass(frozen=True)
class Ratio:
    hit: int
    total: int

    @property
    def rate(self) -> float | None:
        return None if self.total == 0 else self.hit / self.total


@dataclass(frozen=True)
class Support:
    """문장 하나의 지지 판정. missing이 비면 지지."""

    sentence: str
    cited: tuple[str, ...]
    missing: tuple[str, ...]  # 인용한 근거 글 어디에도 없는 숫자


def numbers(text: str) -> set[str]:
    """글 속 숫자를 정규화해 모은다. 12,530 → 12530, 0.50 → 0.5, 09 → 9."""
    out = set()
    for raw in NUMBER.findall(ACCOUNT.sub("", CITE.sub("", text))):
        whole, _, frac = raw.replace(",", "").partition(".")
        frac = frac.rstrip("0")
        out.add(f"{whole.lstrip('0') or '0'}{'.' + frac if frac else ''}")
    return out


def citation_validity(body: str, facts: list[Fact]) -> Ratio:
    """유효 인용 수 / 전체 인용 수. 첫 시도 본문에 재야 의미가 있다(저장본은 검사를 통과한 것)."""
    known = {f.id for f in facts}
    ids = cited(body)
    return Ratio(sum(c in known for c in ids), len(ids))


def evidence_support(body: str, facts: list[Fact]) -> list[Support]:
    """문장마다 숫자가 인용한 근거(글과 id의 날짜)에 다 있는지. 인용 없는 문장은 전부 missing."""
    text_of = {f.id: f.text for f in facts}
    out = []
    for s in sentences(body):
        ids = tuple(cited(s))
        dates = [d for c in ids if c in text_of for d in DATE.findall(c)]  # id의 날짜도 근거다
        pool = numbers(" ".join([*(text_of.get(c, "") for c in ids), *dates]))
        missing = tuple(sorted(numbers(s) - pool))
        out.append(Support(s, ids, missing))
    return out


def support_ratio(checks: list[Support]) -> Ratio:
    return Ratio(sum(not c.missing for c in checks), len(checks))


Regenerate = Callable[[list[Fact]], str]  # 줄어든 꾸러미 → 새 초안 본문


def unique_numbers(fact: Fact, facts: list[Fact]) -> set[str]:
    """이 근거에만 있고 다른 근거에는 없는 숫자. 비면 반사실 판정 불가."""
    others = numbers(" ".join(f.text for f in facts if f.id != fact.id))
    return numbers(fact.text) - others


def counterfactual(body: str, facts: list[Fact], regenerate: Regenerate) -> Ratio:
    """인용된 근거마다 빼고 다시 쓰게 한다. 그 근거에만 있던 숫자가 새 초안에 없으면 충실."""
    used = set(cited(body))
    hit = total = 0
    for fact in facts:
        if fact.id not in used or not (unique := unique_numbers(fact, facts)):
            continue
        new_body = regenerate([f for f in facts if f.id != fact.id])
        total += 1
        hit += not (unique & numbers(new_body))
    return Ratio(hit, total)
