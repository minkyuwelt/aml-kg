"""LLM 점검기의 판정 규칙(서버 없이). 도구 호출 검사, 인용 검사, 라벨 미접촉."""

import re
from pathlib import Path
from types import SimpleNamespace

from aml_kg.llm import probe


def call(name: str, arguments: str) -> SimpleNamespace:
    return SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments))


def test_tool_call_ok() -> None:
    ok, _ = probe.check_tool_call(
        [call("get_account_summary", '{"account":"800042AB","date":"2022-09-05"}')]
    )
    assert ok


def test_tool_call_rejects_wrong_name_args_or_count() -> None:
    assert not probe.check_tool_call(None)[0]
    assert not probe.check_tool_call([call("other", "{}")])[0]
    assert not probe.check_tool_call(
        [call("get_account_summary", '{"account":"X","date":"2022-09-05"}')]
    )[0]
    assert not probe.check_tool_call([call("get_account_summary", "not json")])[0]


def test_citations() -> None:
    ids = {"E1", "E2"}
    assert probe.check_citations("계좌가 14건을 보냈다 [E1]. 받은 계좌는 신규다 [E2].", ids)[0]
    assert not probe.check_citations("계좌가 14건을 보냈다 [E1]. 받은 계좌는 신규다.", ids)[0]
    assert not probe.check_citations("계좌가 14건을 보냈다 [E9].", ids)[0]
    assert not probe.check_citations("", ids)[0]


def test_llm_package_never_touches_labels() -> None:
    for f in Path("src/aml_kg/llm").glob("*.py"):
        assert not re.search(r"^\s*(from|import)\s+aml_kg\.labels", f.read_text(), re.M), f
