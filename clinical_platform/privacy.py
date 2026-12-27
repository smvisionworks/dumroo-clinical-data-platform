"""Pseudonyms, date shifting, publishing, and the leak audit."""
import os
import secrets
from pathlib import Path

KEY_ENV = "CLINICAL_PLATFORM_KEY"
MAX_SHIFT_DAYS = 730
MAX_TEXT = 100


class LeakError(Exception):
    """An original identifier was found in the output. Nothing is published."""


def load_key(path: Path) -> str:
    """Use the environment variable, else a local key file (created on first run).

    The same key gives the same pseudonyms on every run. Losing it makes them unlinkable.
    """
    if key := os.environ.get(KEY_ENV):
        if len(key) < 32:
            raise ValueError(f"{KEY_ENV} must be at least 32 characters")
        return key
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="ascii")
    return path.read_text(encoding="ascii").strip()


def _create_functions(con, key: str) -> None:
    # Keyed, nested SHA-256. A plain hash could be reversed by hashing every possible SSN.
    con.execute("CREATE TEMP TABLE secret AS SELECT ? AS k", [key])
    con.execute("""CREATE TEMP MACRO keyed(kind, v) AS
        sha256((SELECT k FROM secret) || sha256((SELECT k FROM secret) || kind || ':' || v))""")
    con.execute("CREATE TEMP MACRO pseudo(kind, prefix, v) AS "
                "CASE WHEN v IS NOT NULL THEN prefix || left(keyed(kind, v), 16) END")


def publish(con, key: str) -> None:
    """Write private versions of the clean tables into the attached database `pub`."""
    _create_functions(con, key)
    con.execute(f"""CREATE TABLE person AS SELECT Id, birth, pseudo('patient', 'P-', Id) AS pid,
        1 + CAST('0x' || left(keyed('shift', Id), 8) AS BIGINT) % {MAX_SHIFT_DAYS} AS shift
        FROM clean_patients""")
    # Birth date is not published. Ages are worked out from the true dates first, so the
    # 18+ check stays exact. Ages of 90 and over are grouped as 90 (HIPAA Safe Harbor).
    age = "least(date_sub('year', per.birth, c.d), 90)::INTEGER"
    enc = "pseudo('encounter', 'E-', c.ENCOUNTER) AS encounter_id"

    con.execute("""CREATE TABLE pub.patients AS SELECT per.pid AS patient_id,
        pseudo('name', 'N-', concat_ws('|', FIRST, LAST, MAIDEN)) AS name_id,
        pseudo('address', 'A-', concat_ws('|', ADDRESS, CITY, ZIP)) AS address_id,
        pseudo('ssn', 'S-', SSN) AS ssn_id, pseudo('drivers', 'D-', DRIVERS) AS drivers_id,
        pseudo('passport', 'X-', PASSPORT) AS passport_id,
        GENDER AS sex, RACE AS race, ETHNICITY AS ethnicity, MARITAL AS marital_status,
        STATE AS state, c.death - per.shift::INTEGER AS death_date
        FROM clean_patients c JOIN person per USING (Id) ORDER BY 1""")
    con.execute(f"""CREATE TABLE pub.conditions AS SELECT per.pid AS patient_id, {enc},
        CODE AS code, DESCRIPTION AS name, c.d - per.shift::INTEGER AS start_date,
        c.stop_date - per.shift::INTEGER AS stop_date, {age} AS age
        FROM clean_conditions c JOIN person per ON per.Id = c.PATIENT ORDER BY 1, start_date, code""")
    con.execute(f"""CREATE TABLE pub.medications AS SELECT per.pid AS patient_id, {enc},
        pseudo('payer', 'Y-', PAYER) AS payer_id, CODE AS code, generic AS name,
        c.d - per.shift::INTEGER AS start_date, c.stop_date - per.shift::INTEGER AS stop_date,
        {age} AS age, REASONCODE AS reason_code
        FROM clean_medications c JOIN person per ON per.Id = c.PATIENT ORDER BY 1, start_date, code""")

    _redact_text(con)
    con.execute(f"""CREATE TABLE pub.observations AS SELECT per.pid AS patient_id, {enc},
        CODE AS code, DESCRIPTION AS name, std_num AS value_num, safe_text AS value_text,
        std_unit AS unit, c.d - per.shift::INTEGER AS date, {age} AS age
        FROM (SELECT o.* EXCLUDE (std_num, std_unit), t.safe_text,
                     CASE WHEN is_num THEN std_num END AS std_num,
                     CASE WHEN is_num THEN std_unit ELSE unit END AS std_unit
              FROM clean_observations o LEFT JOIN safe_value t USING (source_row)) c
        JOIN person per ON per.Id = c.PATIENT ORDER BY 1, date, code""")


