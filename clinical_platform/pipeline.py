"""Run every stage in order and publish only if all the checks pass."""
import json
import time
from pathlib import Path

import duckdb

from . import ingest, normalize, privacy, report
from .query import RESEARCH_QUESTION, count_patients

FILES = list(ingest.COLUMNS)


class ReconciliationError(Exception):
    """Rows went missing without being logged."""


def run(data: Path, out: Path, key_file: Path) -> dict:
    started = time.perf_counter()
    out.mkdir(parents=True, exist_ok=True)
    final, draft = out / "clinical.duckdb", out / "clinical.draft.duckdb"
    draft.unlink(missing_ok=True)

    con = duckdb.connect()  # in memory: this program never writes identifiable data to disk
    try:
        con.execute("SET temp_directory = ''")  # and DuckDB may not spill it there either
        ingest.load(con, data)
        normalize.normalize(con)
        con.execute(f"ATTACH '{str(draft).replace(chr(39), chr(39) * 2)}' AS pub")
        privacy.publish(con, privacy.load_key(key_file))
        con.execute("CREATE TABLE pub.row_log AS SELECT * FROM row_log ORDER BY ALL")
        con.execute("CREATE TABLE pub.rule_counts AS SELECT * FROM rule_counts ORDER BY ALL")
        rows = _reconcile(con)
        audit = privacy.audit(con)
        rules = [dict(zip(("file", "action", "rule", "rows"), r)) for r in
                 con.execute("SELECT * FROM rule_counts ORDER BY ALL").fetchall()]
        con.execute("DETACH pub")
    except BaseException:
        con.close()
        draft.unlink(missing_ok=True)
        raise
    con.close()
    draft.replace(final)

    with duckdb.connect(str(final), read_only=True) as clean:
        answer = count_patients(clean, RESEARCH_QUESTION)
        log = clean.execute("SELECT * FROM row_log").fetchall()
    summary = {"answer": answer, "rows": rows, "rules": rules, "privacy_audit": audit,
               "seconds": round(time.perf_counter() - started, 1)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    (out / "rejected_rows.csv").write_text(
        "file,source_row,action,reason\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in log),
        encoding="utf-8")
    (out / "report.html").write_text(report.render(summary), encoding="utf-8")
    return summary


def _reconcile(con) -> list[dict]:
    """Prove that rows in = rows published + rows rejected + rows removed, for each file."""
    result = []
    for name in FILES:
        read = con.execute("SELECT n FROM input_rows WHERE file = ?", [name]).fetchone()[0]
        kept = con.execute(f"SELECT count(*) FROM pub.{name}").fetchone()[0]
        rejected, removed = con.execute(
            "SELECT count(*) FILTER (action = 'rejected'), count(*) FILTER (action = 'removed') "
            "FROM row_log WHERE file = ?", [name]).fetchone()
        if read != kept + rejected + removed:
            raise ReconciliationError(f"{name}: read {read}, but {kept} + {rejected} + {removed}")
        result.append({"file": name, "read": read, "kept": kept,
                       "rejected": rejected, "removed": removed})
    return result
