"""비교군: rapidfuzz 이름 점수 하나(0~100). 생년·국적은 섞지 않는다.
섞는 방법을 정당화할 수 없다는 것이 비교의 요점이다.

점수 = max(ratio(name_norm), token_sort_ratio(공백 정리한 대문자 이름)).
앞은 squash, 뒤는 swap 변형을 봐 준다.
"""

from rapidfuzz import fuzz, process

from aml_kg.match import FUZZ_MIN  # noqa: F401  cli가 fuzzy.FUZZ_MIN으로 읽는다
from aml_kg.match.prep import SEPARATORS, norm


def score(a: str, b: str) -> float:
    spaced = (SEPARATORS.sub(" ", a).upper(), SEPARATORS.sub(" ", b).upper())
    return max(fuzz.ratio(norm(a), norm(b)), fuzz.token_sort_ratio(*spaced))


class Index:
    """제재 이름 전부를 한 번 정규화해 두고 고객 이름 하나의 최고 점수를 C 속도로 찾는다."""

    def __init__(self, names: list[str]) -> None:
        self.names = names
        self.norm = [norm(n) for n in names]
        self.spaced = [SEPARATORS.sub(" ", n).upper() for n in names]

    def best(self, name: str) -> tuple[str, float]:
        """(가장 비슷한 제재 이름, 점수). 이름 목록이 비면 ("", 0)."""
        if not self.names:
            return "", 0.0
        a = process.extractOne(norm(name), self.norm, scorer=fuzz.ratio)
        b = process.extractOne(
            SEPARATORS.sub(" ", name).upper(), self.spaced, scorer=fuzz.token_sort_ratio
        )
        hit = a if a[1] >= b[1] else b
        return self.names[hit[2]], float(hit[1])
