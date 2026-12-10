# 제재 적재기·심기 클라우드 실측
2026-12-10 · 클라우드 컨테이너(stream+query) · 브랜치 `claude/opensanctions`

클라우드는 opensanctions.org·HF가 막혀 있어 Faker로 만든 가짜 FtM 명단 3,000건(Vessel·non-target 포함)과 가짜 Pairs 5,000쌍으로 돌렸다. 본 실행 숫자는 맥(`docs/runs/2026-12-10-opensanctions-mac.md`).

## 명령
```
make sanctions-check SANCTIONS=data/synthetic/sanctions.ftm.json PAIRS=data/synthetic/pairs.json.gz SNAPSHOT=synthetic
make sanctions       (같은 인자)
make plant-check → make plant → make plant (두 번째는 멱등 확인)
make sanctions-count
```

## 출력
| 항목 | 값 |
|---|---|
| sanctions (target·3 schema만) / sanction_names | 2,126 / 4,252 |
| eval.sanction_pairs | 5,000 |
| planted / applied | 300 / 300 |
| 변형 분포 | typo 109 · squash 96 · swap 95 |

`plant`를 두 번 돌려도 같은 300명·같은 이름(시드 = 0, 고객 선택 = sha1 순). 첫 판에서 한 단어 이름(`TATE-WALKER`)에 swap을 고르면 typo로 대체되는데 라벨은 swap으로 남는 문제 → 이름 모양에 맞는 변형만 고르게 수정(`plant.applicable`).

## 판정
네 표가 쓰이고 정답 300건이 모두 고객 표에 반영됨 → 통과. 전체 명단 31만 건·Pairs 75만 쌍 소요 시간은 맥에서.
