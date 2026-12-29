"""매칭 모양 함수·비교군·채점(ADR 0019). 장난감 데이터, 외부 서비스 없음. splink는 match extra."""

import random
import string

import pyarrow as pa
import pytest

from aml_kg.match import FUZZ_MIN, MATCH_PROB, evaluate, fuzzy, prep
from aml_kg.sanctions import plant

PLANTED = [
    ("typo", "Viktor Petrov", "Viktor Petrob"),
    ("swap", "Viktor Petrov", "Petrov Viktor"),
    ("squash", "Al-Rashid Trading Co.", "AlRashid Trading Co"),
]


def test_record_normalizes_both_sides_alike():
    r = prep.record("c1", "c1", "  al-Rashid  trading, co. ", "1962-11-11", "ru")
    assert r["name_norm"] == "ALRASHIDTRADINGCO" and r["name_sorted"] == "ALCORASHIDTRADING"
    assert (r["first3"], r["last3"], r["birth_year"], r["nationality"]) == (
        "AL",
        "CO",
        "1962",
        "RU",
    )
    assert prep.record("c2", "c2", "X", None, None)["birth_year"] is None
    for variant, source, planted in PLANTED:
        a, b = prep.record("a", "a", source, None, None), prep.record("b", "b", planted, None, None)
        if variant == "swap":
            assert a["name_sorted"] == b["name_sorted"]
        if variant == "squash":
            assert a["name_norm"] == b["name_norm"]


def test_fuzzy_score_catches_three_variants_and_index_agrees():
    for _, source, planted in PLANTED:
        assert fuzzy.score(source, planted) >= FUZZ_MIN
    assert fuzzy.score("Viktor Petrov", "Maria Gonzalez") < 50
    index = fuzzy.Index(["Maria Gonzalez", "Viktor Petrov", "Al-Rashid Trading Co."])
    assert index.best("Petrov Viktor") == ("Viktor Petrov", 100.0)
    assert fuzzy.Index([]).best("x") == ("", 0.0)


def test_prf_and_planted_recall_and_outside_rate():
    pairs = [
        evaluate.PairRow(1, True, ["A"], ["A"], (None, None), (None, None)),
        evaluate.PairRow(2, False, ["A"], ["B"], (None, None), (None, None)),
        evaluate.PairRow(3, True, ["C"], ["D"], (None, None), (None, None)),
    ]
    r = evaluate.prf(pairs, {1: 0.9, 2: 0.9}, 0.5)  # 3번은 점수 없음 → 0 → 놓침
    assert (r["tp"], r["fp"], r["fn"]) == (1, 1, 1) and r["precision"] == 0.5 == r["recall"]
    planted = [
        {"customer_id": "c1", "sanction_id": "s1", "variant": "typo"},
        {"customer_id": "c2", "sanction_id": "s2", "variant": "swap"},
    ]
    got = evaluate.planted_recall(planted, {("c1", "s1"): 0.7}, MATCH_PROB)
    assert got == {"typo": (1, 1), "swap": (0, 1), "전체": (1, 2)}
    assert evaluate.outside_rate({"c1", "c9"}, ["c1", "c2", "c9"], {"c1"}) == (1, 2)


def test_sample_pairs_filters_schema_and_latin_and_caps_names():
    import pyarrow as pa

    def row(i, ls, rs, lc, rc, j="positive"):
        return {"pair_id": i, "judgement": j, "left_schema": ls, "right_schema": rs,
                "left_caption": lc, "right_caption": rc, "left_names": [lc, *"abcdefghi"],
                "right_names": [rc], "left_birth_date": None, "left_nationality": "ru",
                "right_birth_date": "1962", "right_nationality": None}  # fmt: skip

    table = pa.Table.from_pylist([
        row(1, "Person", "Person", "John Doe", "Jon Doe"),
        row(2, "Vessel", "Person", "Ship", "John"),  # schema 밖
        row(3, "Person", "Person", "Иван", "Ivan"),  # 비라틴
    ])  # fmt: skip
    pairs = evaluate.sample_pairs(table, n=10)
    assert [p.pair_id for p in pairs] == [1] and len(pairs[0].left) == evaluate.NAMES_CAP
    left, right = evaluate.pair_records(pairs)
    assert len(left) == 5 and right[0]["pair_id"] == 1 and right[0]["birth_year"] == "1962"


def test_coincidence_rate_counts_every_pair_and_floors_at_one():
    pytest.importorskip("splink")
    from aml_kg.match import model

    left = [{"k": "A"}, {"k": "A"}, {"k": "B"}, {"k": None}]
    right = [{"k": "A"}, {"k": "C"}]
    assert model.coincidence_rate(left, right, "k") == 2 / 6  # A·A 두 쌍 / 3×2, None 제외
    assert model.coincidence_rate(left, [{"k": "Z"}], "k") == 1 / 3  # 0쌍은 한 쌍으로 바닥
    rec = lambda i, n: prep.record(str(i), str(i), n, None, None)  # noqa: E731
    left, right = [rec(1, "Kim Min"), rec(2, "Kim Min")], [rec(3, "Min Kim"), rec(4, "Kim Min")]
    us = model.name_u(left, right)
    assert us[0] == 0.5 and us[1] == 0.5  # 완전 일치 2/4, 정렬만 일치 2/4
    assert us[2:4] == (0.25, 0.25) and abs(sum(us) - 1) < 1e-12  # 측정 0번 → 한 쌍 바닥, 합 1
    sim = model.similarity_u(
        [rec(1, "Viktor Petrob"), rec(2, "Hotel Oasis")], [rec(3, "Viktor Petrov"), rec(4, "Zzz")]
    )
    assert sim[0] == 1 / 4  # 편집 거리 1 쌍 하나(Petrob↔Petrov), 나머지는 바닥


