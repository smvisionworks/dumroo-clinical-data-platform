"""Validate, standardise and de-duplicate. Every rejected or removed row is logged.

Each file goes through the same steps:
  1. staged_*  parsed values plus `issue`, the first reason to reject the row (or NULL)
  2. row_log   rejected rows, then repeats of rows that passed
  3. clean_*   what is left, still with original IDs (these tables never leave memory)
"""
from .drugs import generic_name
from .reference import CONVERSIONS, LAB_RULES, LABEL_FIXES, UNIT_ALIASES


def _date(column: str) -> str:
    """Calendar date as written. The time and its timezone are ignored on purpose."""
    return (f"CASE WHEN regexp_matches({column}, '^\\d{{4}}-\\d{{2}}-\\d{{2}}([T ].*)?$') "
            f"THEN try_cast(left({column}, 10) AS DATE) END")


# Shared checks. `d` is the event date, `p` the matching clean patient.
_EVENT_ISSUES = """
    WHEN r.PATIENT IS NULL THEN 'missing_patient_id'
    WHEN p.id IS NULL THEN 'unknown_patient'
    WHEN r.CODE IS NULL THEN 'missing_code'
    WHEN d IS NULL THEN 'missing_or_impossible_date'
    WHEN d > current_date THEN 'date_in_future'
    WHEN d < p.birth THEN 'date_before_birth'
"""


def normalize(con) -> None:
    con.execute("CREATE TABLE rule_counts(file TEXT, action TEXT, rule TEXT, n BIGINT)")
    _load_reference(con)
    _patients(con)
    _conditions(con)
    _medications(con)
    _observations(con)
    con.execute("INSERT INTO rule_counts SELECT file, action, reason, count(*) "
                "FROM row_log GROUP BY ALL")


def _count(con, file: str, action: str, rule: str, sql: str) -> None:
    con.execute(f"INSERT INTO rule_counts SELECT ?, ?, ?, n FROM ({sql}) t(n) WHERE n > 0",
                [file, action, rule])


def _load_reference(con) -> None:
    con.execute("CREATE TABLE unit_alias(raw TEXT, unit TEXT)")
    con.executemany("INSERT INTO unit_alias VALUES (?, ?)", list(UNIT_ALIASES.items()))
    con.execute("CREATE TABLE lab_rule(code TEXT, unit TEXT, lo DOUBLE, hi DOUBLE)")
    con.executemany("INSERT INTO lab_rule VALUES (?, ?, ?, ?)",
                    [(code, *rule) for code, rule in LAB_RULES.items()])
    con.execute("CREATE TABLE conversion(code TEXT, src TEXT, dst TEXT, mul DOUBLE, plus DOUBLE)")
    con.executemany("INSERT INTO conversion VALUES (?, ?, ?, ?, ?)", CONVERSIONS)
    con.execute("CREATE TABLE label_fix(code TEXT, src TEXT, dst TEXT, below DOUBLE)")
    con.executemany("INSERT INTO label_fix VALUES (?, ?, ?, ?)", LABEL_FIXES)


def _log_and_keep(con, name: str, identity: str) -> None:
    """Log rejects and repeats from staged_<name>; keep the rest in clean_<name>."""
    con.execute(f"INSERT INTO row_log SELECT '{name}', source_row, 'rejected', issue "
                f"FROM staged_{name} WHERE issue IS NOT NULL")
    con.execute(f"""CREATE TABLE ranked AS SELECT *, row_number() OVER (
        PARTITION BY {identity} ORDER BY source_row) AS copy
        FROM staged_{name} WHERE issue IS NULL""")
    con.execute(f"INSERT INTO row_log SELECT '{name}', source_row, 'removed', 'repeated_row' "
                "FROM ranked WHERE copy > 1")
    con.execute(f"CREATE TABLE clean_{name} AS SELECT * EXCLUDE (issue, copy) "
                "FROM ranked WHERE copy = 1")
    con.execute(f"DROP TABLE ranked; DROP TABLE staged_{name}")


