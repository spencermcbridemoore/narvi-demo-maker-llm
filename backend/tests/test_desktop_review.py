"""The review (DESKTOP_PLAN.md, Phase 4): the review rule's size and its edge cases, the random
part first and never empty, the same answers after reopening, the instructor's decisions and
the estimate they give, another sample of new answers, and decisions carried over to a new run
only where the item and the answer are unchanged.

The model is the fake provider of test_desktop_providers. All data is made up.
"""

from __future__ import annotations

from collections import Counter

import pytest

from app.desktop import review
from app.grader import runner
from app.grader.model import Cell, Sample

from test_desktop_providers import GOOD_KEY, _finish, desktop, fake, memory_keys  # noqa: F401  (fixtures)
from test_desktop_sample import PROBLEM_INFO

RESPONSES = "student_id,problem_id,response_text,rubric_1,rubric_2\n" + "".join(
    f"S{i:02d},{'v1' if i % 2 else 'v2'},{'Gravity pulls it down steadily.' if i % 3 else 'It just falls.'},1,0\n"
    for i in range(1, 13)
) + "S13,v1,NA,0,0\n"


# --- the size rule -------------------------------------------------------------------------------

def _answers(n: int, flagged: int, versions: int = 4) -> list[tuple[str, str, bool]]:
    return [(f"R{i:03d}", f"v{i % versions}", i < flagged) for i in range(n)]


