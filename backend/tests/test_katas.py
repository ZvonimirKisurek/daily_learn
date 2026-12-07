"""Code katas: every kata is well formed, its solution passes its tests, its starter fails them; the API grades by code."""
import importlib.util

import psycopg
import pytest

from app.curriculum import katas
from app.mastery import sandbox
from tests.test_api import client  # noqa: F401

ALL = katas.all_katas()
NEEDS = {"scikit-learn": "sklearn"}


def _run(k: katas.Kata, code: str) -> sandbox.RunResult:
    for pkg in k.spec.requires:
        if importlib.util.find_spec(NEEDS.get(pkg, pkg)) is None:
            pytest.skip(f"{pkg} is not installed (pip install -e '.[dev]')")
    return sandbox.run_suite({k.module: code, k.test_path: k.test_code}, k.test_path, timeout_s=120)


def _pytest_output(k: katas.Kata, failing: set[str] = frozenset()) -> str:
    lines = [f"{k.test_path}::{n} {'FAILED' if n in failing else 'PASSED'}" for n in k.test_names]
    return "\n".join(lines) + f"\n==== {len(k.test_names) - len(failing)} passed in 0.12s ===="


# ================================================================================ content
def test_the_first_batch_is_loaded_in_path_order():
    assert len(ALL) >= 9
    assert [(k.spec.level, k.spec.topic) for k in ALL] == sorted((k.spec.level, k.spec.topic) for k in ALL)
    assert {k.spec.level for k in ALL} >= {4, 5, 6}


@pytest.mark.parametrize("k", ALL, ids=lambda k: k.id)
def test_kata_is_well_formed(k):
    assert k.module.endswith(".py") and k.test_path == f"test_{k.module}"
    assert "NotImplementedError" in k.starter and "NotImplementedError" not in k.solution
    assert len(k.spec.hints) == 3 and k.spec.why.strip() and k.spec.bridge.strip() and k.spec.task.strip()
    assert katas.topic_label(k) and katas.skill_of(k)


@pytest.mark.parametrize("k", ALL, ids=lambda k: k.id)
def test_solution_passes_every_test(k):
    res = _run(k, k.solution)
    assert res.status == "passed" and res.passed == len(k.test_names), res.output[-3000:]


@pytest.mark.parametrize("k", ALL, ids=lambda k: k.id)
def test_untouched_starter_fails(k):
    """The tests must really check the work: an unedited starter fails at least all but one test (a style check such
    as 'no Python loops' may pass on an empty stub)."""
    res = _run(k, k.starter)
    assert res.status == "failed" and res.failed >= len(k.test_names) - 1, res.output[-3000:]


def test_bad_kata_files_are_rejected(tmp_path):
    good = katas.KATA_DIR / "cosine-search"
    spec = (good / "kata.yaml").read_text()
    with pytest.raises(ValueError, match="no topic"):
        katas.KataSpec.model_validate({**__import__("yaml").safe_load(spec), "topic": 9})
    bad = tmp_path / "cosine-search"
    (bad / "starter").mkdir(parents=True)
    (bad / "kata.yaml").write_text(spec)
    with pytest.raises(ValueError, match="exactly one module"):
        katas.load_kata(bad)


# ================================================================================ API
async def test_list_and_detail_hide_the_solution_until_passed(client, db):  # noqa: F811
    lst = (await client.get("/api/katas")).json()
    assert lst["tracking"] is True and lst["current_level"] == 1
    first = lst["levels"][0]["katas"][0]
    assert first["progress"] == {"attempts": 0, "passed": False, "passed_at": None, "solution_revealed": False, "last_report": None}
    d = (await client.get(f"/api/katas/{first['id']}")).json()
    assert d["solution"] is None and len(d["hints"]) == 3 and d["starter"]["content"] and d["tests"]["content"]
    assert d["run_command"] == f"python -m pytest -v {d['tests']['path']}" and d["prev_id"] is None and d["next_id"]
    assert (await client.get("/api/katas/nope")).status_code == 404


async def test_submit_is_graded_by_the_parsed_test_output(client, db):  # noqa: F811
    k = katas.get("cosine-search")
    assert (await client.post(f"/api/katas/{k.id}/submit", json={"test_output": "it works on my machine"})).status_code == 422
    r = (await client.post(f"/api/katas/{k.id}/submit", json={"test_output": _pytest_output(k, {k.test_names[0]})})).json()
    assert not r["passed"] and r["solution"] is None and r["progress"]["attempts"] == 1 and k.test_names[0] in r["summary"]
    r = (await client.post(f"/api/katas/{k.id}/submit", json={"test_output": _pytest_output(k)})).json()
    assert r["passed"] and r["first_pass"] and r["solution"]["content"] == k.solution
    assert r["skill"]["slug"] == "classical-ml" and r["skill"]["delta"] > 0
    again = (await client.post(f"/api/katas/{k.id}/submit", json={"test_output": _pytest_output(k)})).json()
    assert again["passed"] and not again["first_pass"] and again["skill"] is None and again["progress"]["attempts"] == 3
    lst = (await client.get("/api/katas")).json()
    assert any(x["id"] == k.id and x["progress"]["passed"] for lv in lst["levels"] for x in lv["katas"])


async def test_a_pass_after_revealing_the_solution_moves_no_skill(client, db):  # noqa: F811
    k = katas.get("py-word-counts")
    d = (await client.post(f"/api/katas/{k.id}/reveal")).json()
    assert d["solution"]["content"] == k.solution and d["progress"]["solution_revealed"]
    r = (await client.post(f"/api/katas/{k.id}/submit", json={"test_output": _pytest_output(k)})).json()
    assert r["passed"] and r["skill"] is None


async def test_pages_work_before_the_migration_is_applied(client, db):  # noqa: F811
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("alter table kata_progress rename to kata_progress_off")
    try:
        lst = (await client.get("/api/katas")).json()
        assert lst["tracking"] is False and lst["levels"]
        k = ALL[0]
        assert (await client.get(f"/api/katas/{k.id}")).json()["tracking"] is False
        r = await client.post(f"/api/katas/{k.id}/submit", json={"test_output": _pytest_output(k)})
        assert r.status_code == 503 and "migration" in r.json()["detail"]
    finally:
        with psycopg.connect(db, autocommit=True) as conn:
            conn.execute("alter table kata_progress_off rename to kata_progress")
