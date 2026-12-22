"""MCP 서버: agent/tools.py의 도구 5개를 외부 AI 클라이언트에도 공개(ADR 0014).

실행: uv run --extra agent --extra graph aml-mcp  (stdio. Claude Desktop 등이 이 프로세스를 띄운다)
도구는 전부 {"facts": [...], "evidence_ids": [...]}를 돌려준다. 쓰기는 save_str_draft뿐.
"""

from datetime import date
from functools import cache

from mcp.server.mcpserver import MCPServer

from aml_kg.agent import tools
from aml_kg.agent.facts import Pack
from aml_kg.eval.split import DEFAULT_MODEL
from aml_kg.graph import store

mcp = MCPServer(
    "aml-kg", instructions="AML 경보 조사 도구. 읽기 전용, 결과는 근거 id가 붙은 사실 목록."
)


@cache
def driver():
    return store.connect()


@mcp.tool()
def get_alert(account: str, alert_date: str, model: str = DEFAULT_MODEL) -> dict:
    """경보(계좌, 날짜)의 점수·구간과 그날 특징 요약. alert_date는 YYYY-MM-DD."""
    return Pack(tools.get_alert(account, date.fromisoformat(alert_date), model)).to_dict()


@mcp.tool()
def get_neighbors(account: str, hops: int = 1, limit: int = 50) -> dict:
    """계좌의 거래 상대(1~2단계)와 거래 목록, 금액 큰 순."""
    return Pack(tools.get_neighbors(driver(), account, hops, limit)).to_dict()


@mcp.tool()
def check_sanctions(account: str) -> dict:
    """계좌 소유 고객(합성 KYC) 이름을 OpenSanctions 명단과 완전 일치 대조."""
    return Pack(tools.check_sanctions(driver(), account)).to_dict()


@mcp.tool()
def run_cypher_readonly(cypher: str, limit: int = 200) -> dict:
    """MATCH로 시작하는 읽기 전용 Cypher. 쓰기 단어가 있으면 거부."""
    return Pack(tools.run_cypher_readonly(driver(), cypher, limit)).to_dict()


@mcp.tool()
def save_str_draft(account: str, alert_date: str, body: str, cited_ids: list[str]) -> dict:
    """STR 초안을 인용 검사 뒤 status=draft로 저장. 문장마다 [id]가 없으면 거부. 제출 기능 없음."""
    fact = tools.save_str_draft(account, date.fromisoformat(alert_date), body, cited_ids)
    return Pack([fact]).to_dict()


def main() -> None:
    mcp.run()
