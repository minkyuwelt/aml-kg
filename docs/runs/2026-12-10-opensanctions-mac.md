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
(여기)
