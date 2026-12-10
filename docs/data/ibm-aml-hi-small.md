# IBM AML HI-Small 데이터 메모 (EDA)

2026-12-08 · 맥에서 민규가 `head`·`cut`·`grep`으로 확인한 출력 기준. 다른 문서의 데이터 숫자는 이 파일을 가리킨다.
출처: Kaggle `ealtman2019/ibm-transactions-for-anti-money-laundering-aml`, 라이선스 CDLA-Sharing-1.0. 생성기 설명은 [IBM/AML-Data](https://github.com/IBM/AML-Data), 논문 [arXiv 2306.16424](https://arxiv.org/abs/2306.16424).

## 1. 왜 HI-Small인가

Kaggle 묶음은 6가지 버전(HI/LI × Small/Medium/Large) × 3파일 = 18개. HI = 세탁 비율이 높은 쪽(약 0.1%), LI = 낮은 쪽(약 0.05%). Small/Medium/Large는 거래 수(약 500만 / 3,000만 / 1억 8,000만).

- 4주·노트북(Docker 16GB)에 맞는 크기는 Small뿐. Large는 16GB 파일.
- Small 중 HI가 세탁 사례가 더 많다(약 5,000건 vs 약 3,500건). 패턴 8종을 각각 평가하려면 사례가 많아야 한다.
- IBM Multi-GNN 논문과 후속 연구가 HI-Small을 기본 벤치마크로 쓴다. 숫자 비교 기준이 생긴다.

## 2. 파일 세 개

`data/raw/ibm-aml/`에 둔다. git에 올리지 않는다.

| 파일 | 크기 | 내용 |
|---|---|---|
| `HI-Small_Trans.csv` | 454 MB, 약 508만 행 | 거래. 11열, 거래 ID 없음 |
| `HI-Small_accounts.csv` | 32 MB, 518,581행 | 계좌 → 소유 주체. 5열 |
| `HI-Small_Patterns.txt` | 316 KB | 세탁 사건 370개. BEGIN/END 블록 |

### 2.1 Trans (거래)

```
Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering
2022/09/01 00:20,010,8000EBD30,010,8000EBD30,3697.34,US Dollar,3697.34,US Dollar,Reinvestment,0
2022/09/01 00:20,03208,8000F4580,001,8000F5340,0.01,US Dollar,0.01,US Dollar,Cheque,0
```

**파일은 시간순이 아니다.** 앞부분이 09-01이고 끝이 09-10쯤이지만 09-18 거래가 중간에 섞여 있다. 파일 순서로 읽을 때 "지금까지 본 가장 늦은 시각"보다 1시간 이상 이른 행이 508만 중 494만(97.3%), 7일 이상 이른 행이 255만(측정: `docs/runs/2026-12-10-flink-features-mac.md`). 그래서 재생기(`aml_kg.replay`)는 전체를 읽어 Timestamp로 안정 정렬한 뒤 보낸다. `tx_id`는 정렬 전 행 번호다.

| 열 | 비고 |
|---|---|
| Timestamp | `2022/09/01 00:20`. 분 단위, 초 없음. 2022-09-01 ~ 09-18. 09-10까지가 99.98%, 09-11부터는 하루 400건 이하 꼬리(합 1,108건, `2026-12-08-partition-days-cloud.md`) |
| From Bank / To Bank | `010`, `03208`처럼 앞에 0이 붙은 코드. **문자열로 유지**(숫자로 바꾸면 `010`과 `10`이 합쳐진다) |
| Account (2번) | 열 이름이 겹친다. 읽을 때 `from_account`, `to_account`로 바꾼다. **은행을 넘어 유일하지 않다**: 번호 4개가 은행 두 곳에 나타남(양쪽 모두, 각 11건). 그래프 키는 `은행:번호`(`docs/runs/2026-12-08-account-key-mac.md`) |
| Amount Received / Receiving Currency | 받는 쪽 금액·통화 |
| Amount Paid / Payment Currency | 보내는 쪽. 환전 거래면 받는 쪽과 다르다 |
| Payment Format | 7가지(아래) |
| Is Laundering | 0/1. **스트림에 싣지 않는다**(ADR 0006) |

거래 ID가 없다. 재생기가 **CSV 행 번호**로 `tx_id`를 만든다(재실행해도 같은 값 → 중복 제거 가능).
첫 행처럼 보낸 계좌 = 받은 계좌인 `Reinvestment`는 그래프에서 자기 자신으로 가는 간선이 된다.

결제 방식 분포 (`cut -d, -f10 | sort | uniq -c`):

| Payment Format | 건수 | 비율 |
|---|---|---|
| Cheque | 1,864,331 | 36.7% |
| Credit Card | 1,323,324 | 26.1% |
| ACH | 600,797 | 11.8% |
| Cash | 490,891 | 9.7% |
| Reinvestment | 481,056 | 9.5% |
| Wire | 171,855 | 3.4% |
| Bitcoin | 146,091 | 2.9% |
| 합계 | 5,078,345 | |

### 2.2 accounts (계좌 → 소유 주체)

```
Bank Name,Bank ID,Account Number,Entity ID,Entity Name
Portugal Bank #4507,331579,80B779D80,80062E240,Sole Proprietorship #50438
Canada Bank #27,210,809D86900,800C998A0,Corporation #33520
```

**은행 코드 규칙**: 거래 파일의 은행 코드는 Bank ID 앞에 0이 **1개 또는 2개**(은행 29,924곳 / 604곳) 붙은 꼴이라 accounts만 보고 재현할 수 없다. 기준은 accounts의 Bank ID(앞 0 없음)이고, 거래 쪽이 앞 0을 떼서 맞춘다(`cast(from_bank as bigint)`). 이렇게 비교하면 거래의 (은행, 계좌) 515,088개가 **전부** accounts에 있고(accounts 518,581행 중 3,493개는 거래 없음), 주체는 166,207개(계좌 수 중위 1, 평균 3.1, 최대 7,820)다(`docs/runs/2026-12-08-accounts-join-mac.md`). `make kyc`가 이 규칙으로 `aml.accounts`를 적재한다.
`Entity Name`은 `<유형> #<번호>` 꼴이라 유형을 뽑을 수 있다. 이 파일이 있어 계좌 → 고객 구조를 합성으로 꾸밀 필요가 없다. 다만 **이름·생년·국적은 여전히 없다.** 제재 매칭용 합성 KYC는 이 `Entity ID`에 이름 등 속성을 덧붙이는 형태로 바뀐다(architecture 2절).

| Entity 유형 | 계좌 수 | 해석 |
|---|---|---|
| Partnership | 189,683 | 조합 |
| Corporation | 172,351 | 법인 |
| Sole Proprietorship | 149,048 | 개인사업자 |
| Country | 6,692 | 특수 주체 2개(아래) |
| Individual | 740 | 개인. 현실과 반대로 극소수 |
| Direct | 67 | 특수 주체 소수 |

**Country**: `Country #1`(Entity ID `800FE9980`) 하나가 6,677개 계좌를 거의 모든 은행에 갖고 있다. Crytpo Bank(데이터 자체 오타) 5,236개, National Bank of Pittsburgh 452개, Japan Bank 419개, 나머지는 수백 개 은행에 1~30개씩. `Country #2`(`8012544B0`)는 Russia Bank에만 15개.
공식 설명은 없지만 거래 분포로 정체가 드러난다(맥에서 awk로 확인, 2026-12-08). `Country #1` 계좌가 낀 거래 109,969건 중 **Bitcoin이 109,769건(99.8%)**, 나머지 결제 방식은 합쳐 200건. 데이터 전체 Bitcoin 146,091건의 75%가 이 주체를 거치고, 53,420건은 양쪽이 모두 `Country #1` 계좌(지갑 간 이동)다. 즉 생성기가 **암호화폐 세계(거래소·지갑 전체)를 주체 하나로 묶은 것**이고, 각 은행의 `Country #1` 계좌는 그 은행의 암호화폐 입출금 창구다.

| Country #1 거래 | 건수 |
|---|---|
| Bitcoin | 109,769 |
| ACH / Credit Card / Wire / Cheque / Cash / Reinvestment | 97 / 31 / 29 / 27 / 14 / 2 |
| 보낸 쪽 / 받는 쪽 / 양쪽 | 91,832 / 71,557 / 53,420 |
처리는 ADR 0008대로: 소유 관계로 계좌를 한 점에 묶지 않고 그래프 분석에서 뺀다. 10만 건이 모이는 허브라 넣으면 모든 계좌가 비트코인을 통해 이어진 것처럼 왜곡된다. Bitcoin으로 빠지는 통합 단계를 놓치지 않게 SENT 간선은 남긴다.

**Direct**: `Direct #1`, `Direct #2` 등 소수 주체가 여러 은행에 계좌를 둔다. 정체 불명. 67개뿐이라 "기타"로 두고 세탁 사건에 자주 나오면 그때 본다.

### 2.3 Patterns (세탁 사건 정답)

```
BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Max 16-degree Fan-Out
2022/09/01 00:06,021174,800737690,012,80011F990,2848.96,Euro,2848.96,Euro,ACH,1
…
END LAUNDERING ATTEMPT - FAN-OUT
```

블록 하나 = 세탁 사건(attempt) 하나. 안의 거래 줄은 Trans와 같은 11열, 라벨 전부 1. Trans의 라벨은 거래 한 건씩이지만 Patterns는 거래를 **사건으로 묶어** 준다. 평가의 "사건 적중" 정답지(ADR 0007).

| 패턴 | 사건 수 | 모양 |
|---|---|---|
| CYCLE | 54 | A→B→C→A 순환 |
| GATHER-SCATTER | 51 | 모으고 → 뿌리기 |
| BIPARTITE | 49 | 계좌 그룹 ↔ 계좌 그룹 |
| FAN-OUT | 48 | 하나 → 여럿 |
| SCATTER-GATHER | 44 | 뿌리고 → 모으기 |
| STACK | 43 | 뿌리기·모으기 여러 층 |
| RANDOM | 41 | 무작위 송금 |
| FAN-IN | 40 | 여럿 → 하나 |
| 합계 | 370 | |

실측(맥, `docs/runs/2026-12-08-eval-labels-cloud.md`): Trans 라벨 1은 5,177건, 그중 사건에 속한 거래는 3,209건(사건당 평균 8.7건), 나머지 1,968건은 어느 사건에도 안 속하는 세탁이다. 거래 단위 평가는 5,177건 전부, 사건 적중 평가는 370 사건만 쓴다. Patterns 3,209줄은 모두 Trans 행 정확히 하나와 맞았다(겹침 0, 못 찾음 0). 보여준 FAN-OUT 사건은 계좌 하나가 사흘 동안 11개 계좌로 보냈다.
Patterns 거래를 Trans 행과 잇는 열이 없다. 라벨 적재기(`src/aml_kg/labels/match.py`)가 라벨을 뺀 10열 내용 전체를 키로 맞춘다. 같은 키의 Trans 행이 여럿이고 전부 라벨 1이면 모두 그 사건으로 보고, 라벨 0이 섞이거나 한 거래가 두 사건에 걸리면 `patterns`를 쓰지 않고 멈춘다. 겹침·못 찾은 줄·사건 없는 라벨 1 건수의 실측은 `docs/runs/2026-12-08-eval-labels-cloud.md`(맥 본 실행 절).

## 3. 설계에 미치는 영향

| 결정 | 내용 | 기록 |
|---|---|---|
| `tx.raw` 계약 | 11필드(CSV 10열 + tx_id). 라벨 제외 | ADR 0006, architecture 5.1 |
| 라벨·사건 | 스트림 밖. Iceberg `eval` 네임스페이스에 별도 적재, 학습·평가 코드만 읽음 | ADR 0006 |
| 경보 단위 | 계좌 + 하루 | ADR 0007 |
| 시간 분할 | 09-01 ~ 09-07 학습, 09-08 이후 전부 평가(09-18까지 꼬리 포함). 평가 사건 약 110개(패턴별 약 15개 → 패턴별 점수는 흔들린다고 명시) | ADR 0007 |
| 특수 주체 | Country·Direct는 `Customer` 아님. 소유 관계로 묶지 않음 | ADR 0008 |
| KYC | accounts의 Entity를 뼈대로, 이름·생년·국적만 합성 | architecture 2절 |
| 특징 1차 후보 | 결제 방식별 비율, 환전 여부(통화 불일치), 자기 송금 제외 진출입 차수 | 1주차 |
