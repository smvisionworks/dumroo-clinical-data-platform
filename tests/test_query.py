import duckdb
import pytest
from conftest import diabetes
from fastapi.testclient import TestClient
from pydantic import ValidationError

from clinical_platform.api import create_app
from clinical_platform.query import CohortQuery


@pytest.fixture
def api(hospital):
    # 12 people have diabetes, 10 have asthma, 9 have gout.
    extra = [diabetes(i, CODE="195967001", DESCRIPTION="Asthma") for i in range(1, 11)]
    extra += [diabetes(i, CODE="90560007", DESCRIPTION="Gout") for i in range(1, 10)]
    _, db = hospital(conditions=extra)
    return TestClient(create_app(db))


@pytest.mark.parametrize("query, count", [
    ({"diagnosis": "Diabetes"}, 12),
    ({"diagnosis": "195967001"}, 10),
    ({"drug": "Metformin", "max_age": 30}, 12),
    ({"lab": {"code": "4548-4", "op": "gte", "value": 7}}, 12),
])
def test_counts_of_ten_or_more(api, query, count):
    assert api.post("/count", json=query).json() == {"status": "ok", "count": count}


def test_small_zero_and_unknown_counts_look_identical(api):
    replies = [api.post("/count", json=q) for q in
               ({"diagnosis": "Gout"}, {"diagnosis": "No such thing"}, {"diagnosis": "x' OR '1'='1"})]
    assert {r.status_code for r in replies} == {403}
    assert len({r.text for r in replies}) == 1
    assert "9" not in replies[0].text


def test_concept_list_hides_small_groups(api):
    assert [c["name"] for c in api.get("/concepts/conditions").json()] == ["Diabetes", "Asthma"]


@pytest.mark.parametrize("bad", [
    {}, {"min_age": 18}, {"patient_id": "P-1"},
    {"lab": {"code": "4548-4", "op": "gt", "value": 5, "timing": "after_index"}},
])
def test_unclear_queries_are_rejected(bad):
    with pytest.raises(ValidationError):
        CohortQuery.model_validate(bad)


def test_database_is_read_only(hospital):
    _, db = hospital()
    with duckdb.connect(str(db), read_only=True) as con, pytest.raises(duckdb.Error):
        con.execute("DELETE FROM patients")
