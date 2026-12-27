import duckdb
import pytest
from conftest import diabetes, hba1c, metformin, patient

from clinical_platform import privacy
from clinical_platform.drugs import generic_name
from clinical_platform.ingest import InputError
from clinical_platform.pipeline import run


def fetch(db, sql):
    with duckdb.connect(str(db), read_only=True) as con:
        return con.execute(sql).fetchall()


def reasons(db):
    return [r[0] for r in fetch(db, "SELECT reason FROM row_log ORDER BY source_row")]


# --- the research question ---------------------------------------------------------------

@pytest.mark.parametrize("why, person, drug, test, counted", [
    ("matches", {}, {}, {}, True),
    ("exactly 5.7 is not above 5.7", {}, {}, {"VALUE": "5.7"}, False),
    ("same day, later hour", {}, {}, {"DATE": "2010-06-15T23:00:00Z"}, False),
    ("the next day", {}, {}, {"DATE": "2010-06-16T00:00:01Z"}, True),
    ("18th birthday", {"BIRTHDATE": "1992-06-15"}, {}, {}, True),
    ("day before 18th birthday", {"BIRTHDATE": "1992-06-16"}, {}, {}, False),
])
def test_research_question_edges(hospital, why, person, drug, test, counted):
    summary, _ = hospital([patient(50, **person)], [diabetes(50)], [metformin(50, **drug)],
                          [hba1c(50, **test)])
    assert summary["answer"]["count"] == 12 + counted, why


def test_first_metformin_date_is_the_earliest(hospital):
    # Test falls after the first prescription but before the second one listed.
    summary, _ = hospital([patient(50)], [diabetes(50)],
                          [metformin(50, START="2015-01-01T00:00:00Z"), metformin(50)], [hba1c(50)])
    assert summary["answer"]["count"] == 13


def test_no_diabetes_or_no_metformin_is_not_counted(hospital):
    summary, _ = hospital([patient(50), patient(51)], [diabetes(51)], [metformin(50)],
                          [hba1c(50), hba1c(51)])
    assert summary["answer"]["count"] == 12


# --- ingestion and normalisation ---------------------------------------------------------

@pytest.mark.parametrize("change, reason", [
    ({"VALUE": "76"}, "impossible_value"),
    ({"VALUE": "nan"}, "value_not_a_number"),
    ({"VALUE": ""}, "blank_value"),
    ({"UNITS": "mg/dL"}, "unit_not_convertible"),
    ({"UNITS": ""}, "missing_unit"),
    ({"DATE": "2021-02-30T00:00:00Z"}, "missing_or_impossible_date"),
    ({"DATE": "01/02/2021"}, "missing_or_impossible_date"),
    ({"DATE": "2999-01-01"}, "date_in_future"),
    ({"DATE": "1900-01-01"}, "date_before_birth"),
    ({"PATIENT": "nobody"}, "unknown_patient"),
    ({"PATIENT": ""}, "missing_patient_id"),
    ({"CODE": ""}, "missing_code"),
])
def test_bad_rows_are_logged_with_their_line_number(hospital, change, reason):
    summary, db = hospital(observations=[hba1c(1, **change)])
    assert fetch(db, "SELECT * FROM row_log") == [("observations", 14, "rejected", reason)]
    assert summary["answer"]["count"] == 12


def test_a_broken_line_does_not_affect_its_neighbours(tmp_path, hospital):
    hospital()
    path = tmp_path / "data-out" / "observations.csv"
    good = b"2012-01-01,patient-001,,4548-4,A1c,8.8,%,numeric"
    path.write_bytes(path.read_bytes() + b"\n".join([
        b"too,few", good + b",extra", b'2012-01-01,"never closed,,,,,,', b"\xff\xfe,,,,,,,", b"", good]))
    summary = run(tmp_path / "data-out", tmp_path / "out2", tmp_path / "key")
    assert summary["rows"][-1] == {"file": "observations", "read": 17, "kept": 13,
                                   "rejected": 4, "removed": 0}


def test_repeats_are_removed_but_two_tests_in_one_day_are_kept(hospital):
    _, db = hospital(observations=[hba1c(1), hba1c(1, DATE="2011-01-01T16:00:00Z")])
    assert reasons(db) == ["repeated_row"]
    assert fetch(db, "SELECT count(*) FROM observations") == [(13,)]