@pytest.mark.parametrize("n, flagged, random_n", [
    (500, 0, 50),       # 10% of 500 = 50 > 30: 50 random
    (500, 20, 30),      # 50 - 20 = 30, and at least R = 30
    (500, 80, 30),      # more flagged than the target: still R random
    (200, 40, 30),      # 10% = 20 < 30: the review reaches 30 flagged already; still R random
    (100, 5, 30),       # 30 - 5 = 25 < R: 30 random
    (12, 2, 10),        # few answers: every unflagged one (the review holds everything)
    (12, 12, 0),        # all flagged: no unflagged answer left to pick
    (40, 0, 30),        # none flagged
])
def test_the_size_rule(n, flagged, random_n):
    parts = review.compose(_answers(n, flagged), seed=5)
    assert len(parts["flagged"]) == flagged
    assert len(parts["random"]) == random_n
    assert not set(parts["random"]) & set(parts["flagged"])
    assert len(parts["random"]) + len(parts["flagged"]) >= min(n, max(30, -(-n // 10)))


def test_the_random_part_is_never_empty_and_spread():
    for n, flagged in [(31, 30), (5, 4), (1000, 999)]:
        assert len(review.compose(_answers(n, flagged), seed=1)["random"]) >= 1
    parts = review.compose(_answers(400, 10), seed=9)
    counts = Counter(rid for rid in parts["random"])
    assert max(counts.values()) == 1
    by_version = Counter(int(rid[1:]) % 4 for rid in parts["random"])
    assert max(by_version.values()) - min(by_version.values()) <= 1
    assert parts == review.compose(_answers(400, 10), seed=9)          # a seed gives the same review
    assert parts["random"] != review.compose(_answers(400, 10), seed=10)["random"]


def test_review_flags_low_confidence_hard_flags_and_changed_items():
    run = runner.Run(id="r1", assessment_id="b", config=runner.RunConfig())

    def cell(rid: str, key: str, votes: list[int], flags: list[str] | None = None, previous=None) -> None:
        c = Cell(instance_id=f"{rid}#{key}", response_id=rid, criterion_id=f"*#{key}",
                 samples=[Sample(verdict=v, evidence=["a quote"]) for v in votes])
        runner.resolve(c)
        c.flags += flags or []
        c.previous = previous
        run.cells[c.instance_id] = c

    cell("A", "1", [1, 1, 1])
    cell("B", "1", [1, 0, 1])                                   # 2 of 3: below 80%
    cell("C", "1", [1, 1, 1], ["quote_missing"])                # a hard flag
    cell("D", "1", [0, 0, 0], previous={"final": 1, "justification": "x"})   # the item changed
    cell("E", "1", [1, 1, 1], ["no_answer"])                    # never reviewed
    built = review.build(run, {k: "v1" for k in "ABCDE"}, seed=3)
    first = built["rounds"][0]
    assert sorted(first["flagged"]) == ["B", "C", "D"] and first["random"] == ["A"] and built["answers"] == 4


# --- through the desktop's API ----------------------------------------------------------------------

def _graded_bank(client, fake, k: int = 1) -> tuple[str, str]:
    """A bank with a sample round and a full run, graded through the fake provider."""
    client.post("/desktop/api/providers", json={"kind": "orion", "address": f"{fake.base}/portkey/v1", "key": GOOD_KEY})
    client.put("/desktop/api/settings/grading", json={"provider_id": "orion", "model": "@aoai-general/gpt-4.1"})
    bank = client.post("/grader/api/assessments/problem-info",
                       json={"name": "Falling", "csv": PROBLEM_INFO, "responses_csv": RESPONSES}).json()
    aid = bank["id"]
    assert client.post(f"/grader/api/assessments/{aid}/rubric/approve").status_code == 200
    assert client.post(f"/grader/api/assessments/{aid}/responses", json={"use_held": True}).status_code == 200
    with client:
        picked = client.post("/grader/api/sample", json={"assessment_id": aid, "n": 5}).json()
        sample = client.post("/grader/api/runs", json={"assessment_id": aid, "k": k, "kind": "sample",
                                                       "response_ids": picked["response_ids"]}).json()
        assert _finish(client, sample["id"])["status"] == "done"
        full = client.post("/grader/api/runs", json={"assessment_id": aid, "k": k, "carry_over": True}).json()
        assert _finish(client, full["id"])["status"] == "done"
    return aid, full["id"]


def test_a_review_reopens_with_the_same_answers_and_estimates(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    # Grade all's estimate now comes with the sample's measured speed.
    est = desktop.post("/grader/api/runs/estimate", json={"assessment_id": aid, "k": 1}).json()
    assert est["new"] == 0 and est["cached"] == est["calls"] == 24 and est["measured"]["seconds_per_call"] > 0

    first = desktop.post(f"/desktop/api/review/{rid}").json()
    assert first["total"] == 12 and first["answers"] == 12          # 12 answered; S13 says NA
    assert first["summary"].startswith("12 answers: 12 picked at random, 0 with low confidence or a flag")
    assert [i["part"] for i in first["items"]] == ["random"] * 12
    assert first["checked"] == 0 and first["random_done"] is False and first["estimate"]["sentence"] == ""
    again = desktop.post(f"/desktop/api/review/{rid}").json()
    assert [i["response_id"] for i in again["items"]] == [i["response_id"] for i in first["items"]]
    runner._RUNS.clear()                                             # as after a restart: read from disk
    reopened = desktop.post(f"/desktop/api/review/{rid}").json()
    assert [i["response_id"] for i in reopened["items"]] == [i["response_id"] for i in first["items"]]
    assert reopened["settings"]["seed"] == first["settings"]["seed"]

    # Check three answers; change item 1 on two of them (the AI gave credit), with a reason.
    order = [i["response_id"] for i in first["items"]]
    run = desktop.get(f"/grader/api/runs/{rid}").json()
    finals = {c["instance_id"]: c["final"] for c in run["cells"]}
    flipped = 0
    for target in order[:3]:
        ai1 = finals[f"{target}#1"]
        grades = {"1": 1 - ai1} if flipped < 2 else {}
        flipped += bool(grades)
        res = desktop.post(f"/grader/api/runs/{rid}/decide", json={
            "response_id": target, "grades": grades, "justifications": {"1": "It names the cause."}, "checked": True})
        assert res.status_code == 200 and all(c["reviewed"] for c in res.json())
    view = desktop.post(f"/desktop/api/review/{rid}").json()
    est = view["estimate"]
    assert view["checked"] == 3 and est["checked_random"] == 3 and est["graded"] == 6 and est["changed"] == 2
    assert est["by_item"] == {"1": 2} and est["unchecked_grades"] == 18 and est["likely_wrong"] == 6
    assert est["sentence"].startswith("You changed 2 of 6 grades in the random part (33%), mostly Item 1.")
    assert "about 6" in est["sentence"] and "9 random answers are not checked yet" in est["sentence"]
    cell = desktop.post(f"/grader/api/runs/{rid}/cell", json={"instance_id": f"{order[0]}#1"}).json()
    assert cell["justification"] == "It names the cause." and cell["override"] == 1 - finals[f"{order[0]}#1"]
    # Undo: the AI's grade stands again.
    desktop.post(f"/grader/api/runs/{rid}/decide", json={"response_id": order[0], "grades": {"1": None}})
    assert desktop.post(f"/desktop/api/review/{rid}").json()["estimate"]["changed"] == 1

    # Every answer is in the review already: no other sample to take.
    assert desktop.post(f"/desktop/api/review/{rid}/more").status_code == 409
    # A sample round is not reviewed here.
    heads = desktop.get(f"/grader/api/runs?assessment_id={aid}").json()
    sample_id = next(h["id"] for h in heads if h["config"]["kind"] == "sample")
    assert desktop.post(f"/desktop/api/review/{sample_id}").status_code == 409


def test_another_sample_takes_new_answers(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    desktop.put("/desktop/api/settings/review", json={"threshold": 0.8, "share": 0.1, "floor": 4, "least_random": 4})
    first = desktop.post(f"/desktop/api/review/{rid}").json()
    assert first["total"] == 4
    more = desktop.post(f"/desktop/api/review/{rid}/more").json()
    ids = [i["response_id"] for i in more["items"]]
    assert more["total"] == 8 and len(set(ids)) == 8 and [i["round"] for i in more["items"]] == [1] * 4 + [2] * 4
    assert more["summary"].endswith("4 more in later samples.")
    assert desktop.post(f"/desktop/api/review/{rid}/more").json()["total"] == 12
    assert desktop.post(f"/desktop/api/review/{rid}/more").status_code == 409


def test_decisions_carry_over_only_where_item_and_answer_are_unchanged(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    run = desktop.get(f"/grader/api/runs/{rid}").json()
    finals = {c["instance_id"]: c["final"] for c in run["cells"]}
    for target in ("S01", "S02"):
        desktop.post(f"/grader/api/runs/{rid}/decide", json={
            "response_id": target, "grades": {"1": 1 - finals[f"{target}#1"], "2": 1 - finals[f"{target}#2"]},
            "justifications": {"1": "one", "2": "two"}, "checked": True})
    # Reword item 2 only, approve, sample again (only item 2 is called), grade everything again.
    bank = desktop.get(f"/grader/api/assessments/{aid}").json()
    desktop.post(f"/grader/api/assessments/{aid}/rubric/unlock")
    items = [{"key": c["key"], "text": c["text"], "points": c["points"], "specifications": c["specifications"]}
             for c in bank["criteria"] if c["problem_id"] == ""]
    items[1]["text"] = "Says the speed grows by the same amount every second"
    desktop.put(f"/grader/api/assessments/{aid}/rubric", json={"problem_id": "", "items": items})
    assert desktop.post(f"/grader/api/assessments/{aid}/rubric/approve").status_code == 200
    with desktop:
        heads = desktop.get(f"/grader/api/runs?assessment_id={aid}").json()
        ids = next(h for h in heads if h["config"]["kind"] == "sample")["config"]["response_ids"]
        s2 = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1, "kind": "sample", "response_ids": ids}).json()
        _finish(desktop, s2["id"])
        new = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1, "carry_over": True}).json()
        done = _finish(desktop, new["id"])
    assert done["carried"] == {"kept": 2, "changed_item": 2}
    cells = {c["instance_id"]: c for c in done["cells"]}
    for target in ("S01", "S02"):
        one, two = cells[f"{target}#1"], cells[f"{target}#2"]
        assert one["override"] == 1 - finals[f"{target}#1"] and one["justification"] == "one" and one["reviewed"]
        assert one["resolved_by"] == "teacher"
        assert two["override"] is None and two["justification"] == "" and not two["reviewed"]
        assert two["previous"] == {"final": 1 - finals[f"{target}#2"], "justification": "two"}
    assert all(c["previous"] is None for iid, c in cells.items() if not iid.startswith(("S01#", "S02#")))
    # The answers whose item changed go back to the review, among the flagged ones.
    view = desktop.post(f"/desktop/api/review/{new['id']}").json()
    flagged = {i["response_id"] for i in view["items"] if i["part"] == "flagged"}
    assert flagged == {"S01", "S02"} and all(i["changed_item"] for i in view["items"] if i["part"] == "flagged")

    # Without carry_over (the web app's runs), nothing comes over.
    with desktop:
        plain = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1}).json()
        plain = _finish(desktop, plain["id"])
    assert plain["carried"] is None and all(c["override"] is None for c in plain["cells"])


