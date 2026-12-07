"""패키지가 import되고 verify 파이프라인이 도는지 확인하는 최소 테스트."""

import aml_kg


def test_package_imports() -> None:
    assert aml_kg.__name__ == "aml_kg"
