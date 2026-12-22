"""pyiceberg로 창고(Lakekeeper 카탈로그)를 읽고 쓴다. architecture 7절의 lake/.

주소는 settings.lakekeeper_uri. S3 자격증명은 Lakekeeper가 단기 발급(STS)하므로 여기엔 키가 없다.
Lakekeeper가 내려주는 S3 주소가 `seaweedfs:8333`이라 맥에서는 /etc/hosts에 그 이름이 필요하다
(infra/README.md 알아둘 것). 테이블은 없으면 만들고 내용은 매번 덮어쓴다.
"""

import pyarrow as pa
from pyiceberg.catalog import Catalog, load_catalog
from pyiceberg.expressions import AlwaysTrue
from requests.exceptions import ConnectionError

from aml_kg.settings import settings


def catalog() -> Catalog:
    """Lakekeeper 카탈로그. 안 떠 있으면 traceback 대신 한 줄(stream 프로필)."""
    try:
        return load_catalog("lakekeeper", uri=settings.lakekeeper_uri, warehouse=settings.warehouse)
    except ConnectionError:
        raise SystemExit(
            f"창고 접속 실패({settings.lakekeeper_uri}). `make up P=stream` 뒤 다시 실행"
        ) from None


def overwrite(cat: Catalog, namespace: str, name: str, data: pa.Table, where: str = "") -> str:
    """<namespace>.<name>을 data로 덮어쓰고 메타데이터 위치를 돌려준다.

    where(예: "stage = 'entities'")를 주면 그 조건에 맞는 기존 행만 지우고 data를 더한다.
    """
    cat.create_namespace_if_not_exists(namespace)
    table = cat.create_table_if_not_exists((namespace, name), schema=data.schema)
    table.overwrite(data, overwrite_filter=where or AlwaysTrue())
    return table.metadata_location


def read(
    namespace: str, name: str, columns: tuple[str, ...] | None = None, where: str = ""
) -> pa.Table:
    """where는 pyiceberg 필터 문자열(예: "account = '1:A' AND day = '2022-09-10'"). 비면 전체."""
    table = catalog().load_table((namespace, name))
    scan = table.scan(row_filter=where or AlwaysTrue(), selected_fields=columns or ("*",))
    return scan.to_arrow()
