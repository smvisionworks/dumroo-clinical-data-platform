"""Command line: run, query, serve, and demo-bad-inputs."""
import argparse
import sys
from pathlib import Path

import duckdb
from pydantic import ValidationError

from .ingest import InputError
from .pipeline import ReconciliationError, run
from .privacy import LeakError
from .query import CohortQuery, count_patients


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clinical_platform", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="build the private dataset and answer the research question")
    p.add_argument("--data", type=Path, required=True, help="folder with the four CSV files")
    p.add_argument("--out", type=Path, default=Path("output"))
    p.add_argument("--key-file", type=Path, default=Path(".pseudonym_key"))

    p = sub.add_parser("query", help="count patients, given a JSON query")
    p.add_argument("json", help='for example {"drug": "metformin", "min_age": 18}')
    p.add_argument("--db", type=Path, default=Path("output/clinical.duckdb"))

    p = sub.add_parser("serve", help="start the query API on this computer")
    p.add_argument("--db", type=Path, default=Path("output/clinical.duckdb"))
    p.add_argument("--port", type=int, default=8000)

    p = sub.add_parser("demo-bad-inputs", help="add bad rows to a sample and show what happens")
    p.add_argument("--data", type=Path, required=True)
    return parser


def _print_summary(summary: dict, out: Path) -> None:
    print(f"{'file':<14}{'read':>11}{'kept':>11}{'rejected':>10}{'repeats':>9}")
    for r in summary["rows"]:
        print(f"{r['file']:<14}{r['read']:>11,}{r['kept']:>11,}{r['rejected']:>10,}{r['removed']:>9,}")
    answer = summary["answer"]
    print(f"\nPrivacy check: {summary['privacy_audit']['leaks']} leaks")
    print(f"Research question answer: {answer['count'] if answer['status'] == 'ok' else answer['reason']}")
    print(f"Finished in {summary['seconds']}s. Report: {out / 'report.html'}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "run":
            _print_summary(run(args.data, args.out, args.key_file), args.out)
        elif args.command == "query":
            with duckdb.connect(str(args.db), read_only=True) as con:
                result = count_patients(con, CohortQuery.model_validate_json(args.json))
            print(result["count"] if result["status"] == "ok" else result["reason"])
        elif args.command == "serve":
            import uvicorn

            from .api import create_app
            uvicorn.run(create_app(args.db), host="127.0.0.1", port=args.port)
        else:
            from .bad_inputs import demo
            return demo(args.data)
    except (InputError, LeakError, ReconciliationError, ValidationError, ValueError,
            duckdb.IOException) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0
