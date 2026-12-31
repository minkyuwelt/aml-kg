"""세탁 사건 하나를 모델이 왜 낮게 보는지 센다. 읽기 전용(창고·Neo4j에 아무것도 쓰지 않는다).
torch는 부르지 않는다. 인자: 사건 번호(기본 291). XGBoost 20개를 다시 학습해 4~5분 걸린다."""

import sys
import time

import numpy as np
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.detect import data, labels, xgb
from aml_kg.eval.hit_rate import account_id, laundering_days

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 291
SHOW = (*data.TABLE_COLUMNS, *data.GRAPH_COLUMNS)
t0 = time.time()

tx = lake.read("aml", "transactions")
lab = lake.read("eval", "tx_labels")
pats = lake.read("eval", "patterns")
tx = tx.append_column("src", account_id(tx["from_bank"], tx["from_account"]))
tx = tx.append_column("dst", account_id(tx["to_bank"], tx["to_account"]))

kind = pats.filter(pc.equal(pats["pattern_id"], PID))["pattern_type"].to_pylist()
print(f"== 1. 사건 {PID}({kind[0] if kind else '?'})의 거래")
ids = lab.filter(pc.equal(lab["pattern_id"], PID))["tx_id"]
event = tx.filter(pc.is_in(tx["tx_id"], value_set=ids)).sort_by("ts")
for r in event.to_pylist():
    print(f"{r['ts']} | {r['src']} -> {r['dst']} | {r['amount_paid']:,.2f} {r['currency_paid']}"
          f" -> {r['amount_received']:,.2f} {r['currency_received']} | {r['channel']}")
accounts = sorted(set(event["src"].to_pylist()) | set(event["dst"].to_pylist()))
print(f"거래 {event.num_rows}건, 계좌 {len(accounts)}개")

m = data.load(True, with_gnn=True)
y = labels.attach(m.keys, laundering_days(lab, tx.select(list(labels.TX_COLUMNS))))
is_eval = m.is_eval
acc = np.array(m.keys["account"].to_pylist())
day = np.array([str(d) for d in m.keys["day"].to_pylist()])
col = {c: i for i, c in enumerate(m.columns)}
event_days = {(a, str(r["ts"].date())) for r in event.to_pylist() for a in (r["src"], r["dst"])}

print("\n== 2. 특징 표의 행. ★ = 이 사건의 거래가 있는 (계좌, 날짜). '아래 %' = 평가 기간 행 중 이 값 이하인 비율")
picked = []
for a in accounts:
    rows = np.flatnonzero(acc == a)
    rows = rows[np.argsort(day[rows])]
    days = " ".join(f"{day[i][5:]}{'★' if (a, day[i]) in event_days else ''}" for i in rows)
    print(f"-- {a}: 행 {len(rows)}개 · {days}")
    for i in rows:
        if (a, day[i]) in event_days and is_eval[i]:
            picked.append(i)
            print(f"   {day[i]} 라벨 {y[i]}")
            for c in SHOW:
                v = m.x[i, col[c]]
                print(f"      {c:26s} {v:16.4f}   아래 {float(np.mean(m.x[is_eval, col[c]] <= v)):6.1%}")
            gs = [m.x[i, col[data.gnn_columns(s)[-1]]] for s in range(data.GNN_SEEDS)]
            print(f"      {'gnn_score(seed 0·1·2)':26s} " + " · ".join(f"{g:.4f}" for g in gs))

print("\n== 3. 창고에 있는 점수와 근거(★ 행만). 🟢 판단 점수 = xgb_gnn·xgb_graph 중 높은 쪽")
for a in accounts:
    al = lake.read("aml", "alerts", where=f"account = '{a}'")
    for r in sorted(al.to_pylist(), key=lambda r: (str(r["alert_date"]), r["model"])):
        if (a, str(r["alert_date"])) in event_days:
            why = ", ".join(e.split("#")[1] for e in r["evidence_ids"] if "#" in e)
            print(f"{a} {r['alert_date']} {r['model']:12s} {r['score']:.4f} {r['tier'] or '-':6s} {why}")

print(f"\n== 4. 다시 학습해서 본 열별 기여(로짓: +면 의심 쪽, -면 정상 쪽) · 여기까지 {time.time() - t0:.0f}s")
groups = {
    "거래 열 11개": list(data.TABLE_COLUMNS), "그래프 열 2개": list(data.GRAPH_COLUMNS),
    "gnn_0~31": [c for c in data.GNN_COLUMNS if c != "gnn_score"], "gnn_score": ["gnn_score"],
}  # fmt: skip
base = data.Matrix(m.keys, m.x[:, : len(SHOW)], m.columns[: len(SHOW)])
for name, views in (("xgb_graph", [base]), ("xgb_gnn", data.gnn_members(m))):
    t = time.time()
    fits = [xgb.fit(v.x[~is_eval], y[~is_eval]) for v in views]
    score = np.mean([xgb.score(f, v.x[picked]) for f, v in zip(fits, views, strict=True)], axis=0)
    contrib = np.mean([xgb.contribs(f, v.x[picked]) for f, v in zip(fits, views, strict=True)], axis=0)
    names = views[0].columns
    at = {c: j for j, c in enumerate(names)}
    print(f"[{name}] 모델 {sum(map(len, fits))}개 평균 · {time.time() - t:.0f}s")
    for i, s, row in zip(picked, score, contrib, strict=True):
        print(f"-- {acc[i]} {day[i]} · 점수 {s:.4f} (3번의 창고 점수와 같아야 함) · 기본값 {row[-1]:+.2f}")
        for g, cols in groups.items():
            have = [at[c] for c in cols if c in at]
            if have:
                print(f"   {g:14s} {float(row[have].sum()):+.2f}")
        order = np.argsort(row[: len(names)])
        print("   가장 깎은 열 5개: " + ", ".join(f"{names[j]} {row[j]:+.2f}" for j in order[:5]))
        print("   가장 올린 열 5개: " + ", ".join(f"{names[j]} {row[j]:+.2f}" for j in order[::-1][:5]))
