"""Sample rounds (DESKTOP_PLAN.md, Phase 3): the spread, picking a sample, a sample run that
grades exactly its answers, grading the same answers again after an edit (only the changed
item is called), agreement with a human's grades, human grades never reaching a prompt, the
"sample first" stop, and the rubric written back as YAML.

The model is the fake provider of test_desktop_providers (made-up verdicts: credit when the
answer names gravity or the Earth). All data is made up.
"""

from __future__ import annotations

import json
import re
from collections import Counter

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.desktop.server import SAMPLE_FIRST
from app.grader import adapters, agreement, grade, runner, sample, store
from app.grader.adapters import parse_responses, read_rubric_yaml
from app.grader.model import SHARED, Assessment, Criterion, Problem, Response

from test_desktop_providers import GOOD_KEY, _finish, desktop, fake, memory_keys  # noqa: F401  (fixtures)

PROBLEM_INFO = (
    "problem_id,problem_text,rubric_item,weight\n"
    "v1,A ball is dropped from rest. Why does it speed up?,Names gravity as the cause,1\n"
    "v1,A ball is dropped from rest. Why does it speed up?,Says the speed grows steadily,1\n"
    "v2,A rock is dropped from rest. Why does it speed up?,Names gravity as the cause,1\n"
    "v2,A rock is dropped from rest. Why does it speed up?,Says the speed grows steadily,1\n"
)
# Human grades for 8 answers; S09 has none, S10 says NA, S11 is left out later.
RESPONSES = (
    "student_id,problem_id,response_text,rubric_1,rubric_2,rubric_item\n"
    "S01,v1,Gravity pulls it down so it speeds up steadily.,1,1,x\n"
    "S02,v1,It just falls.,0,0,x\n"
    "S03,v1,The Earth pulls on it.,1,0,x\n"
    "S04,v1,Because it is heavy.,1,0,x\n"
    "S05,v2,Gravity accelerates the rock.,1,1,x\n"
    "S06,v2,No idea really.,0,0,x\n"
    "S07,v2,The Earth's gravity keeps pulling.,1,1,x\n"
    "S08,v2,Air pushes it.,0,1,x\n"
    "S09,v2,Gravity.,,,x\n"
    "S10,v1,NA,0,0,x\n"
)


# --- human grades in the responses file -------------------------------------------------------

def _bank_obj() -> Assessment:
    a, _ = adapters.load_problem_info(PROBLEM_INFO, "Falling")
    return a


def test_human_grades_are_read_from_rubric_columns():
    a = _bank_obj()
    responses, found = parse_responses(RESPONSES, a)
    by = {r.id: r for r in responses}
    assert by["S01"].human == {"1": 1, "2": 1} and by["S08"].human == {"1": 0, "2": 1}
    assert by["S09"].human == {}
    assert "item" not in by["S01"].human          # rubric_item is not a grade column
    codes = {f.code: f.message for f in found}
    assert "9 responses come with a human's grades (items 1, 2)" in codes["human_grades_found"]
    assert "never sent to the model" in codes["human_grades_found"]
    assert "rubric_item" in codes["columns_ignored"]


def test_human_grades_never_reach_a_prompt():
    problem = Problem(id="v1", text="A ball is dropped.")
    item = Criterion(id="*#1", problem_id=SHARED, key="1", label="Item 1", text="Names gravity.")
    plain = Response(id="S01", problem_id="v1", text="Gravity pulls it.")
    graded = plain.model_copy(update={"human": {"1": 1, "2": 0}})
    assert grade.build_messages(problem, item, graded) == grade.build_messages(problem, item, plain)


# --- the spread and the pick -------------------------------------------------------------------

def test_the_spread_is_even_and_repeatable():
    version_of = {i: f"v{i % 4}" for i in range(40)}
    picked = sample.spread(list(version_of), version_of, 10, seed=3)
    assert picked == sample.spread(list(version_of), version_of, 10, seed=3)
    counts = Counter(version_of[i] for i in picked)
    assert len(picked) == 10 and max(counts.values()) - min(counts.values()) <= 1
    assert picked != sample.spread(list(version_of), version_of, 10, seed=4)


