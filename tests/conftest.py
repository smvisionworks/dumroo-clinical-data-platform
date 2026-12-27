"""A tiny invented hospital, small enough to work out every answer by hand."""
import csv

import pytest

HEADERS = {
    "patients": "Id,BIRTHDATE,DEATHDATE,SSN,DRIVERS,PASSPORT,PREFIX,FIRST,LAST,SUFFIX,MAIDEN,MARITAL,RACE,"
                "ETHNICITY,GENDER,BIRTHPLACE,ADDRESS,CITY,STATE,COUNTY,ZIP,LAT,LON,HEALTHCARE_EXPENSES,"
                "HEALTHCARE_COVERAGE",
    "conditions": "START,STOP,PATIENT,ENCOUNTER,CODE,DESCRIPTION",
    "medications": "START,STOP,PATIENT,PAYER,ENCOUNTER,CODE,DESCRIPTION,BASE_COST,PAYER_COVERAGE,DISPENSES,"
                   "TOTALCOST,REASONCODE,REASONDESCRIPTION",
    "observations": "DATE,PATIENT,ENCOUNTER,CODE,DESCRIPTION,VALUE,UNITS,TYPE",
}


def patient(i, **changes):
    return {"Id": f"patient-{i:03}", "BIRTHDATE": "1980-01-01", "SSN": f"999-10-{i:04}",
            "DRIVERS": f"S999{i:05}", "PASSPORT": f"X{i:08}X", "FIRST": f"Firstname{i}",
            "LAST": f"Lastname{i}", "GENDER": "F", "STATE": "Massachusetts",
            "ADDRESS": f"{i} Invented Street", "CITY": "Boston"} | changes


def diabetes(i, **changes):
    return {"START": "2005-01-01", "PATIENT": f"patient-{i:03}", "ENCOUNTER": f"enc-c-{i}",
            "CODE": "44054006", "DESCRIPTION": "Diabetes"} | changes


def metformin(i, **changes):
    return {"START": "2010-06-15T10:00:00Z", "PATIENT": f"patient-{i:03}", "PAYER": "payer-one",
            "ENCOUNTER": f"enc-m-{i}", "CODE": "860975",
            "DESCRIPTION": "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"} | changes


def hba1c(i, **changes):
    return {"DATE": "2011-01-01T10:00:00Z", "PATIENT": f"patient-{i:03}", "ENCOUNTER": f"enc-o-{i}",
            "CODE": "4548-4", "DESCRIPTION": "Hemoglobin A1c", "VALUE": "7.0", "UNITS": "%",
            "TYPE": "numeric"} | changes


@pytest.fixture
def hospital(tmp_path):
    """Write CSVs for 12 matching patients plus any extra rows, and run the pipeline."""
    from clinical_platform.pipeline import run

    def build(patients=(), conditions=(), medications=(), observations=(), out="out"):
        base = range(1, 13)
        content = {
            "patients": [patient(i) for i in base] + list(patients),
            "conditions": [diabetes(i) for i in base] + list(conditions),
            "medications": [metformin(i) for i in base] + list(medications),
            "observations": [hba1c(i) for i in base] + list(observations),
        }
        data = tmp_path / f"data-{out}"
        data.mkdir()
        for name, rows in content.items():
            with open(data / f"{name}.csv", "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, HEADERS[name].split(","))
                writer.writeheader()
                writer.writerows(rows)
        return run(data, tmp_path / out, tmp_path / "key"), tmp_path / out / "clinical.duckdb"

    return build
