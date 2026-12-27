"""HTTP API. It opens the private database read-only and returns counts, never records."""
from pathlib import Path
from typing import Literal

import duckdb
from fastapi import FastAPI, HTTPException

from .query import CohortQuery, count_patients, list_concepts


def create_app(database: Path) -> FastAPI:
    app = FastAPI(title="Mini Clinical Data Platform")
    con = duckdb.connect(str(database), read_only=True)

    @app.post("/count")
    def count(query: CohortQuery) -> dict:
        result = count_patients(con.cursor(), query)
        if result["status"] == "refused":
            raise HTTPException(status_code=403, detail=result["reason"])
        return result

    @app.get("/concepts/{kind}")
    def concepts(kind: Literal["conditions", "medications", "observations"]) -> list[dict]:
        return list_concepts(con.cursor(), kind)

    return app
