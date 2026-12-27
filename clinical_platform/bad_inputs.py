"""Try to break the pipeline: add bad rows to a sample of the data and check each response.

The bad HbA1c rows go to a patient who should NOT be counted in the research question.
If the pipeline accepted any of them, the answer would change.
"""
import csv
import shutil
from pathlib import Path

import duckdb

from .ingest import COLUMNS, InputError
from .pipeline import run
from .query import CohortQuery, count_patients

WORK = Path("demo_output")

# One row per metformin patient with diabetes: first date, and whether a later HbA1c is high.
_COHORT = """
    WITH m AS (SELECT PATIENT, min(left(START, 10)) d FROM medications
               WHERE DESCRIPTION ILIKE '%metformin%' GROUP BY 1)
    SELECT m.PATIENT, coalesce(bool_or(CAST(o.VALUE AS DOUBLE) > 5.7), false) AS counted
    FROM m SEMI JOIN sample_ids s ON s.Id = m.PATIENT
    JOIN patients p ON p.Id = m.PATIENT
         AND date_sub('year', p.BIRTHDATE::DATE, m.d::DATE) >= 18
         AND (p.DEATHDATE IS NULL OR p.DEATHDATE > '2015-01-01')
    LEFT JOIN observations o ON o.PATIENT = m.PATIENT AND o.CODE = '4548-4'
         AND left(o.DATE, 10) > m.d
    GROUP BY 1 ORDER BY 1"""


def _write_sample(data: Path, folder: Path) -> tuple[str, str]:
    """Copy patients with type 2 diabetes, and return (counted, not counted) patient IDs."""
    folder.mkdir(parents=True)
    with duckdb.connect() as con:
        for name in COLUMNS:
            path = data / f"{name}.csv"
            if not path.is_file():
                raise InputError(f"Missing file: {path}")
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM "
                        f"read_csv('{str(path).replace(chr(39), chr(39) * 2)}', all_varchar=true, header=true)")
        con.execute("CREATE TABLE sample_ids AS SELECT DISTINCT PATIENT AS Id FROM conditions "
                    "WHERE CODE = '44054006'")
        for name in COLUMNS:
            key = "Id" if name == "patients" else "PATIENT"
            only = "WHERE CODE IN ('4548-4', '72166-2')" if name == "observations" else ""
            con.execute(f"COPY (SELECT t.* FROM {name} t SEMI JOIN sample_ids s ON s.Id = t.{key} "
                        f"{only}) TO '{(folder / f'{name}.csv').as_posix()}' (HEADER)")
        cohort = con.execute(_COHORT).fetchall()
    counted = next((p for p, yes in cohort if yes), None)
    not_counted = next((p for p, yes in cohort if not yes), None)
    if not counted or not not_counted:
        raise InputError("This data has no suitable patients for the bad input demo")
    return counted, not_counted


def _bad_rows(folder: Path, counted: str, victim: str) -> list[tuple[str, dict, str]]:
    """(description, observation row, expected reason) for each bad input."""
    with open(folder / "patients.csv", encoding="utf-8", newline="") as handle:
        person = next(r for r in csv.DictReader(handle) if r["Id"] == victim)
    with open(folder / "observations.csv", encoding="utf-8", newline="") as handle:
        existing = next(r for r in csv.DictReader(handle) if r["PATIENT"] == counted)

    def lab(**changes) -> dict:
        row = {"DATE": "2021-06-01T09:00:00Z", "PATIENT": victim, "ENCOUNTER": "", "CODE": "4548-4",
               "DESCRIPTION": "Hemoglobin A1c/Hemoglobin.total in Blood", "VALUE": "9.1",
               "UNITS": "%", "TYPE": "numeric"}
        return row | changes

    note = f"Spoke to {person['FIRST']} {person['LAST']}, SSN {person['SSN']}"
    return [
        ("HbA1c of 76 labelled % (really mmol/mol)", lab(VALUE="76"), "impossible_value"),
        ("HbA1c in a unit that cannot be converted", lab(UNITS="mg/dL"), "unit_not_convertible"),
        ("HbA1c with no unit", lab(UNITS=""), "missing_unit"),
        ("Impossible date, 30 February", lab(DATE="2021-02-30T09:00:00Z"), "missing_or_impossible_date"),
        ("Date in the year 2999", lab(DATE="2999-01-01T09:00:00Z"), "date_in_future"),
        ("Test dated before the patient was born", lab(DATE="1850-01-01T09:00:00Z"), "date_before_birth"),
        ("Record for an unknown patient", lab(PATIENT="not-a-real-patient"), "unknown_patient"),
        ("Words where a number should be", lab(VALUE="very high"), "value_not_a_number"),
        ("Blank result", lab(VALUE=""), "blank_value"),
        ("Exact copy of an existing row", existing, "repeated_row"),
        ("HbA1c of 48 in mmol/mol (valid, needs converting)",
         lab(PATIENT=counted, VALUE="48", UNITS="mmol/mol"), "converted to 6.54 %"),
        ("Name and SSN typed into a text result",
         lab(CODE="72166-2", DESCRIPTION="Tobacco smoking status NHIS", VALUE=note, UNITS="",
             TYPE="text"), "personal detail removed"),
    ]


