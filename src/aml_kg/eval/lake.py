"""평가 코드가 창고에서 읽는 표 셋. pyiceberg 카탈로그는 labels.lake와 같은 설정을 쓴다."""

import pyarrow as pa

from aml_kg.labels.lake import catalog


def read(namespace: str, name: str, columns: tuple[str, ...] | None = None) -> pa.Table:
    table = catalog().load_table((namespace, name))
    return table.scan(selected_fields=columns or ("*",)).to_arrow()
