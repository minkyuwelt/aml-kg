"""근거 꾸러미(architecture 5.4). 사실마다 id, 초안 문장마다 [id] 인용. 비면 예외."""

import re
from dataclasses import asdict, dataclass, field

# [tx:10482], [feat:1:A:2022-09-10#cnt_24h], 그리고 한 괄호에 여럿인 [tx:1, tx:2]
CITE = re.compile(r"\[([a-z]+:[^\]]+)\]")
SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|\n")
# 평가·판단 단어(ADR 0015 보강). 근거는 숫자·사실만 담으므로 초안에도 평가어가 있으면 안 된다.
# 어간+어미로 잡는다(높게·높은·높다·높아·높았). "이상"·"적다"처럼 다른 뜻이 흔한 말은 넣지 않는다.
JUDGEMENT = re.compile(
    r"높[게은다아았]|낮[게은다아았]|많[이은다아았]|의심|비정상|위험|세탁|급격|과도|빈번|집중적|전형적|특이"
)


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


def cited(text: str) -> list[str]:
    """글에 인용된 근거 id. 괄호 하나에 쉼표로 여럿이면 나눠서 센다."""
    return [i.strip() for group in CITE.findall(text) for i in group.split(",") if i.strip()]


def sentences(body: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(body) if s.strip()]


def uncited(body: str, known: set[str]) -> list[str]:
    """문장마다 [id]가 있고 모르는 id가 없으면 빈 목록. 아니면 문제 설명 목록."""
    parts = sentences(body)
    problems = [] if parts else ["본문이 비었다"]
    for i, s in enumerate(parts, 1):
        ids = cited(s)
        if not ids:
            problems.append(f"{i}번째 문장 인용 없음: {s[:40]}")
        problems += [f"{i}번째 문장 모르는 id [{u}]" for u in sorted(set(ids) - known)]
    return problems


def judgemental(body: str) -> list[str]:
    """문장에 평가어가 있으면 '몇 번째 문장 평가어 …' 목록. 없으면 빈 목록."""
    problems = []
    for i, s in enumerate(sentences(body), 1):
        words = sorted(set(JUDGEMENT.findall(s)))
        if words:
            problems.append(
                f"{i}번째 문장 평가어 {', '.join(repr(w) for w in words)}: 숫자·사실만 적는다"
            )
    return problems


def review(body: str, known: set[str]) -> list[str]:
    """초안 검사 전부(인용 + 평가어). 비면 통과."""
    return uncited(body, known) + judgemental(body)
