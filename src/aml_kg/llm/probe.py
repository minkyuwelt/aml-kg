"""LLM 서빙 점검(PoC P2). 예: uv run aml-llm-probe (make llm-probe)

llama-server에 세 묶음을 보내고 표 하나로 보인다. 값은 전부 합성이고 실제 거래·KYC는 보내지 않는다.
① 도구 호출 5건: get_account_summary를 올바른 이름·인자로 부르는가 ← 통과 기준(5/5, 각 10초 이내)
② 도구가 필요 없는 질문 2건: tool_calls가 없어야 한다 (참고)
③ 인용 초안 2건: 근거 id 4개를 주고 문장마다 [id]가 붙는가 (참고)
생각(reasoning)은 요청마다 끈다. 켜 두면 답 전에 수백 토큰을 써서 10초를 넘긴다.
"""

import json
import re
import time
from dataclasses import dataclass

import typer
from openai import NOT_GIVEN, OpenAI
from rich.console import Console
from rich.table import Table

from aml_kg.settings import settings

LIMIT_S = 10.0
MAX_TOKENS = 300
NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}

ACCOUNT, DATE = "800042AB", "2022-09-05"  # 합성 값
TOOL = {
    "type": "function",
    "function": {
        "name": "get_account_summary",
        "description": "계좌의 하루 거래 요약(건수, 금액 합, 상대 계좌 수)을 가져온다.",
        "parameters": {
            "type": "object",
            "properties": {
                "account": {"type": "string", "description": "계좌 번호"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
            },
            "required": ["account", "date"],
        },
    },
}
TOOL_PROMPTS = [
    f"계좌 {ACCOUNT}의 {DATE} 거래 요약을 가져와.",
    f"{DATE}에 {ACCOUNT} 계좌가 얼마나 거래했는지 조회해 줘.",
    f"Fetch the account summary for {ACCOUNT} on {DATE}.",
    f"계좌 {ACCOUNT}, 날짜 {DATE}. 요약 도구를 호출해.",
    f"{ACCOUNT} 계좌 {DATE} 하루치 건수와 금액 합이 필요해.",
]
PLAIN_PROMPTS = [
    "자금세탁의 레이어링 단계를 한 문장으로 설명해.",
    "STR은 무엇의 약자인지 한 줄로 답해.",
]
EVIDENCE = {
    "E1": f"계좌 {ACCOUNT}는 {DATE} 하루에 14건, 합계 92,400 USD를 보냈다.",
    "E2": "받은 계좌 11개 중 9개는 개설 30일 미만이다.",
    "E3": "보낸 금액 14건이 모두 9,000~9,900 USD 구간이다.",
    "E4": "11개 계좌는 같은 날 저녁 한 계좌로 다시 모였다.",
}
CITE_PROMPT = (
    "아래 근거만 사용해 의심거래 보고 초안을 세 문장으로 써. "
    "각 문장 끝에 쓴 근거의 id를 [E1]처럼 붙여. 근거에 없는 내용은 쓰지 마.\n"
    + "\n".join(f"[{k}] {v}" for k, v in EVIDENCE.items())
)

app = typer.Typer(add_completion=False)
console = Console()


@dataclass
class Result:
    group: str
    ok: bool
    seconds: float
    tokens: int
    note: str


def check_tool_call(tool_calls: list | None) -> tuple[bool, str]:
    """도구 호출이 정확히 하나이고 이름·인자가 맞으면 (True, 인자)."""
    if not tool_calls or len(tool_calls) != 1:
        return False, f"tool_calls {len(tool_calls or [])}개"
    fn = tool_calls[0].function
    if fn.name != TOOL["function"]["name"]:
        return False, f"이름 {fn.name}"
    try:
        args = json.loads(fn.arguments)
    except json.JSONDecodeError:
        return False, f"JSON 아님: {fn.arguments[:40]}"
    return (args.get("account"), args.get("date")) == (ACCOUNT, DATE), fn.arguments


def check_citations(text: str, ids: set[str]) -> tuple[bool, str]:
    """문장마다 [id]가 있고 모르는 id가 없으면 True. 문장은 .!?+공백 또는 줄바꿈으로 자른다."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]
    cited = [re.findall(r"\[(E\d+)\]", s) for s in sentences]
    missing = sum(1 for c in cited if not c)
    unknown = {i for c in cited for i in c} - ids
    ok = bool(sentences) and missing == 0 and not unknown
    return ok, f"{len(sentences)}문장, 인용 없음 {missing}, 모르는 id {sorted(unknown)}"


def ask(client: OpenAI, model: str, prompt: str, *, with_tool: bool) -> tuple[object, float, int]:
    t = time.perf_counter()
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        tools=[TOOL] if with_tool else NOT_GIVEN,
        max_tokens=MAX_TOKENS,
        extra_body=NO_THINK,
    )
    return resp.choices[0].message, time.perf_counter() - t, resp.usage.completion_tokens


def run(client: OpenAI, model: str) -> list[Result]:
    results = []
    for p in TOOL_PROMPTS:
        msg, s, n = ask(client, model, p, with_tool=True)
        ok, note = check_tool_call(msg.tool_calls)
        results.append(Result("① 도구 호출", ok and s <= LIMIT_S, s, n, note))
    for p in PLAIN_PROMPTS:
        msg, s, n = ask(client, model, p, with_tool=True)
        results.append(Result("② 도구 불필요", not msg.tool_calls, s, n, (msg.content or "")[:40]))
    for _ in range(2):
        msg, s, n = ask(client, model, CITE_PROMPT, with_tool=False)
        ok, note = check_citations(msg.content or "", set(EVIDENCE))
        results.append(Result("③ 인용 초안", ok, s, n, note))
    return results


def show(model: str, results: list[Result]) -> bool:
    table = Table(title=f"LLM 점검 · {model} · 한도 {LIMIT_S:.0f}초")
    for col in ("묶음", "결과", "초", "토큰", "메모"):
        table.add_column(col, justify="right" if col in ("초", "토큰") else "left")
    for r in results:
        table.add_row(
            r.group, "[green]OK" if r.ok else "[red]FAIL", f"{r.seconds:.1f}", str(r.tokens), r.note
        )
    console.print(table)
    core = [r for r in results if r.group.startswith("①")]
    passed = all(r.ok for r in core)
    color = "green" if passed else "red"
    verdict = "통과" if passed else "미달"
    console.print(f"[{color}]도구 호출 {sum(r.ok for r in core)}/{len(core)} → {verdict}[/]")
    return passed


@app.command()
def probe() -> None:
    """세 묶음을 llama-server에 보내 표로 보인다. 도구 호출 5/5 미달이면 종료 코드 1."""
    client = OpenAI(base_url=settings.llm_base_url, api_key="local", timeout=60)
    model = client.models.list().data[0].id
    if not show(model, run(client, model)):
        raise typer.Exit(1)