def _patients(con) -> None:
    con.execute(f"""CREATE TABLE staged_patients AS
        WITH parsed AS (SELECT r.*, {_date('BIRTHDATE')} AS b, {_date('DEATHDATE')} AS x
                        FROM raw_patients r)
        SELECT * EXCLUDE (b, x), Id AS id_, CASE WHEN b <= current_date THEN b END AS birth,
               CASE WHEN x <= current_date AND (b IS NULL OR x >= b) THEN x END AS death,
               CASE WHEN Id IS NULL THEN 'missing_patient_id' END AS issue
        FROM parsed""")
    _count(con, "patients", "repaired", "unusable_birth_date_blanked",
           "SELECT count(*) FROM staged_patients WHERE birth IS NULL")
    _count(con, "patients", "repaired", "unusable_death_date_blanked",
           "SELECT count(*) FROM staged_patients WHERE DEATHDATE IS NOT NULL AND death IS NULL")
    _count(con, "patients", "flagged", "ssn_shared_by_different_patients",
           "SELECT coalesce(sum(n), 0) FROM (SELECT count(DISTINCT Id) n FROM raw_patients "
           "WHERE SSN IS NOT NULL GROUP BY SSN HAVING n > 1)")
    _log_and_keep(con, "patients", "Id")


def _with_stop(con, name: str, extra: str) -> None:
    """Stage a file with START and STOP. A bad STOP is blanked; the row is still useful."""
    con.execute(f"""CREATE TABLE staged_{name} AS
        WITH r AS (SELECT *, {_date('START')} AS d, {_date('STOP')} AS s FROM raw_{name})
        SELECT r.* EXCLUDE (s), p.birth, p.death, {extra}
               CASE WHEN s >= d AND s <= current_date THEN s END AS stop_date,
               CASE {_EVENT_ISSUES} END AS issue
        FROM r LEFT JOIN (SELECT Id AS id, birth, death FROM clean_patients) p
          ON p.id = r.PATIENT""")
    _count(con, name, "repaired", "stop_date_before_start_or_invalid_blanked",
           f"SELECT count(*) FROM staged_{name} "
           "WHERE issue IS NULL AND STOP IS NOT NULL AND stop_date IS NULL")
    _count(con, name, "flagged", "recorded_after_death",
           f"SELECT count(*) FROM staged_{name} WHERE issue IS NULL AND d > death")


def _one_name_per_code(con, name: str) -> None:
    """Use the commonest description for each code.

    Exception: if one patient has two descriptions of a code at the same moment, they are
    different tests sharing a code (urine odour and appearance do this), so both are kept.
    """
    moment = "DATE" if name == "observations" else "START"
    con.execute(f"""CREATE TABLE code_name AS
        WITH names AS (SELECT CODE, DESCRIPTION, count(*) n FROM clean_{name} GROUP BY ALL),
        several AS (SELECT CODE FROM names GROUP BY CODE HAVING count(*) > 1),
        different AS (SELECT DISTINCT CODE FROM (
            SELECT CODE FROM clean_{name} SEMI JOIN several USING (CODE)
            GROUP BY CODE, PATIENT, {moment} HAVING count(DISTINCT DESCRIPTION) > 1))
        SELECT CODE, arg_max(DESCRIPTION, (n, DESCRIPTION)) AS name
        FROM names ANTI JOIN different USING (CODE) GROUP BY CODE""")
    _count(con, name, "repaired", "description_standardised",
           f"SELECT count(*) FROM clean_{name} JOIN code_name USING (CODE) "
           "WHERE DESCRIPTION IS DISTINCT FROM name")
    con.execute(f"UPDATE clean_{name} SET DESCRIPTION = c.name FROM code_name c "
                f"WHERE c.CODE = clean_{name}.CODE AND DESCRIPTION IS DISTINCT FROM c.name")
    con.execute("DROP TABLE code_name")


def _conditions(con) -> None:
    _with_stop(con, "conditions", "")
    _log_and_keep(con, "conditions", "PATIENT, START, STOP, ENCOUNTER, CODE")
    _one_name_per_code(con, "conditions")


def _medications(con) -> None:
    names = [row[0] for row in con.execute(
        "SELECT DISTINCT DESCRIPTION FROM raw_medications WHERE DESCRIPTION IS NOT NULL").fetchall()]
    con.execute("CREATE TABLE drug(description TEXT, generic TEXT)")
    if names:
        con.executemany("INSERT INTO drug VALUES (?, ?)", [(n, generic_name(n)) for n in names])
    _with_stop(con, "medications",
               "(SELECT generic FROM drug WHERE description = r.DESCRIPTION) AS generic,")
    con.execute("UPDATE staged_medications SET issue = 'missing_drug_name' "
                "WHERE issue IS NULL AND generic IS NULL")
    # Billing columns are not part of the identity: the same prescription billed twice
    # is still one prescription.
    _log_and_keep(con, "medications", "PATIENT, START, STOP, ENCOUNTER, CODE, REASONCODE")
    _count(con, "medications", "repaired", "generic_drug_name_assigned",
           "SELECT count(*) FROM clean_medications")


