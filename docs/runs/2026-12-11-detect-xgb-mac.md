# XGBoost 기준선 맥 실측 (2026-12-11)
맥북 M6 32GB · PR #34 · 특징 표 934,638행(`docs/runs/2026-12-11-features-cloud.md`) · GDS 속성(`docs/runs/2026-12-10-gds-mac.md`).

## 명령
```
make detect-check → make detect-sample → make detect-xgb → make eval-hit A=--model=xgb_graph
make detect-xgb G=--no-graph → make eval-hit A=--model=xgb_tabular
```

## 입력
| 항목 | 값 |
|---|---|
| 행(학습 / 평가) | 661,871 / 272,767 |
| 라벨 1(학습 / 평가) | 2,083 (0.3%) / 1,520 (0.6%) |
| 특징 표에 없는 세탁 사건(달러 외) | **108 / 370 (29%)** |

## 결과 (주 표: 걸친 사건 제외 113개, 예산 4,300)
| 모델 | 열 | 적중 | 전체 216 | 학습 시간 |
|---|---|---|---|---|
| xgb_tabular | 9 | 71 (63% [54, 71]) | 136 (63%) | 18.3초 |
| xgb_graph | 11 (+pagerank, community_size) | 70 (62% [53, 70]) | 138 (64%) | 25.5초 |

패턴별(xgb_graph / xgb_tabular, 적중/평가): BIPARTITE 8/18 / 8 · CYCLE 7/12 / 7 · FAN-IN 10/15 / 11 · FAN-OUT 7/10 / 6 ·
GATHER-SCATTER 15/18 / 15 · RANDOM 9/15 / 10 · SCATTER-GATHER 8/14 / 8 · STACK 6/11 / 6.
예산별(xgb_graph, 113개): 0.5배 61 · 1배 68 · 2배 70 · 4배 72. xgb_tabular: 61 · 67 · 71 · 72.
중요도 상위(gain, xgb_graph): n_counterparties_day 792, rapid_out_ratio_2h 753, cnt_out_day 620, cnt_in_day 562, sum_in_day 452.
평균 점수(평가, 라벨 1 / 0): xgb_graph 0.639 / 0.140, xgb_tabular 0.670 / 0.197.

## 판정
기준선 **63%**(주 표). 그래프 열 두 개는 효과 없음(1건 차이, 중요도 상위 5에 없음). 이 숫자가 GARG식 특징·GNN이 넘어야 할 기준.

## 해석
- 예산 8배(1,075 → 8,600)에서 적중 61 → 72로 거의 안 오른다. 잡을 수 있는 사건은 상위 1,075건 안에서 대부분 잡혔고,
  나머지 약 40개는 경보 목록 어디에도 없다. 달러 외 사건 108개(29%)가 후보. `make eval-misses`로 사건별 확인(다음 run).
- pagerank·커뮤니티 크기는 기간 전체로 한 번 계산한 계좌 고정값이라 "그날 이상했나"를 가르지 못한 것으로 본다.
  Louvain 커뮤니티 14만 개(평균 3.5계좌)는 거래 밀도 기준이라 세탁 묶음과 겹친다는 보장이 없다.
- 패턴별 사건이 10~18개라 구간이 ±20%p. 패턴별 차이는 참고치(ADR 0009).

## 메모
- 첫 실행이 Lakekeeper 안 뜬 상태에서 traceback으로 죽어 접속 실패를 한 줄로 끊게 고쳤다(창고·Neo4j·Trino 셋 다).
- `aml.alerts` 첫 쓰기의 pyiceberg "지울 행 없음" 경고 억제.
