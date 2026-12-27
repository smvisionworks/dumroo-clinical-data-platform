"""Count patients in the private dataset. Only counts of 10 or more are ever returned."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MIN_COUNT = 10
REFUSAL = f"Refused: fewer than {MIN_COUNT} patients match, or the term is not in the data."
_OPS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_TIMING = {"any": "", "after_index": "AND o.date > i.d", "before_index": "AND o.date < i.d"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Lab(Strict):
    code: str = Field(description="LOINC code, such as 4548-4 for HbA1c")
    op: Literal["gt", "gte", "lt", "lte"]
    value: float = Field(allow_inf_nan=False)
    timing: Literal["any", "after_index", "before_index"] = "any"


class CohortQuery(Strict):
    """All conditions must hold. The index date is the patient's first `drug` date."""

    diagnosis: str | None = Field(None, description="SNOMED code or exact name")
    drug: str | None = Field(None, description="Generic ingredient, such as metformin")
    min_age: int | None = Field(None, ge=0, le=90, description="Age at index date")
    max_age: int | None = Field(None, ge=0, le=89, description="Age at index date")
    sex: Literal["F", "M"] | None = None
    lab: Lab | None = None

    @model_validator(mode="after")
    def _needs_index(self):
        relative = self.lab and self.lab.timing != "any"
        if self.drug is None and (relative or self.min_age is not None or self.max_age is not None):
            raise ValueError("Age and before/after timing need a drug to set the index date")
        if not any([self.diagnosis, self.drug, self.sex, self.lab]):
            raise ValueError("Give at least one condition")
        return self


RESEARCH_QUESTION = CohortQuery(
    diagnosis="44054006", drug="metformin", min_age=18,
    lab=Lab(code="4548-4", op="gt", value=5.7, timing="after_index"))


def count_patients(con, q: CohortQuery) -> dict:
    """Return {'status': 'ok', 'count': n}, or a refusal that does not reveal the number."""
    n = _exact_count(con, q)
    if n < MIN_COUNT:
        return {"status": "refused", "count": None, "reason": REFUSAL}
    return {"status": "ok", "count": n}


def _exact_count(con, q: CohortQuery) -> int:
    # User input is only ever passed as a parameter, never placed in the SQL text.
    where, params, index = ["true"], {}, ""
    if q.drug is not None:
        index = """JOIN (SELECT patient_id, min(start_date) AS d, arg_min(age, start_date) AS age
            FROM medications WHERE list_contains(string_split(name, ' / '), $drug)
            GROUP BY patient_id) i USING (patient_id)"""
        params["drug"] = q.drug.strip().lower()
    if q.diagnosis is not None:
        where.append("EXISTS (FROM conditions c WHERE c.patient_id = p.patient_id "
                     "AND (c.code = $dx OR lower(c.name) = lower($dx)))")
        params["dx"] = q.diagnosis.strip()
    if q.min_age is not None:
        where.append("i.age >= $min_age")
        params["min_age"] = q.min_age
    if q.max_age is not None:
        where.append("i.age <= $max_age")
        params["max_age"] = q.max_age
    if q.sex is not None:
        where.append("p.sex = $sex")
        params["sex"] = q.sex
    if q.lab is not None:
        where.append(f"EXISTS (FROM observations o WHERE o.patient_id = p.patient_id "
                     f"AND o.code = $lab AND o.value_num {_OPS[q.lab.op]} $value "
                     f"{_TIMING[q.lab.timing]})")
        params |= {"lab": q.lab.code.strip(), "value": q.lab.value}
    sql = f"SELECT count(DISTINCT p.patient_id) FROM patients p {index} WHERE {' AND '.join(where)}"
    return con.execute(sql, params).fetchone()[0]


def list_concepts(con, kind: Literal["conditions", "medications", "observations"]) -> list[dict]:
    """Codes a researcher can ask about, leaving out any with fewer than 10 patients."""
    if kind not in ("conditions", "medications", "observations"):
        raise ValueError(kind)
    rows = con.execute(f"""SELECT code, name, count(DISTINCT patient_id) n FROM {kind}
        GROUP BY ALL HAVING n >= {MIN_COUNT} ORDER BY n DESC, code, name""").fetchall()
    return [{"code": c, "name": name, "patients": n} for c, name, n in rows]
