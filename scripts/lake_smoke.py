"""창고 점검: Lakekeeper에 테이블을 만들고, 메타데이터 파일이 SeaweedFS에 실제로 생겼는지 본다.

맥에서: make lake-smoke  (stream 프로필이 떠 있어야 한다)
표준 라이브러리만 쓴다. 테이블 이름은 고정(smoke.ping)이라 여러 번 돌려도 쌓이지 않는다.
"""

import json
import subprocess
import sys
import urllib.error
import urllib.request

LAKEKEEPER = "http://localhost:8181"
WAREHOUSE = "warehouse"
NAMESPACE = "smoke"
TABLE = "ping"
SCHEMA = {
    "type": "struct",
    "schema-id": 0,
    "fields": [{"id": 1, "name": "id", "required": True, "type": "int"}],
}


def call(method: str, path: str, body: dict | None = None, ok: tuple = (200,)) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        LAKEKEEPER + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code in ok:
            return {}
        raise SystemExit(f"FAIL {method} {path} → {e.code} {e.read().decode()[:300]}") from e


def file_exists_in_seaweedfs(s3_url: str) -> bool:
    # s3://warehouse/iceberg/... → filer 경로 /buckets/warehouse/iceberg/...
    key = s3_url.removeprefix("s3://")
    cmd = [
        "docker",
        "exec",
        "aml-seaweedfs",
        "curl",
        "-s",
        "-o",
        "/dev/null",
        "-w",
        "%{http_code}",
        f"http://localhost:8888/buckets/{key}",
    ]
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout == "200"


def main() -> int:
    prefix = call("GET", f"/catalog/v1/config?warehouse={WAREHOUSE}")["defaults"]["prefix"]
    print(f"warehouse  {WAREHOUSE} → prefix {prefix}")

    base = f"/catalog/v1/{prefix}/namespaces"
    call("POST", base, {"namespace": [NAMESPACE]}, ok=(200, 409))
    call("POST", f"{base}/{NAMESPACE}/tables", {"name": TABLE, "schema": SCHEMA}, ok=(200, 409))
    table = call("GET", f"{base}/{NAMESPACE}/tables/{TABLE}")
    location = table["metadata-location"]
    print(f"table      {NAMESPACE}.{TABLE}")
    print(f"metadata   {location}")

    if not file_exists_in_seaweedfs(location):
        print("FAIL: Lakekeeper는 테이블을 알지만 SeaweedFS에 메타데이터 파일이 없음")
        return 1
    print("seaweedfs  metadata file exists")
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