def test_units_are_standardised(hospital):
    glob = {"CODE": "10834-0", "DESCRIPTION": "Globulin"}
    _, db = hospital(observations=[
        hba1c(1, VALUE="48", UNITS="mmol/mol", DATE="2012-01-01"),
        hba1c(2, VALUE="2.7", UNITS="g/L", **glob),  # wrong label: value is already g/dL
        hba1c(3, VALUE="27", UNITS="g/L", **glob),  # genuine g/L
    ])
    assert fetch(db, "SELECT value_num, unit FROM observations WHERE value_num = 6.54") == [(6.54, "%")]
    assert fetch(db, "SELECT DISTINCT value_num, unit FROM observations WHERE code = '10834-0'") == [(2.7, "g/dL")]


def test_two_tests_sharing_a_code_keep_their_names(hospital):
    urine = {"CODE": "5767-9", "TYPE": "text", "UNITS": "{nominal}"}
    _, db = hospital(observations=[hba1c(1, DESCRIPTION="Odor", VALUE="Fruity", **urine),
                                   hba1c(1, DESCRIPTION="Appearance", VALUE="Cloudy", **urine)])
    assert fetch(db, "SELECT count(DISTINCT name) FROM observations WHERE code = '5767-9'") == [(2,)]


@pytest.mark.parametrize("description, expected", [
    ("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet", "metformin"),
    ("Glucophage 500 MG Oral Tablet", "metformin"),
    ("sitagliptin 50 MG / metformin hydrochloride 500 MG Oral Tablet", "metformin / sitagliptin"),
    ("Acetaminophen/Hydrocodone", "acetaminophen / hydrocodone"),
    ("NDA020503 200 ACTUAT Albuterol 0.09 MG/ACTUAT Metered Dose Inhaler", "albuterol"),
    ("ferrous sulfate 325 MG Oral Tablet", "ferrous sulfate"),
    ("Sodium Chloride 9 MG/ML Injectable Solution", "sodium chloride"),
])
def test_generic_names(description, expected):
    assert generic_name(description) == expected


def test_missing_file_or_column_stops_the_run(tmp_path):
    with pytest.raises(InputError, match="Missing file"):
        run(tmp_path, tmp_path / "out", tmp_path / "key")
    (tmp_path / "patients.csv").write_text("Id,FIRST\n1,A\n")
    with pytest.raises(InputError, match="missing columns"):
        run(tmp_path, tmp_path / "out", tmp_path / "key")


# --- privacy -----------------------------------------------------------------------------

def test_personal_details_in_text_are_removed(hospital):
    text = {"CODE": "72166-2", "DESCRIPTION": "Smoking", "UNITS": "", "TYPE": "text"}
    _, db = hospital(observations=[hba1c(1, VALUE="Call Firstname1", **text),
                                   hba1c(2, VALUE="0.1 " * 50, **text),
                                   hba1c(3, VALUE="Never smoker", **text)])
    found = {r[0] for r in fetch(db, "SELECT value_text FROM observations WHERE code = '72166-2'")}
    assert found == {"[personal detail removed]", "[long text withheld]", "Never smoker"}


def test_a_leak_blocks_publishing(hospital, tmp_path):
    with pytest.raises(privacy.LeakError, match="conditions.name"):
        hospital(conditions=[diabetes(1, CODE="1", DESCRIPTION="Seen at 1 Invented Street")])
    assert not list((tmp_path / "out").glob("*.duckdb"))


def test_pseudonyms_are_stable_and_depend_on_the_key(hospital, tmp_path):
    ids = "SELECT patient_id, ssn_id FROM patients ORDER BY 1"
    first = fetch(hospital(out="a")[1], ids)
    assert first == fetch(hospital(out="b")[1], ids)
    (tmp_path / "key").write_text("f" * 64)
    assert first != fetch(hospital(out="c")[1], ids)


def test_dates_shift_by_one_amount_per_patient(hospital):
    _, db = hospital()
    gaps = fetch(db, """SELECT DISTINCT o.date - m.start_date, m.start_date - c.start_date
        FROM observations o JOIN medications m USING (patient_id) JOIN conditions c USING (patient_id)""")
    assert gaps == [(200, 1991)]  # the true gaps in days
    shifts = {r[0] for r in fetch(db, "SELECT DATE '2010-06-15' - start_date FROM medications")}
    assert len(shifts) > 1 and min(shifts) >= 1 and max(shifts) <= 730


def test_age_90_and_over_is_grouped(hospital):
    _, db = hospital([patient(50, BIRTHDATE="1910-01-01")], [diabetes(50)])
    assert fetch(db, "SELECT max(age) FROM conditions") == [(90,)]
