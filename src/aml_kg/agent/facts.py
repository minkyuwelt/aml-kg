"""근거 꾸러미(architecture 5.4). 사실마다 id, 초안 문장마다 [id] 인용. 비면 예외."""

import re
from dataclasses import asdict, dataclass, field

CITE = re.compile(r"\[([a-z]+:[^\]\s]+)\]")  # [tx:10482], [feat:1:A:2022-09-10#cnt_24h]
SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n")


@dataclass(frozen=True)
class Fact:
    id: str  # 종류:키. alert:계좌:날짜 / feat:… / tx:거래ID / acct:계좌 / sanction:… / str:…
    type: str
    text: str


@dataclass
class Pack:
    """도구 결과를 쌓는 꾸러미. LLM에 넘기는 입력은 이것뿐."""

    facts: list[Fact] = field(default_factory=list)

    @property
    def evidence_ids(self) -> list[str]:
        return [f.id for f in self.facts]

    def add(self, facts: list[Fact]) -> "Pack":
        self.facts.extend(facts)
        return self

    def to_dict(self) -> dict:
        return {"facts": [asdict(f) for f in self.facts], "evidence_ids": self.evidence_ids}


def require(facts: list[Fact], what: str) -> list[Fact]:
    """근거가 비면 예외(safety: 경보·STR 함수는 evidence_ids를 돌려주고 비면 실패)."""
    if not facts:
        raise ValueError(f"{what}: 근거가 비었다")
    return facts


def sentences(body: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(body) if s.strip()]


def uncited(body: str, known: set[str]) -> list[str]:
    """문장마다 [id]가 있고 모르는 id가 없으면 빈 목록. 아니면 문제 설명 목록."""
    parts = sentences(body)
    problems = [] if parts else ["본문이 비었다"]
    for i, s in enumerate(parts, 1):
        ids = CITE.findall(s)
        if not ids:
            problems.append(f"{i}번째 문장 인용 없음: {s[:40]}")
        problems += [f"{i}번째 문장 모르는 id [{u}]" for u in sorted(set(ids) - known)]
    return problems