def test_an_answer_whose_text_changed_keeps_nothing():
    """Carry-over needs the same answer text (its fingerprint), not only the same id."""
    from app.grader.model import Assessment, Criterion, Problem, Response

    bank = Assessment(id="b1", name="x", source="csv", kind="bank",
                      problems=[Problem(id="v1", text="p")],
                      criteria=[Criterion(id="*#1", problem_id="", key="1", label="Item 1", text="t")],
                      responses=[Response(id="S01", problem_id="v1", text="new text")])
    old = runner.Run(id="old", assessment_id="b1", config=runner.RunConfig(), status="done",
                     response_fingerprints={"S01": "fingerprint-of-the-old-text"},
                     rubric_copy={"versions": [{"id": "v1", "items": [{"key": "1", "text": "t"}]}]})
    old.cells["S01#1"] = Cell(instance_id="S01#1", response_id="S01", criterion_id="*#1", override=1,
                              justification="old", reviewed=True)
    new = runner.Run(id="new", assessment_id="b1", config=runner.RunConfig(),
                     response_fingerprints={"S01": "fingerprint-of-the-new-text"},
                     rubric_copy={"versions": [{"id": "v1", "items": [{"key": "1", "text": "t"}]}]})
    new.cells["S01#1"] = Cell(instance_id="S01#1", response_id="S01", criterion_id="*#1")
    real = runner.last_full_run
    runner.last_full_run = lambda *_a, **_k: old
    try:
        assert runner.carry_over(new, bank) == {"kept": 0, "changed_item": 0}
    finally:
        runner.last_full_run = real
    assert new.cells["S01#1"].override is None and new.cells["S01#1"].previous is None
