"""Read the four CSV files into memory exactly as written, as text."""
import csv
from pathlib import Path

import duckdb

BOM = b"\xef\xbb\xbf"
BATCH = 50_000
ROW_END, FIELD_END = "\x1e", "\x1f"  # control characters that never occur in valid data

COLUMNS = {
    "patients": "Id BIRTHDATE DEATHDATE SSN DRIVERS PASSPORT FIRST LAST MAIDEN MARITAL "
                "RACE ETHNICITY GENDER ADDRESS CITY STATE ZIP LAT LON",
    "conditions": "START STOP PATIENT ENCOUNTER CODE DESCRIPTION",
    "medications": "START STOP PATIENT PAYER ENCOUNTER CODE DESCRIPTION REASONCODE",
    "observations": "DATE PATIENT ENCOUNTER CODE DESCRIPTION VALUE UNITS TYPE",
}
COLUMNS = {name: cols.split() for name, cols in COLUMNS.items()}


csv.field_size_limit(10_000_000)


class InputError(Exception):
    """The folder does not have the expected layout."""


def load(con: duckdb.DuckDBPyConnection, folder: Path) -> None:
    con.execute("CREATE TABLE row_log(file TEXT, source_row BIGINT, action TEXT, reason TEXT)")
    con.execute("CREATE TABLE input_rows(file TEXT, n BIGINT)")
    for name, wanted in COLUMNS.items():
        path = folder / f"{name}.csv"
        if not path.is_file():
            raise InputError(f"Missing file: {path}")
        _load_file(con, name, path, wanted)


def _load_file(con, name: str, path: Path, wanted: list[str]) -> None:
    """Load one file line by line, so one broken line cannot affect its neighbours.

    `source_row` is the line number in the file (the header is line 1).
    """
    with open(path, "rb") as handle:
        header = _parse(handle.readline().removeprefix(BOM)) or []
        missing = set(wanted) - set(header)
        if missing:
            raise InputError(f"{path.name} is missing columns: {', '.join(sorted(missing))}")
        positions = [header.index(column) for column in wanted]

        columns = ", ".join(f'"{c}" TEXT' for c in wanted)
        con.execute(f"CREATE TABLE raw_{name}(source_row BIGINT, {columns})")
        good, bad, read = [], [], 0
        for number, line in enumerate(handle, start=2):
            if not line.strip():
                continue  # an empty line is not a record
            read += 1
            fields = _parse(line)
            if fields is None or len(fields) != len(header):
                bad.append((name, number, "rejected", "malformed_csv_line"))
                continue
            good.append(FIELD_END.join([str(number), *(fields[i] for i in positions)]))
            if len(good) == BATCH:
                _insert(con, name, good)
                good = []
    if good:
        _insert(con, name, good)
    if bad:
        con.executemany("INSERT INTO row_log VALUES (?, ?, ?, ?)", bad)
    con.execute("INSERT INTO input_rows VALUES (?, ?)", [name, read])


def _parse(line: bytes) -> list[str] | None:
    """Split one CSV line, or return None if it is not valid."""
    try:
        text = line.decode("utf-8").rstrip("\r\n")
        if ROW_END in text or FIELD_END in text:
            return None
        if '"' not in text:  # nearly every line, and much faster
            return text.split(",")
        return next(csv.reader([text], strict=True))
    except (UnicodeDecodeError, csv.Error):
        return None


def _insert(con, name: str, rows: list[str]) -> None:
    """Send a whole batch as one string. Passing each value separately is far slower."""
    width = len(COLUMNS[name])
    values = ", ".join(f"nullif(trim(f[{i}]), '')" for i in range(2, width + 2))
    con.execute(
        f"INSERT INTO raw_{name} SELECT f[1]::BIGINT, {values} FROM "
        "(SELECT string_split(unnest(string_split(?, chr(30))), chr(31)) AS f)",
        [ROW_END.join(rows)])
