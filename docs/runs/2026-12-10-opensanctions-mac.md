# OpenSanctions 명단·Pairs 내려받기 (맥)
2026-12-10 · 맥 · 적재기 설계 전 형식 확인

## 명령
`curl -sSL …/latest/sanctions/index.json`(307 → `20261209194705-dvx`), `entities.ftm.json` 내려받기, `hf download sanctions-er-anon/opensanctions_pairs`(승인 뒤), README·표본 1,000쌍 확인.

## 출력
| 항목 | 값 |
|---|---|
| 명단 갱신 시각 / 엔티티 수 | 2026-12-09T19:47:05 / 311,889 |
| entities.ftm.json / targets.simple.csv | 391 MB / 85 MB |
| Pairs pairs.json.gz / clusters.jsonl.gz / sample_1000.json | 390 MB / 22 MB / 4.1 MB |
| Pairs 쌍 수 / positive | 755,540 / 76.9% (README) |

첫 쌍: OFAC `Aliasghar Norouzi` ↔ GB `Ali Asghar Nourouzi`, 생년 1962-11-11·여권 번호 같음 → positive.

## 판정
형식 확정. Pairs의 left/right가 명단과 같은 FtM 구조라 펴는 코드 하나로 둘 다 처리(`src/aml_kg/sanctions/ftm.py`). `latest` 주소는 리다이렉트라 `-L` 필요. HF 데이터셋은 승인제(조건 3개 동의, 자동 승인).

## 맥 본 실행 (make sanctions → plant → sanctions-count)

첫 `make sanctions`는 Lakekeeper(8181)가 꺼져 있어 적재 직전에 `Connection refused`로 멈췸. `make up P=stream && make up P=query` 뒤 재실행. 코드 수정 없음.

### make sanctions-check (명단 앞 10,000줄, Pairs 1,000쌍) — 0.3초

| 값 | 수 |
|---|---|
| Person / Organization / Company | 3,833 / 3,456 / 242 |
| Pairs positive / negative | 855 / 145 |
| 이름 | 33,147개(엔티티당 4.4) |

### make sanctions (전체) — 17.5초

| 표 | 건수 |
|---|---|
| aml.sanctions | 61,802 (Person 41,373 / Organization 17,839 / Company 2,590) |
| aml.sanction_names | 287,625 (엔티티당 4.7) |
| eval.sanction_pairs | 755,540 (positive 581,149 / negative 174,391) |

Pairs 비율 76.9%는 HF README 수치와 일치. 새 표라 `Delete operation did not match any records` 경고가 나오는데 덮어쓰기에서 지울 행이 없다는 뜻으로 정상.

### make plant-check → make plant

변형별 수: typo 113 / squash 95 / swap 92, 합계 300. 표본 5명 모두 swap인 것은 정렬 순서 우연.
`make plant`: aml.kyc_customers 166,203, eval.planted_matches 300.

### make sanctions-count

```
sanctions        61802
sanction_names   287625
sanction_pairs   755540
planted / applied  300 / 300
```

판정: 통과. 심은 300명의 이름이 kyc_customers에 전부 반영됨.
