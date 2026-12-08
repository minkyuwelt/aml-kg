"""HI-Small_Patterns.txt 파서. BEGIN/END 블록 하나 = 세탁 사건 하나(docs/data 메모 2.3).

    BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Max 16-degree Fan-Out
    2022/09/01 00:06,021174,800737690,012,80011F990,2848.96,Euro,2848.96,Euro,ACH,1
    END LAUNDERING ATTEMPT - FAN-OUT

pattern_id는 파일에 나온 순서(1부터). 파일이 고정이라 번호도 매번 같다.
"""

import csv
from pathlib import Path

import pyarrow as pa

from aml_kg.labels.schema import KEY_COLUMNS

BEGIN = "BEGIN LAUNDERING ATTEMPT - "
END = "END LAUNDERING ATTEMPT"


def read_patterns(path: Path) -> pa.Table:
    """사건 거래 줄 하나가 한 행. 열: pattern_id, pattern_type, line_no(파일 줄 번호), 키 10열."""
    rows: list[list] = []
    pattern_id = 0
    pattern_type = None
    with path.open() as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            if line.startswith(BEGIN):
                pattern_id += 1
                pattern_type = line.removeprefix(BEGIN).split(":")[0].strip()
            elif line.startswith(END):
                pattern_type = None
            elif pattern_type is None:
                raise ValueError(f"{path}:{line_no} BEGIN 밖의 거래 줄")
            else:
                fields = next(csv.reader([line]))
                if len(fields) != len(KEY_COLUMNS) + 1:
                    raise ValueError(f"{path}:{line_no} 열이 11개가 아님: {len(fields)}")
                rows.append([pattern_id, pattern_type, line_no, *fields[:-1]])
    if pattern_type is not None:
        raise ValueError(f"{path} 마지막 사건에 END가 없음")
    columns = ["pattern_id", "pattern_type", "line_no", *KEY_COLUMNS]
    schema = pa.schema(
        [("pattern_id", pa.int32()), ("pattern_type", pa.string()), ("line_no", pa.int32())]
        + [(c, pa.string()) for c in KEY_COLUMNS]
    )
    return pa.table({c: [r[i] for r in rows] for i, c in enumerate(columns)}, schema=schema)
