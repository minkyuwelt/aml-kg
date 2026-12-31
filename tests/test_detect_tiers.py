"""세 구간 경계(ADR 0011): 손으로 센 값과 같아야 한다. 장난감 데이터, 외부 서비스 없음."""

from datetime import date

import numpy as np
import pyarrow as pa
import pytest

from aml_kg.detect import labels, tiers


def alerts() -> pa.Table:
    # 보정 기간(09-08~09) 경보 2건, 그 뒤(09-10~) 경보 5건
    days = [date(2022, 9, 8), date(2022, 9, 9), date(2022, 9, 10), date(2022, 9, 11),
            date(2022, 9, 12), date(2022, 9, 13), date(2022, 9, 15)]  # fmt: skip
    return pa.table(
        {
            "model": ["m"] * 7,
            "account": ["1:A", "1:B", "1:C", "1:D", "1:E", "1:F", "1:G"],
            "alert_date": pa.array(days, pa.date32()),
            "score": [0.9, 0.5, 0.2, 0.05, 0.7, 0.1, 0.03],
            "tier": pa.array([None] * 7, pa.string()),
        }
    )


def laundering() -> pa.Table:
    # 사건 1: 1:A 09-08(0.9) + 꼬리 1:C 09-10(0.2) → 보정 최고 0.9 · 사건 2: 1:B 09-09 → 0.5 (보정)
    # 사건 3: 1:E 09-12(0.7) + 1:G 09-15(0.03) · 사건 4: 1:F 09-13(0.1) → 둘 다 확인 사건
    return pa.table(
        {
            "pattern_id": pa.array([1, 1, 2, 3, 3, 4], pa.int32()),
            "account": ["1:A", "1:C", "1:B", "1:E", "1:G", "1:F"],
            "day": pa.array(
                [
                    date(2022, 9, 8),
                    date(2022, 9, 10),
                    date(2022, 9, 9),
                    date(2022, 9, 12),
                    date(2022, 9, 15),
                    date(2022, 9, 13),
                ],
                pa.date32(),
            ),  # fmt: skip
        }
    )


def test_fit_green_is_lowest_event_best_with_margin_and_red_is_budget_rank():
    green, red = tiers.fit(alerts(), laundering(), budget=1)
    assert green == 0.5 * (
        1 - tiers.MARGIN
    )  # 사건 2 최고 0.5가 가장 낮다 (1:C의 0.2는 사건 1에 묻힘)
    assert red == 0.9  # 보정 기간 1등 점수


def test_fit_scores_a_calibration_event_by_all_its_alerts_not_only_the_window():
    # 사건 2의 뒤쪽 거래: 1:D 09-11을 0.95로 잡는다 → 사건 2는 0.5가 아니라 0.95 (ADR 0032)
    a = alerts().set_column(3, "score", pa.array([0.9, 0.5, 0.2, 0.95, 0.7, 0.1, 0.03]))
    tail = pa.table(
        {
            "pattern_id": pa.array([2], pa.int32()),
            "account": ["1:D"],
            "day": pa.array([date(2022, 9, 11)], pa.date32()),
        }
    )
    days = pa.concat_tables([laundering(), tail])
    assert tiers.calib_best(a, days) == {1: 0.9, 2: 0.95}  # 확인 사건 3·4는 들어가지 않는다
    green, red = tiers.fit(a, days, budget=1)
    assert green == 0.9 * (1 - tiers.MARGIN)
    assert red == 0.9  # RED는 보정 기간 경보의 예산 등수 그대로


def test_assign_and_missed_events():
    a = alerts()
    tiered = a.set_column(4, "tier", tiers.assign(a["score"].to_numpy(), (0.45, 0.9)))
    assert tiered["tier"].to_pylist() == [
        "red",
        "yellow",
        "green",
        "green",
        "yellow",
        "green",
        "green",
    ]
    # 확인 사건은 3·4. 사건 4(0.1)만 전부 green, 사건 3은 0.7로 잡힘
    assert tiers.check_events(laundering()) == {3, 4}
    assert tiers.missed_events(tiered, laundering()) == [4]
    # 사건 1은 보정 기간에 0.9로 잡혔고 09-10의 꼬리(0.2)만 green: 놓침이 아니라 참고 숫자
    assert tiers.green_tails(tiered, laundering()) == [1]
    assert tiers.summary(tiered)["green"] == 4


