# 시간 분할·경보 예산(make eval-split) 클라우드 실측
2026-12-08 · 클라우드 컨테이너(stream+query) · 브랜치 `claude/eval-split` · 합성 2만 행(`docs/runs/2026-12-08-eval-labels-cloud.md`)

## 명령
```
make eval-split
```

## 출력 (핵심만)
| 구간 | 거래 | 라벨 1 | 사건 |
|---|---|---|---|
| 학습 (< 09-08) | 14,016 | 10 | 3 |
| 평가 (≥ 09-08) | 6,001 | 1 | 0 |
| 걸친 사건 | | | 0 |

패턴별: CYCLE 1 / FAN-IN 1 / FAN-OUT 1, 평가 0. 경보 예산 N(0.5/1/2/4배) = 0/1/2/4. 0.5초.

## 판정
세 표 읽기·조인·집계가 창고 데이터로 돈다. 합성 사건이 전부 09-01~03에 있어 평가 사건 0은 예상대로.
실제 HI-Small 결과(평가 사건 약 110개 예상, ADR 0007)는 아래 "맥 본 실행" 절.

## 메모
- 컨테이너 재시작 뒤 `/etc/hosts`의 `seaweedfs` 줄이 사라져 `Could not resolve host: seaweedfs`. 다시 넣으면 됨(infra/README.md).
- 단일 명령 typer 앱은 하위 명령 이름을 받지 않아 `aml-eval split`이 실패했다. `@app.callback()`을 두면 하위 명령 모드가 된다.

## 맥 본 실행
(508만 건 결과를 여기 적는다)