def _redact_text(con) -> None:
    """Hide long text (ECG waveforms are as unique as a fingerprint) and personal details."""
    own = " OR ".join(
        f"(length(p.{c}) > 2 AND contains(lower(o.VALUE), lower(p.{c})))"
        for c in ("Id", "FIRST", "LAST", "MAIDEN", "SSN", "DRIVERS", "PASSPORT", "ADDRESS"))
    con.execute(f"""CREATE TABLE safe_value AS SELECT o.source_row,
        CASE WHEN length(o.VALUE) > {MAX_TEXT} THEN '[long text withheld]'
             WHEN coalesce({own}, false)
               OR regexp_matches(o.VALUE, '\\d{{3}}-\\d{{2}}-\\d{{4}}|\\S+@\\S+\\.\\S+')
             THEN '[personal detail removed]' ELSE o.VALUE END AS safe_text
        FROM clean_observations o JOIN clean_patients p ON p.Id = o.PATIENT WHERE NOT is_num""")
    for rule, text in [("long_text_withheld", "[long text withheld]"),
                       ("personal_detail_removed", "[personal detail removed]")]:
        con.execute("INSERT INTO rule_counts SELECT 'observations', 'repaired', ?, n FROM "
                    "(SELECT count(*) n FROM safe_value WHERE safe_text = ?) WHERE n > 0",
                    [rule, text])


def audit(con) -> dict:
    """Search every published text column for every original identifier.

    Raw files are used, not clean tables, so details from rejected rows are covered too.
    """
    con.execute("""CREATE TABLE identifier AS SELECT DISTINCT v FROM (
        SELECT unnest([Id, SSN, DRIVERS, PASSPORT, ADDRESS, LAT, LON,
                       FIRST || ' ' || LAST, LAST || ' ' || FIRST]) v FROM raw_patients)
        WHERE length(v) > 4""")
    con.execute("""CREATE TABLE exact_id AS SELECT v FROM identifier
        UNION SELECT PATIENT FROM raw_conditions UNION SELECT PATIENT FROM raw_medications
        UNION SELECT PATIENT FROM raw_observations UNION SELECT ENCOUNTER FROM raw_conditions
        UNION SELECT ENCOUNTER FROM raw_medications UNION SELECT ENCOUNTER FROM raw_observations
        UNION SELECT PAYER FROM raw_medications""")
    columns = con.execute("""SELECT table_name, column_name FROM information_schema.columns
        WHERE table_catalog = 'pub' AND data_type = 'VARCHAR' ORDER BY ALL""").fetchall()
    leaks = []
    for table, column in columns:
        values = f'(SELECT DISTINCT "{column}" AS v FROM pub.{table} WHERE "{column}" IS NOT NULL)'
        found = con.execute(f"SELECT count(*) FROM {values} SEMI JOIN exact_id USING (v)").fetchone()[0]
        if not column.endswith("_id"):  # readable text: also look inside longer strings
            found += con.execute(f"SELECT count(*) FROM {values} t JOIN identifier i "
                                 "ON contains(lower(t.v), lower(i.v))").fetchone()[0]
        if found:
            leaks.append(f"{table}.{column}")
    if leaks:
        raise LeakError("Original identifiers found in: " + ", ".join(leaks))
    checked = con.execute("SELECT count(*) FROM exact_id WHERE v IS NOT NULL").fetchone()[0]
    return {"identifiers_searched": checked, "columns_searched": len(columns), "leaks": 0}