def test_train_pairs_never_overlap_eval_sample():
    row = {
        "left_schema": "Person", "right_schema": "Person", "judgement": "positive",
        "left_caption": "A B", "right_caption": "A B", "left_names": [], "right_names": [],
        "left_birth_date": None, "left_nationality": None,
        "right_birth_date": None, "right_nationality": None,
    }  # fmt: skip
    table = pa.Table.from_pylist([{**row, "pair_id": i} for i in range(50)])
    held = {p.pair_id for p in evaluate.sample_pairs(table, n=20)}
    train = {p.pair_id for p in evaluate.train_pairs(table, n=25, eval_n=20)}
    assert len(held) == 20 and len(train) == 25 and not held & train
    assert len(evaluate.train_pairs(table, n=99, eval_n=20)) == 30  # 남은 것이 전부


def test_learn_m_counts_levels_in_positive_pairs(tmp_path):
    pytest.importorskip("splink")
    from aml_kg.match import model

    def pair(i, a, b, birth_l="1970-01-01", birth_r="1970-05-05", nat_r="KR"):
        left = {**prep.record(f"{i}|L", "L", a, birth_l, "KR"), "pair_id": i}
        return left, {**prep.record(f"{i}|R", "R", b, birth_r, nat_r), "pair_id": i}

    made = [
        pair(1, "Viktor Petrov", "Viktor Petrov"),  # 완전 일치
        pair(2, "Viktor Petrov", "Petrov Viktor"),  # 순서만 다름
        pair(3, "Viktor Petrov", "Viktor Petrob", nat_r="RU"),  # 글자 하나
        pair(4, "Viktor Petrov", "Hotel Oasis", birth_r=None),  # 다름, 생년 미상
        pair(5, "Viktor Petrov", "Viktor Petrov", "1980-01-01", "1990"),  # 음성 쌍: 세지 않는다
    ]
    left, right = [m[0] for m in made], [m[1] for m in made]
    learned = model.learn_m(model.train(left, right), left, right, {1, 2, 3, 4})
    assert learned.name == (2 / 9, 2 / 9, 2 / 9, 1 / 9, 2 / 9)  # 수준 5개에 +1씩, 쌍 4
    assert learned.birth == 4 / 5 and learned.nat == 4 / 6  # (3+1)/(3+2), (3+1)/(4+2)
    assert model.load_m(model.save_m(learned, tmp_path / "m.json")) == learned
    m = model.train(left, right, learned)
    assert model.predict(m, min_probability=0.0) is not None


def test_splink_toy_end_to_end_scores_exact_names_highest(tmp_path):
    pytest.importorskip("splink")
    from aml_kg.match import model

    rng = random.Random(0)

    def name():
        return " ".join("".join(rng.choices(string.ascii_uppercase, k=6)) for _ in range(2))

    sanction_names = [name() for _ in range(400)]
    customers = [prep.record(f"c{i}", f"c{i}", name(), "1970-01-01", "KR") for i in range(300)]
    for i in range(30):  # 심은 30: make plant와 같은 변형 함수로 10개씩
        variant = plant.VARIANTS[i % 3]
        new = plant.MUTATE[variant](sanction_names[i], rng)
        customers[i] = prep.record(f"c{i}", f"c{i}", new, "1970-01-01", "KR")
    sanction_names[399] = "Guillaume Pirotte"  # 이름만 같고 성이 다른 남남(덧붙임 4)
    customers[299] = prep.record("c299", "c299", "Guillaume Schmitt", "1970-01-01", "KR")
    sanctions = [
        prep.record(f"s{i}|1", f"s{i}", n, "1962", "ru") for i, n in enumerate(sanction_names)
    ]
    m = model.train(customers, sanctions)
    name_m = [
        lv["m_probability"]
        for c in m.linker.misc.save_model_to_json(None)["comparisons"]
        if c["output_column_name"] == "name"
        for lv in c["comparison_levels"]
        if "m_probability" in lv
    ]
    assert name_m == list(model.NAME_M)  # EM이 이름 m을 덮어쓰지 않는다
    df = model.predict(m, min_probability=0.0)
    rows = {(r["unique_id_l"], r["entity_id_r"]): r for r in df.to_dict("records")}
    assert model.explain(rows[("c299", "s399")]).startswith("이름 다름 ")  # 유사도 0.9대는 다름
    for i in range(30):
        r = rows.get((f"c{i}", f"s{i}"))
        if plant.VARIANTS[i % 3] == "typo":  # 글자 하나 바뀐 이름은 편집 거리 1로 잡힌다
            assert r is not None and model.explain(r).startswith("글자 하나 차이 +")
        else:  # squash·swap은 정규화로 완전 일치가 되어 경계 하한 위
            assert r["match_probability"] > 0.3 and model.explain(r).startswith(
                ("이름 완전 일치 +", "단어 순서만 다름 +")
            )
    assert sum((f"c{i}", f"s{i}") in rows for i in range(30)) >= 27
    table = model.to_table(df)
    assert set(table.column_names) == set(model.NAME_MATCHES.names)
    path = model.save(m, tmp_path / "model.json")
    pairs = [evaluate.PairRow(i, True, [sanction_names[i]], [customers[i]["name"]],
                              ("1962", "ru"), ("1962", "ru")) for i in range(30)]  # fmt: skip
    left, right = evaluate.pair_records(pairs)
    scored = model.score_pairs(model.load(left[:2], right[:2], path), left, right)
    assert len(scored) == 30 and all(v > 0 for v in scored.values())