def test_pick_prefers_human_grades_and_new_answers():
    a = _bank_obj()
    a.responses, _ = parse_responses(RESPONSES, a)
    a.responses[3].excluded = True                       # S04 left out
    pool, human_only = sample.eligible(a)
    ids = {a.responses[i].id for i in pool}
    assert human_only and ids == {"S01", "S02", "S03", "S05", "S06", "S07", "S08"}   # not S09 (no grades), S10 (NA)
    first = sample.pick(a, 4, seed=1)
    assert len(first["response_ids"]) == 4 and first["available"] == 7 and first["repeated"] == 0
    assert Counter(r.problem_id for r in a.responses if r.id in first["response_ids"]) == {"v1": 2, "v2": 2}
    assert first == sample.pick(a, 4, seed=1)
    second = sample.pick(a, 4, seed=2, avoid=set(first["response_ids"]))
    assert len(second["response_ids"]) == 4 and second["repeated"] == 1        # only 3 new ones were left
    assert len(set(second["response_ids"]) - set(first["response_ids"])) == 3
    assert sample.pick(a, 99, seed=1)["response_ids"].__len__() == 7


# --- the rubric as YAML ------------------------------------------------------------------------

def test_the_rubric_round_trips_through_yaml():
    a = _bank_obj()
    a.criteria[0].specifications = ["Counts: \"the Earth pulls\" or 'gravity'", "Does not count: weight: alone"]
    a.criteria[1].specifications = ["It must say:\n  - the speed grows\n  - at a steady rate (9.8 m/s²)"]
    text, note = sample.rubric_yaml(a)
    assert note == "" and text.startswith("judgment: binary\nrubrics:\n")
    items, _ = read_rubric_yaml(text)
    shared = [c for c in a.criteria if c.problem_id == SHARED]
    assert [(c.key, c.text, c.specifications) for c in items] == [(c.key, c.text, c.specifications) for c in shared]


def test_a_rubric_per_version_is_not_one_yaml_file():
    a = _bank_obj()
    for c in a.criteria:
        c.problem_id = "v1"
    with pytest.raises(sample.NotOneRubric):
        sample.rubric_yaml(a)


# --- sample rounds through the desktop's API ------------------------------------------------------

def _set_up(client, fake) -> str:
    client.post("/desktop/api/providers", json={"kind": "orion", "address": f"{fake.base}/portkey/v1", "key": GOOD_KEY})
    client.put("/desktop/api/settings/grading", json={"provider_id": "orion", "model": "@aoai-general/gpt-4.1"})
    bank = client.post("/grader/api/assessments/problem-info",
                       json={"name": "Falling", "csv": PROBLEM_INFO, "responses_csv": RESPONSES}).json()
    assert client.post(f"/grader/api/assessments/{bank['id']}/rubric/approve").status_code == 200
    assert client.post(f"/grader/api/assessments/{bank['id']}/responses", json={"use_held": True}).status_code == 200
    return bank["id"]


def _sample_run(client, aid: str, ids: list[str], seed: int | None = None, k: int = 1) -> dict:
    with client:
        res = client.post("/grader/api/runs", json={"assessment_id": aid, "k": k, "kind": "sample",
                                                    "response_ids": ids, "seed": seed})
        assert res.status_code == 200, res.text
        return _finish(client, res.json()["id"])


def _chats(fake) -> list[dict]:
    return [r for r in fake.requests if r["method"] == "POST"]