def test_green_if_missing_one_event_moves_up():
    g0, _ = tiers.green_if_missing(alerts(), laundering(), 0)
    g1, share = tiers.green_if_missing(alerts(), laundering(), 1)
    assert g0 < g1 == 0.9 * (1 - tiers.MARGIN) and 0 < share < 1


def test_floor_and_counted_margin_match_hand_count():
    # 보정 사건별 최고: 사건 2 = 0.5, 사건 1 = 0.9 → 0.5가 없었다면 경계는 0.9, 0.5는 44% 아래
    assert tiers.floor(alerts(), laundering()) == [(2, 0.5), (1, 0.9)]
    assert tiers.counted_margin(alerts(), laundering()) == pytest.approx(1 - 0.5 / 0.9)


def test_review_sample_is_deterministic_and_about_one_in_twenty():
    picks = [tiers.is_review_sample(f"1:{i}", date(2022, 9, 8)) for i in range(4000)]
    assert picks == [tiers.is_review_sample(f"1:{i}", date(2022, 9, 8)) for i in range(4000)]
    assert 0.03 < np.mean(picks) < 0.07


def test_count_between_counts_transactions_not_rows():
    assert (
        labels.count_between(laundering(), date(2022, 9, 8), date(2022, 9, 12)) == 1
    )  # 6줄 중 3줄 → 거래 1.5 → 1


def test_events_between_counts_distinct_patterns():
    assert tiers.events_between(laundering(), date(2022, 9, 8), date(2022, 9, 12)) == 2
    assert tiers.events_between(laundering(), date(2022, 9, 12)) == 2


def test_without_green_turns_green_into_yellow_only():
    a = alerts()
    tiered = a.set_column(4, "tier", tiers.assign(a["score"].to_numpy(), (0.45, 0.9)))
    assert tiers.without_green(tiered)["tier"].to_pylist() == ["red"] + ["yellow"] * 6


def second() -> pa.Table:
    # 행 순서를 뒤집어 둔다(judged는 alerts 순서를 지켜야 한다). 1:B만 더 높게(0.8) 본다
    a = alerts()
    score = [0.1, 0.8, 0.1, 0.01, 0.1, 0.05, 0.01]
    return a.set_column(3, "score", pa.array(score)).take(list(range(6, -1, -1)))


def test_judged_takes_higher_score_and_keeps_row_order():
    j = tiers.judged(alerts(), second())
    assert j["account"].to_pylist() == alerts()["account"].to_pylist()
    assert j["score"].to_pylist() == [0.9, 0.8, 0.2, 0.05, 0.7, 0.1, 0.03]


def test_fit_with_judge_moves_green_only():
    a = alerts()
    green, red = tiers.fit(a, laundering(), budget=1, judge=tiers.judged(a, second()))
    assert green == 0.8 * (1 - tiers.MARGIN)  # 사건 2의 최고가 0.5 → 0.8
    assert red == 0.9  # RED는 자기 점수 그대로


def test_assign_with_judge_needs_both_low_for_green():
    a = alerts()
    judge = tiers.judged(a, second())["score"].to_numpy()
    tier = tiers.assign(a["score"].to_numpy(), (0.6, 0.9), judge).to_pylist()
    # 1:B는 자기 점수 0.5 < 0.6이지만 다른 모델이 0.8이라 green이 아니다
    assert tier == ["red", "yellow", "green", "green", "yellow", "green", "green"]


def test_judged_fails_when_second_model_lacks_rows():
    with pytest.raises(SystemExit):
        tiers.judged(alerts(), second().slice(0, 5))


def test_bounds_are_ordered_constants():
    assert all(0 < g < r <= 1 for g, r in tiers.BOUNDS.values())