def _observations(con) -> None:
    con.execute(f"""CREATE TABLE parsed_obs AS
        SELECT r.* EXCLUDE (UNITS), {_date('DATE')} AS d,
               coalesce(a.unit, nullif(r.UNITS, 'null')) AS unit, r.UNITS AS raw_unit,
               coalesce(lower(r.TYPE) = 'numeric', try_cast(r.VALUE AS DOUBLE) IS NOT NULL) AS is_num,
               try_cast(r.VALUE AS DOUBLE) AS num
        FROM raw_observations r LEFT JOIN unit_alias a ON a.raw = r.UNITS""")
    # Listed tests use the reference unit; the rest use their own most common unit.
    con.execute("""CREATE TABLE target AS
        SELECT o.CODE AS code, coalesce(any_value(l.unit), arg_max(o.unit, (n, o.unit))) AS unit,
               any_value(lo) AS lo, any_value(hi) AS hi
        FROM (SELECT CODE, unit, count(*) n FROM parsed_obs
              WHERE is_num AND unit IS NOT NULL AND CODE IS NOT NULL GROUP BY ALL) o
        LEFT JOIN lab_rule l ON l.code = o.CODE GROUP BY o.CODE""")
    con.execute(f"""CREATE TABLE staged_observations AS
        WITH r AS (
            SELECT o.*, t.unit AS std_unit, t.lo, t.hi, f.dst IS NOT NULL AS relabelled,
                   c.dst IS NOT NULL AND f.dst IS NULL AS converted,
                   CASE WHEN o.unit = t.unit OR f.dst IS NOT NULL OR t.unit IS NULL THEN num
                        ELSE round(num * c.mul + c.plus, 2) END AS std_num
            FROM parsed_obs o
            LEFT JOIN target t ON t.code = o.CODE AND o.is_num
            LEFT JOIN label_fix f ON f.code = o.CODE AND f.src = o.unit
                                 AND f.dst = t.unit AND o.num < f.below
            LEFT JOIN conversion c ON c.code = o.CODE AND c.src = o.unit AND c.dst = t.unit)
        SELECT r.*, p.birth, p.death, CASE {_EVENT_ISSUES}
               WHEN VALUE IS NULL THEN 'blank_value'
               WHEN is_num AND (num IS NULL OR NOT isfinite(num)) THEN 'value_not_a_number'
               WHEN is_num AND unit IS NULL AND std_unit IS NOT NULL THEN 'missing_unit'
               WHEN is_num AND std_num IS NULL THEN 'unit_not_convertible'
               WHEN is_num AND (std_num < lo OR std_num > hi) THEN 'impossible_value'
               END AS issue
        FROM r LEFT JOIN (SELECT Id AS id, birth, death FROM clean_patients) p
          ON p.id = r.PATIENT""")
    con.execute("DROP TABLE parsed_obs")
    # Full timestamp, so two genuine tests on one day are not merged.
    _log_and_keep(con, "observations",
                  "PATIENT, DATE, ENCOUNTER, CODE, DESCRIPTION, VALUE, unit, is_num")
    for action, rule, where in [
        ("repaired", "unit_converted", "converted"),
        ("repaired", "wrong_unit_label_corrected", "relabelled"),
        ("repaired", "unit_spelling_standardised",
         "raw_unit IS DISTINCT FROM unit AND raw_unit <> 'null'"),
        ("repaired", "text_null_unit_blanked", "raw_unit = 'null'"),
        ("flagged", "blank_encounter_kept", "ENCOUNTER IS NULL"),
        ("flagged", "blank_unit_on_text_result_kept", "NOT is_num AND raw_unit IS NULL"),
        ("flagged", "recorded_after_death", "d > death"),
        ("flagged", "hba1c_below_3_percent_kept", "CODE = '4548-4' AND std_num < 3"),
    ]:
        _count(con, "observations", action, rule,
               f"SELECT count(*) FROM clean_observations WHERE {where}")
    _count(con, "observations", "flagged", "different_values_at_same_moment_kept",
           "SELECT coalesce(sum(n), 0) FROM (SELECT count(*) n FROM clean_observations "
           "WHERE is_num GROUP BY PATIENT, DATE, CODE, DESCRIPTION "
           "HAVING count(DISTINCT std_num) > 1)")
    _one_name_per_code(con, "observations")
