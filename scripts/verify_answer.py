"""Second opinion on the research answer: standard library only, straight from the raw CSVs.

It shares no code with the pipeline, so a matching number is real evidence.
Usage: python scripts/verify_answer.py <data folder>
"""
import csv
import sys
from pathlib import Path

folder = Path(sys.argv[1])


def rows(name):
    with open(folder / f"{name}.csv", encoding="utf-8", newline="") as handle:
        yield from csv.DictReader(handle)


csv.field_size_limit(10**8)
birth = {r["Id"]: r["BIRTHDATE"] for r in rows("patients")}
diabetic = {r["PATIENT"] for r in rows("conditions") if r["CODE"] == "44054006"}
first = {}
for r in rows("medications"):
    if "metformin" in r["DESCRIPTION"].lower():
        day = r["START"][:10]
        first[r["PATIENT"]] = min(day, first.get(r["PATIENT"], day))


def adult(patient):
    b, d = birth[patient], first[patient]
    return int(d[:4]) - int(b[:4]) - (d[5:] < b[5:]) >= 18


cohort = {p for p in first if p in diabetic and adult(p)}
high = {r["PATIENT"] for r in rows("observations")
        if r["CODE"] == "4548-4" and r["PATIENT"] in cohort
        and r["DATE"][:10] > first[r["PATIENT"]] and float(r["VALUE"]) > 5.7}
print(f"Started metformin: {len(first)}. Adults with type 2 diabetes: {len(cohort)}. Answer: {len(high)}")
