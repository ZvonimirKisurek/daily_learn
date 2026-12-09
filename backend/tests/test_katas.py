"""Code katas: every kata is well formed, its solution passes its tests, its starter fails them; the API grades by code."""
import importlib.util

import psycopg
import pytest

from app.curriculum import kata_debug, katas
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


# ================================================================================ debug mode (bug hunt)
DEBUG = [k for k in ALL if k.debug]


def test_the_first_debug_batch_is_loaded():
    assert len(DEBUG) >= 7


@pytest.mark.parametrize("k", DEBUG, ids=lambda k: k.id)
def test_buggy_file_differs_from_the_solution_only_on_the_bug_lines(k):
    sol, bug = k.solution.splitlines(), k.debug.code.splitlines()
    assert len(sol) == len(bug), "a planted bug keeps the line count, so marked line numbers stay meaningful"
    changed = [i + 1 for i, (a, b) in enumerate(zip(sol, bug)) if a != b and i > 0]  # line 1 is the docstring
    assert changed == k.debug.spec.bug_lines


@pytest.mark.parametrize("k", DEBUG, ids=lambda k: k.id)
def test_buggy_file_fails_some_tests_and_the_report_shows_it(k):
    for pkg in k.spec.requires:
        if importlib.util.find_spec(NEEDS.get(pkg, pkg)) is None:
            pytest.skip(f"{pkg} is not installed")
    report, _ = kata_debug.run_tests(k, k.debug.code)
    assert 0 < len(report["failed"]) < len(k.test_names) + 1 and not report["all_passed"]
    assert "FAILED" in kata_debug.bug_output(k)


def test_diff_counts_changed_lines():
    patch, n = kata_debug.diff("a\nb\nc\n", "a\nB\nc\n", "m.py")
    assert n == 1 and "-b" in patch and "+B" in patch
    assert kata_debug.diff("a\n", "a\n", "m.py") == ("", 0)


class FixerLLM:
    """The literal editor, faked: 'FIX' applies the real fix, 'WRONG' applies a wrong one-line change, 'REWRITE' changes
    many lines, anything else is too vague and changes nothing."""

    def __init__(self, kata):
        self.k, self.calls = kata, []

    def generate(self, *, system, user, output_model, grounding, **kw):
        assert output_model is kata_debug.FixOutput and "LITERAL code editor" in system and "<instruction>" in user
        self.calls.append(user)
        bug = self.k.debug.code
        if "FIX" in user:
            return kata_debug.FixOutput(applied=True, note="Changed the marked line.", code="\n".join(
                [bug.splitlines()[0]] + self.k.solution.splitlines()[1:]) + "\n")
        if "WRONG" in user:
            return kata_debug.FixOutput(applied=True, note="Added a comment.", code=bug.replace("from __future__", "# edited\nfrom __future__", 1))
        if "REWRITE" in user:
            return kata_debug.FixOutput(applied=True, note="Rewrote it.", code=self.k.solution + "\n".join(f"# pad {i}" for i in range(20)) + "\n")
        return kata_debug.FixOutput(applied=False, note="The instruction does not say what to change.", code="whatever")


@pytest.fixture
def fixer(client):  # noqa: F811
    from app.api.deps import get_llm

    k = katas.get("cosine-search")
    fake = FixerLLM(k)
    client.app.dependency_overrides[get_llm] = lambda: fake
    return k, fake


async def test_detail_shows_the_bug_hunt_but_not_the_answer(client, db):  # noqa: F811
    d = (await client.get("/api/katas/cosine-search")).json()["debug"]
    assert d["title"].startswith("Bug hunt") and d["code"] == katas.get("cosine-search").debug.code
    assert "FAILED" in d["failing_output"] and d["bug_lines"] is None and d["explanation"] is None and d["attempts"] == []
    lst = (await client.get("/api/katas")).json()
    assert any(x["debug_title"] for lv in lst["levels"] for x in lv["katas"])


async def test_a_precise_prompt_on_the_right_line_passes(client, db, fixer):  # noqa: F811
    k, fake = fixer
    line = k.debug.spec.bug_lines[0]
    r = (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [line], "prompt": "FIX: use axis=1 for row norms"})).json()
    assert "FIX: use axis=1" in fake.calls[0] and k.debug.code in fake.calls[0]  # the editor sees the buggy file and the prompt
    assert r["located"] and r["applied"] and r["report"]["all_passed"] and r["passed"] and r["first_pass"]
    assert r["changed_lines"] == 1 and "axis=1" in r["patch"] and r["skill"]["delta"] > 0
    assert r["explanation"] and r["bug_lines"] == [line] and r["solution"]["content"] == k.solution
    d = (await client.get(f"/api/katas/{k.id}")).json()
    assert d["progress"]["passed"] and d["debug"]["attempts"][0]["passed"] and d["debug"]["explanation"]


async def test_the_right_fix_on_the_wrong_line_does_not_pass(client, db, fixer):  # noqa: F811
    k, _ = fixer
    r = (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [3], "prompt": "FIX: use axis=1 for row norms"})).json()
    assert r["report"]["all_passed"] and not r["located"] and not r["passed"] and "not where the bug is" in r["summary"]
    assert r["explanation"] is None and r["solution"] is None


async def test_vague_wrong_and_oversized_fixes_do_not_pass(client, db, fixer):  # noqa: F811
    k, _ = fixer
    line = k.debug.spec.bug_lines
    vague = (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": line, "prompt": "please fix the bug in it"})).json()
    assert not vague["applied"] and vague["report"] is None and not vague["passed"] and vague["summary"].startswith("Nothing was changed")
    wrong = (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": line, "prompt": "WRONG: add a comment on top"})).json()
    assert wrong["applied"] and not wrong["report"]["all_passed"] and not wrong["passed"]
    big = (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": line, "prompt": "REWRITE the whole module please"})).json()
    assert big["too_big"] and not big["passed"]
    d = (await client.get(f"/api/katas/{k.id}")).json()
    assert len(d["debug"]["attempts"]) == 3 and not d["progress"]["passed"] and d["progress"]["attempts"] == 3


async def test_debug_input_is_validated_before_any_model_call(client, db, fixer):  # noqa: F811
    k, fake = fixer
    assert (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [999], "prompt": "FIX: use axis=1 here"})).status_code == 422
    assert (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [], "prompt": "FIX: use axis=1 here"})).status_code == 422
    assert (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [1, 2, 3, 4], "prompt": "FIX: use axis=1 here"})).status_code == 422
    assert (await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [19], "prompt": "fix"})).status_code == 422
    assert (await client.post("/api/katas/pandas-explore/debug", json={"marked_lines": [5], "prompt": "FIX: use axis=1 here"})).status_code == 404
    assert fake.calls == []


async def test_debug_needs_its_migration(client, db, fixer):  # noqa: F811
    k, fake = fixer
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("alter table kata_debug_attempts rename to kata_debug_attempts_off")
    try:
        assert (await client.get(f"/api/katas/{k.id}")).json()["debug"]["attempts"] == []
        r = await client.post(f"/api/katas/{k.id}/debug", json={"marked_lines": [19], "prompt": "FIX: use axis=1 for rows"})
        assert r.status_code == 503 and "migration" in r.json()["detail"] and fake.calls == []
    finally:
        with psycopg.connect(db, autocommit=True) as conn:
            conn.execute("alter table kata_debug_attempts_off rename to kata_debug_attempts")