def test_sample_rounds_the_edit_loop_and_the_sample_first_stop(desktop, fake, memory_keys):
    aid = _set_up(desktop, fake)
    health = desktop.get("/grader/api/health").json()
    assert health["sample_first"] == SAMPLE_FIRST and health["sample_sizes"] == {"min": 5, "max": 30, "default": 10}

    # Grading everything waits for a sample round.
    full = desktop.post("/grader/api/runs", json={"assessment_id": aid})
    assert full.status_code == 409 and full.json()["detail"]["message"] == SAMPLE_FIRST

    picked = desktop.post("/grader/api/sample", json={"assessment_id": aid, "n": 4}).json()
    assert len(picked["response_ids"]) == 4 and picked["human_only"] is True and picked["available"] == 8
    estimate = desktop.post("/grader/api/runs/estimate", json={
        "assessment_id": aid, "k": 1, "kind": "sample", "response_ids": picked["response_ids"]}).json()
    assert {k: estimate[k] for k in ("answers", "grades", "calls", "cached", "new", "model")} == {
        "answers": 4, "grades": 8, "calls": 8, "cached": 0, "new": 8, "model": "@aoai-general/gpt-4.1"}
    assert estimate["measured"] is None and estimate["seconds"] is None     # no sample round yet

    first = _sample_run(desktop, aid, picked["response_ids"], picked["seed"])
    assert first["status"] == "done" and first["config"]["kind"] == "sample"
    assert first["config"]["response_ids"] == picked["response_ids"] and first["config"]["seed"] == picked["seed"]
    assert {c["response_id"] for c in first["cells"]} == set(picked["response_ids"])   # exactly its answers
    assert first["total_calls"] == 8 and len(_chats(fake)) == 8
    # No human grade reaches the model: the requests carry the answers, never the grade columns.
    assert not any(re.search(r"rubric_\d", json.dumps(r["body"])) for r in _chats(fake))

    # Agreement, item by item, equals agreement.stats on the same pairs.
    got = desktop.get(f"/grader/api/runs/{first['id']}/agreement").json()
    bank = desktop.get(f"/grader/api/assessments/{aid}").json()
    human = {r["id"]: r["human"] for r in bank["responses"]}
    for item in got["items"]:
        pairs = [(human[c["response_id"]][item["key"]], c["final"]) for c in first["cells"]
                 if c["instance_id"].endswith(f"#{item['key']}")]
        expected = agreement.stats(pairs)
        assert {k: item[k] for k in expected} == expected
        assert item["sentence"] == sample.sentence(expected)
    assert got["overall"]["n"] == 8

    # Every vote of the round, with its reasons.
    cells = desktop.post(f"/grader/api/runs/{first['id']}/cells",
                         json={"instance_ids": [c["instance_id"] for c in first["cells"]]}).json()
    assert len(cells) == 8 and all(len(c["samples"]) == 1 and c["samples"][0]["comparison"] for c in cells)

    # Now everything may be graded.
    with desktop:
        full = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1})
        assert full.status_code == 200, full.text
        _finish(desktop, full.json()["id"])

    # Edit item 2, approve again: grading everything waits for a new round.
    assert desktop.post(f"/grader/api/assessments/{aid}/rubric/unlock").status_code == 200
    items = [{"key": c["key"], "text": c["text"], "points": c["points"], "specifications": c["specifications"]}
             for c in bank["criteria"] if c["problem_id"] == ""]
    items[1]["text"] = "Says the speed grows by the same amount every second"
    assert desktop.put(f"/grader/api/assessments/{aid}/rubric", json={"problem_id": "", "items": items}).status_code == 200
    assert desktop.post(f"/grader/api/assessments/{aid}/rubric/approve").status_code == 200
    full = desktop.post("/grader/api/runs", json={"assessment_id": aid})
    assert full.status_code == 409 and full.json()["detail"]["message"] == SAMPLE_FIRST

    # The same answers again: only the changed item is called; the other comes from the cache.
    estimate = desktop.post("/grader/api/runs/estimate", json={
        "assessment_id": aid, "k": 1, "kind": "sample", "response_ids": picked["response_ids"]}).json()
    assert estimate["calls"] == 8 and estimate["cached"] == 4 and estimate["new"] == 4
    before = len(_chats(fake))
    again = _sample_run(desktop, aid, picked["response_ids"], picked["seed"])
    assert again["cached_calls"] == 4 and len(_chats(fake)) - before == 4
    changed = [r["body"] for r in _chats(fake)[before:]]
    assert all("the same amount every second" in json.dumps(b) for b in changed)

    # A new sample prefers answers no earlier round used.
    fresh = desktop.post("/grader/api/sample", json={"assessment_id": aid, "n": 4}).json()
    assert not set(fresh["response_ids"]) & set(picked["response_ids"]) and fresh["repeated"] == 0

    # The rounds are a history, and the rubric can be saved as YAML.
    heads = desktop.get(f"/grader/api/runs?assessment_id={aid}").json()
    assert [h["config"]["kind"] for h in heads].count("sample") == 2
    assert [h["rubric_revision"] for h in heads if h["config"]["kind"] == "sample"] == [2, 1]
    saved = desktop.get(f"/grader/api/assessments/{aid}/rubric.yaml").json()
    assert saved["filename"] == "Falling Grading Rubric.yaml"
    assert "the same amount every second" in saved["yaml"]
    assert [c.text for c in read_rubric_yaml(saved["yaml"])[0]][1] == items[1]["text"]


def test_a_sample_needs_its_answers(desktop, fake, memory_keys):
    aid = _set_up(desktop, fake)
    res = desktop.post("/grader/api/runs", json={"assessment_id": aid, "kind": "sample"})
    assert res.status_code == 409 and "needs its answers" in res.json()["detail"]["message"]


def test_the_web_app_has_no_sample_first_stop(tmp_path, monkeypatch):
    from app.grader.api import router

    monkeypatch.setenv("GRADER_DATA_DIR", str(tmp_path / "data"))
    store.reset_for_tests()
    runner._RUNS.clear()
    assert runner.SAMPLE_FIRST is None
    web = FastAPI()
    web.include_router(router)
    health = TestClient(web).get("/grader/api/health").json()
    assert health["sample_first"] is None
    store.reset_for_tests()
