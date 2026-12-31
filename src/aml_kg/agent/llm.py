"""초안 LLM: 맥 llama-server(settings.llm_base_url)만 부른다. 외부 LLM 없음(safety).

입력은 근거 꾸러미 텍스트뿐이고, 출력은 문장마다 [id]를 붙인 한국어 초안이다.
"""

from collections.abc import Callable

from openai import OpenAI

from aml_kg.agent.facts import Fact
from aml_kg.settings import settings

MAX_TOKENS = 600
NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}
SYSTEM = (
    "너는 자금세탁 의심거래 보고(STR) 초안을 쓰는 보조원이다. 아래 '근거' 목록만 사용한다. "
    "근거에 없는 사실·추측은 쓰지 않는다. 높다/낮다/많다/의심/비정상/위험/세탁/급격/과도/빈번 같은 "
    "평가·판단 단어를 쓰지 않는다. 판단은 조사관이 하므로 숫자와 사실만 적는다. "
    "한국어로 3~5문장. 모든 문장은 마침표 앞에 근거 id를 [id] 형식으로 하나 이상 붙인다. "
    "예: 계좌는 9월 9일 12,530달러를 보냈다 [tx:4790069]."
)
Drafter = Callable[[str], str]  # 프롬프트 → 초안 본문


def prompt(facts: list[Fact], problems: list[str] | None = None) -> str:
    lines = "\n".join(f"- [{f.id}] {f.text}" for f in facts)
    text = f"{SYSTEM}\n\n근거:\n{lines}\n\n초안:"
    if problems:
        text += "\n\n직전 초안은 다음 이유로 거부됐다. 고쳐서 다시 써라:\n" + "\n".join(problems)
    return text


def served_model(base_url: str = settings.llm_base_url) -> str:
    """llama-server가 지금 띄운 모델 이름. 서버가 없으면 여기서 실패한다."""
    return _client(base_url).models.list().data[0].id


def _client(base_url: str) -> OpenAI:
    return OpenAI(base_url=base_url, api_key="local", timeout=120)


def local_drafter(base_url: str = settings.llm_base_url) -> Drafter:
    """llama-server의 첫 모델로 초안을 쓰는 함수를 만든다."""
    client = _client(base_url)
    model = served_model(base_url)

    def draft(text: str) -> str:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": text}],
            max_tokens=MAX_TOKENS,
            extra_body=NO_THINK,
        )
        return (resp.choices[0].message.content or "").strip()

    return draft
