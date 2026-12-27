# Mini Clinical Data Platform

Turns four raw patient CSV files into one clean, private dataset, then answers research questions with
counts only. Built for the Dumroo Hackathon 2026, Problem 3.

> **How many patients aged 18 or over when they started metformin, with type 2 diabetes, had at least one
> HbA1c above 5.7% after their first metformin date?** The answer is **66**.

**[Watch the 3-minute demo](https://smvisionworks.github.io/dumroo-clinical-data-platform/)** or read the
[one-page proposal](docs/proposal.pdf).

## Setup

You need Python 3.11 or later. Download and unzip the hackathon data anywhere on your computer.

```
python -m venv .venv
.venv\Scripts\activate          (Windows)
source .venv/bin/activate       (Mac or Linux)
pip install -r requirements.txt
```

## Run

```
python -m clinical_platform run --data path/to/coherent-clinical-data-csv
```

This takes about 30 seconds and writes to `output/`:

| File | What it holds |
|---|---|
| `clinical.duckdb` | The private dataset |
| `report.html` | The answer, row totals, and what every rule did |
| `rejected_rows.csv` | Each rejected or removed row: file, line number, reason |
| `summary.json` | The same totals for other programs |

Other commands:

```
python -m clinical_platform demo-bad-inputs --data path/to/data    16 attempts to break it
python scripts/verify_answer.py path/to/data                       independent check of the answer
python -m clinical_platform query "{\"drug\": \"metformin\", \"min_age\": 18}"
python -m clinical_platform serve                                  API, then open http://127.0.0.1:8000/docs
python -m pytest                                                   48 tests
```

## How it works

| Step | File | What it does |
|---|---|---|
| Ingest | `ingest.py` | Reads each line separately, so one broken line cannot affect the others |
| Normalise | `normalize.py`, `drugs.py` | Checks, standardises and removes repeats |
| Protect | `privacy.py` | Swaps IDs, shifts dates, then searches the output for leaks |
| Query | `query.py`, `api.py` | Returns counts of 10 or more, never records |

`reference.py` holds the unit and drug rules. The database is only published if rows in equals rows kept
plus rows logged, and the leak search finds nothing.

## Data rules, and what they did to the hackathon data

| Case | Decision | Rows |
|---|---|---|
| Dates and timestamps | Keep the calendar date as written, with no timezone change | all |
| Repeated observations | Remove. The full timestamp is compared, so two tests in one day both stay | 1,249 |
| Prescriptions differing only in billing | Remove. It is one prescription | 66 |
| Globulin labelled g/L, eGFR labelled mL/min | Correct the label and keep the number | 27,413 |
| Same unit spelled differently (`[iU]/L`, `K/uL`) | Use one spelling | 59 |
| Stop date before start date | Blank the stop date and keep the row | 70 |
| Blank encounter or blank unit on a text result | Keep. The result is still usable | 69,531 and 51,831 |
| Recorded after death | Keep and flag. Most are death certificates | 2,222 |
| Different values at the same moment | Keep all. The data does not say which is right | 1,676 |
| HbA1c below 3% | Keep and flag. Very unlikely in life, but it cannot affect an "above 5.7" question | 4,547 |
| Unknown patient, impossible date, wrong unit, blank value | Reject and log | 0 |

**Globulin:** 12,773 results are labelled g/L with values near 2.7. Normal globulin is about 2 to 3.5 g/dL,
which is 20 to 35 g/L. The numbers are already g/dL, so dividing by 10 would have damaged them.

**Shared code:** LOINC 5767-9 is used for both urine odour and urine appearance. Descriptions are merged
under one name only if the same patient never has both at the same moment.

## Privacy

- Names, addresses and all ID numbers become keyed pseudonyms. The same key always gives the same IDs.
  The key is created in `.pseudonym_key`, or read from `CLINICAL_PLATFORM_KEY`. Never share it.
- Each patient's dates move back by one secret amount, from 1 to 730 days. Order and gaps do not change.
- Birth dates are not published. Age at each event is calculated from the true dates first, so the 18+ check
  stays exact. Ages of 90 and over are grouped.
- ECG waveforms are withheld because they can identify a person.
- City, county, postcode, coordinates and birthplace are left out.
- Counts under 10 are refused. Small, zero and unknown all give the same reply.

### Several queries that together reveal one person

Someone could ask for "diabetes" (40) and "diabetes, not on drug X" (39) and learn about one person. This is not
coded. For real use I would add, in this order:

1. Named accounts and a log of every query.
2. A check of each new query against that user's earlier ones, refusing it if the two groups differ by fewer
   than 10 patients.
3. A limit on the number of queries per project.
4. Small random noise on counts (differential privacy) for wider access, because checks between queries can
   still miss long chains and people working together.

## Limits

- A field containing a line break is rejected and logged, not joined back together.
- Only the listed unit conversions are supported. Other units are rejected, never guessed.
- A test not listed in `reference.py` uses its most common unit in the data as the standard.
- Shifted dates cannot answer questions about calendar years or seasons.
- Brand names not listed in `reference.py` stay as brand names.

Data: Coherent Data Set, MITRE, CC BY 4.0. All patients are synthetic. No data is included in this repository.
