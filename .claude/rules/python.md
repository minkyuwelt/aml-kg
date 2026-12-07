---
paths:
  - "src/**/*.py"
  - "scripts/**/*.py"
  - "tests/**/*.py"
---
# 파이썬 규칙

- Python 3.12, `uv`로 관리. 새 의존성은 `pyproject.toml`의 알맞은 extra에 넣고 `uv lock`.
- **가독성 우선.** 같은 코드가 두 번 나오면 함수로. 쓰지 않는 인자·분기·주석은 지운다. 함수는 한 화면(약 40줄) 안, 인자 5개 이하. 이름은 영어 동사+명사, 주석은 "왜"만 한국어로.
- 추상화는 세 번째 반복에서. 미리 일반화하지 않는다(클래스 계층, 플러그인 구조 금지).
- 스타일: ruff (line-length 100). 포맷은 저장 시 훅이 돌린다. 타입 힌트는 공개 함수에 필수.
- 구조: `src/aml_kg/<영역>/` (replay, lake, graph, match, detect, agent, mcp, eval). 영역 간 import는 아래 방향만: replay → lake → graph → detect/match → agent → mcp.
- 설정은 환경변수(`AML_*`)와 `pydantic-settings`. 코드에 주소·포트·경로를 박지 않는다. 기본값은 로컬 compose 기준.
- 로그는 `logging` 표준 모듈, 레벨 INFO. 진행 상황은 `rich` 진행바.
- 스크립트(`scripts/`)는 `typer` CLI. 오래 걸리는 것은 `--check`, `--limit N`, `--resume`을 제공(`.claude/rules/long-jobs.md`).
- 테스트: `tests/`에 pytest. 외부 서비스가 필요한 테스트는 `@pytest.mark.integration`, 기본 실행에서 제외.
- 멱등성: 적재·재생 스크립트는 두 번 돌려도 결과가 같아야 한다(MERGE, upsert, 체크포인트).
- 근거 ID: 경보·STR을 만드는 모든 함수는 `evidence_ids: list[str]`를 반환 또는 포함한다. 비어 있으면 예외.
