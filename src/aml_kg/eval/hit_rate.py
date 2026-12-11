"""패턴별 사건 적중률@경보 예산(ADR 0009). 순수 함수, 결과를 보기 전에 고정.

경보 = (account, alert_date, score). 예산 N = 평가 기간 경보 중 점수 상위 N건.
사건 적중 = 사건의 세탁 거래 중 하나라도 (보낸·받은 계좌, 거래 날짜)가 예산 안 경보와 같다.
주 표는 걸친 사건(학습·평가 양쪽에 거래가 있는 사건)을 뺀 평가 사건, 보조 표는 전부.
"""

import math

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg.eval.split import EVAL_START, MAIN_BUDGET, Split

Z95 = 1.96


def wilson(k: int, n: int) -> tuple[float, float]:
    """적중 k/n의 Wilson 95% 구간. n = 0이면 (0, 1)."""
    if n == 0:
        return 0.0, 1.0
    p, z2 = k / n, Z95**2
    center = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, center - half), min(1.0, center + half)


def account_id(bank: pa.Array, number: pa.Array) -> pa.Array:
    """거래의 은행 코드(앞 0 1~2개)를 떼어 계좌 id 'BankID:번호'로(architecture 5.2)."""
    return pc.binary_join_element_wise(pc.utf8_ltrim(bank, "0"), number, ":")


def laundering_days(labels: pa.Table, tx: pa.Table) -> pa.Table:
    """세탁 거래를 (pattern_id, account, day) 행으로 펼친다. 보낸 계좌·받은 계좌 각 한 줄."""
    rows = labels.filter(labels["is_laundering"]).join(tx, "tx_id")
    day = pc.cast(rows["ts"], pa.date32())
    parts = [
        pa.table(
            {
                "pattern_id": rows["pattern_id"],
                "account": account_id(rows[f"{side}_bank"], rows[f"{side}_account"]),
                "day": day,
            }
        )
        for side in ("from", "to")
    ]
    return pa.concat_tables(parts)


def select(alerts: pa.Table, n: int) -> pa.Table:
    """평가 기간 경보 중 점수 상위 n건."""
    start = pa.scalar(EVAL_START.date(), pa.date32())
    eval_alerts = alerts.filter(pc.greater_equal(alerts["alert_date"], start))
    return eval_alerts.sort_by([("score", "descending")]).slice(0, n)


def hit_patterns(selected: pa.Table, days: pa.Table) -> set[int]:
    """예산 안 경보와 (계좌, 날짜)가 같은 세탁 거래가 있는 사건 id 집합."""
    keys = selected.select(["account", "alert_date"]).rename_columns(["account", "day"])
    hit = days.join(keys, ["account", "day"], join_type="inner")
    return set(pc.unique(hit["pattern_id"]).to_pylist())


def _row(name: str, ids: list[int], hits: set[int]) -> dict:
    k, n = sum(i in hits for i in ids), len(ids)
    low, high = wilson(k, n)
    return {"pattern_type": name, "eval": n, "hit": k, "rate": k / n if n else 0.0,
            "low": low, "high": high}  # fmt: skip


def by_type(split: Split, hits: set[int], exclude_straddling: bool) -> list[dict]:
    """패턴 종류별 (평가 사건, 적중, 적중률, Wilson 구간). 마지막 행은 전체."""
    p = split.patterns.filter(split.patterns["in_eval"])
    if exclude_straddling:
        p = p.filter(pc.invert(p["straddles"]))
    types = sorted(set(p["pattern_type"].to_pylist()))
    rows = [
        _row(t, p.filter(pc.equal(p["pattern_type"], t))["pattern_id"].to_pylist(), hits)
        for t in types
    ]
    return rows + [_row("전체", p["pattern_id"].to_pylist(), hits)]


def report(split: Split, alerts: pa.Table, days: pa.Table) -> dict:
    """주 표(걸침 제외, 주 예산)·보조 표(평가 사건 전부)·예산별 전체 적중률(걸침 제외)."""
    hits = {m: hit_patterns(select(alerts, n), days) for m, n in split.budgets.items()}
    return {
        "main": by_type(split, hits[MAIN_BUDGET], exclude_straddling=True),
        "all": by_type(split, hits[MAIN_BUDGET], exclude_straddling=False),
        "budgets": {m: by_type(split, h, exclude_straddling=True)[-1] for m, h in hits.items()},
    }


def ranked(alerts: pa.Table) -> pa.Table:
    """평가 기간 경보에 점수 순 등수(1부터)를 붙인다."""
    a = select(alerts, alerts.num_rows)
    return a.append_column("rank", pa.array(np.arange(1, a.num_rows + 1)))


def usd_tx(labels: pa.Table, tx: pa.Table) -> pa.Table:
    """사건별 세탁 거래 수와 그중 달러 거래 수(보낸 쪽 또는 받은 쪽이 달러)."""
    rows = labels.filter(labels["is_laundering"]).join(tx, "tx_id")
    usd = pc.or_(
        pc.equal(rows["currency_paid"], "US Dollar"),
        pc.equal(rows["currency_received"], "US Dollar"),
    )
    rows = rows.append_column("usd", pc.cast(usd, pa.int64()))
    return rows.group_by("pattern_id").aggregate([("tx_id", "count"), ("usd", "sum")])


def misses(split: Split, alerts: pa.Table, days: pa.Table, feature_keys: pa.Table,
           usd: pa.Table) -> list[dict]:  # fmt: skip
    """주 예산에서 못 잡은 평가 사건마다: 종류, 걸침, 거래(달러), 특징 표 행, 최고 점수·등수.

    특징 표 행 0 → 시험지에 없음(달러 외). 행은 있는데 등수가 예산 밖 → 모델이 낮게 봄.
    """
    n = split.budgets[MAIN_BUDGET]
    hit = hit_patterns(select(alerts, n), days)
    p = split.patterns.filter(split.patterns["in_eval"]).to_pylist()
    keys = feature_keys.select(["account", "day"])
    in_feats = days.join(keys, ["account", "day"], join_type="inner").group_by("pattern_id")
    feat_rows = {
        r["pattern_id"]: r["account_count"]
        for r in in_feats.aggregate([("account", "count")]).to_pylist()
    }
    r = (
        ranked(alerts)
        .select(["account", "alert_date", "score", "rank"])
        .rename_columns(["account", "day", "score", "rank"])
    )
    best = days.join(r, ["account", "day"], join_type="inner").group_by("pattern_id")
    best = {
        x["pattern_id"]: x for x in best.aggregate([("score", "max"), ("rank", "min")]).to_pylist()
    }
    usd_by = {x["pattern_id"]: x for x in usd.to_pylist()}
    out = []
    for pat in p:
        pid = pat["pattern_id"]
        if pid in hit:
            continue
        b, u = best.get(pid), usd_by.get(pid, {})
        out.append({
            "pattern_id": pid, "pattern_type": pat["pattern_type"], "straddles": pat["straddles"],
            "tx": u.get("tx_id_count", 0), "usd_tx": u.get("usd_sum", 0),
            "feature_rows": feat_rows.get(pid, 0),
            "best_score": b["score_max"] if b else None, "best_rank": b["rank_min"] if b else None,
        })  # fmt: skip
    return sorted(out, key=lambda x: (x["pattern_type"], x["pattern_id"]))