def _response(con, source_row: int, expected: str) -> str:
    logged = con.execute("SELECT reason FROM row_log WHERE file = 'observations' "
                         "AND source_row = ?", [source_row]).fetchone()
    if logged:
        return logged[0]
    if expected.startswith("converted"):
        hit = con.execute("SELECT count(*) FROM observations WHERE code = '4548-4' "
                          "AND value_num = 6.54 AND unit = '%'").fetchone()[0]
    elif expected == "malformed_csv_line":
        hit = False
    else:
        hit = con.execute("SELECT count(*) FROM observations "
                          "WHERE value_text = '[personal detail removed]'").fetchone()[0]
    return expected if hit else "ACCEPTED UNCHANGED"


def demo(data: Path) -> int:
    shutil.rmtree(WORK, ignore_errors=True)
    good, bad = WORK / "sample", WORK / "sample_with_bad_rows"
    counted, victim = _write_sample(data, good)
    shutil.copytree(good, bad)
    cases = _bad_rows(good, counted, victim)
    with open(bad / "observations.csv", "a", encoding="utf-8", newline="") as handle:
        csv.DictWriter(handle, COLUMNS["observations"]).writerows(row for _, row, _ in cases)
        handle.write("this,line,has,far,too,many,columns,to,be,a,real,row\n")
        handle.write('2021-06-01,"a quote that never closes,,,,,,\n')

    key = WORK / "demo.key"
    before = run(good, WORK / "clean_run", key)
    after = run(bad, WORK / "bad_run", key)
    first_bad = before["rows"][-1]["read"] + 2  # line number: the header is line 1

    results = []
    with duckdb.connect(str(WORK / "bad_run" / "clinical.duckdb"), read_only=True) as con:
        for offset, (what, _, expected) in enumerate(cases):
            results.append((what, _response(con, first_bad + offset, expected), expected))
        for offset, what in enumerate(["Line with too many columns", "Line with an unclosed quote"]):
            got = _response(con, first_bad + len(cases) + offset, "malformed_csv_line")
            results.append((what, got, "malformed_csv_line"))
        for what, query in [
            ("Query singling out one patient", _singling_out_query(con)),
            ("SQL injection in a query", CohortQuery(diagnosis="x' OR '1'='1")),
        ]:
            results.append((what, count_patients(con, query)["status"], "refused"))

    passed = all(got == expected for _, got, expected in results)
    print(f"{'Bad input':<52}{'What the pipeline did':<30}Result")
    for what, got, expected in results:
        print(f"{what:<52}{got.replace('_', ' '):<30}{'as expected' if got == expected else 'FAILED'}")
    same = before["answer"] == after["answer"]
    print(f"\nAnswer without bad rows: {_show(before)}. With bad rows: {_show(after)}. "
          f"{'Unchanged.' if same else 'CHANGED!'}")
    return 0 if passed and same else 1


def _show(summary: dict) -> str:
    answer = summary["answer"]
    return str(answer["count"]) if answer["status"] == "ok" else "refused (under 10)"


def _singling_out_query(con) -> CohortQuery:
    """The rarest diagnosis in the data: the easiest way to point at one person."""
    code = con.execute("SELECT code FROM conditions GROUP BY code "
                       "ORDER BY count(DISTINCT patient_id), code LIMIT 1").fetchone()[0]
    return CohortQuery(diagnosis=code)
