"""Student messages (DESKTOP_PLAN.md, Phase 5): code writes every grade and the model only the
explanation; a changed grade without the instructor's words is marked "needs your note"; no
id, name, whole answer or specification reaches a message prompt; the message prompt has its
own, stable version; the export is saved through the window's dialogs; the web app and the
grading prompt are unchanged.

The model is the fake provider of test_desktop_providers. All data is made up.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.desktop import messages
from app.desktop.server import create_app
from app.grader import draft, grade, rubric, runner, store
from app.grader.aggregate import resolve
from app.grader.model import Assessment, Cell, Criterion, Problem, Response, Sample, text_fingerprint

from test_desktop_providers import ORIGIN, PORT, TOKEN, _is_message_request, desktop, fake, memory_keys  # noqa: F401
from test_desktop_review import _graded_bank

ANSWER_IDS = [f"S{i:02d}" for i in range(1, 14)]


def _message_requests(fake) -> list[dict]:
    return [r for r in fake.requests if r["method"] == "POST" and _is_message_request(r["body"] or {})]


def _write(client, rid: str, mode: str = "missing", timeout: float = 30) -> dict:
    res = client.post(f"/desktop/api/messages/{rid}/write", json={"mode": mode})
    assert res.status_code == 200, res.text
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = client.get(f"/desktop/api/messages/{rid}").json()
        if got["job"]["status"] != "running" and not got["writing"]:
            return got
        time.sleep(0.05)
    raise AssertionError("writing did not finish")


def _finals(client, rid: str) -> dict[str, int | None]:
    return {c["instance_id"]: c["final"] for c in client.get(f"/grader/api/runs/{rid}").json()["cells"]}


def _lines_match_grades(view: dict, finals: dict) -> None:
    """Each line of each message starts with the label and the grade code wrote for it."""
    for a in view["answers"]:
        lines = a["message"].split("\n")
        assert len(lines) == len(a["items"])
        for line, it in zip(lines, a["items"]):
            grade = finals[f"{a['response_id']}#{it['key']}"]
            assert it["grade"] == grade
            assert line.startswith(f"{it['label']} ({messages.status(grade)})")
            rest = line[len(f"{it['label']} ({messages.status(grade)})"):]
            assert not re.search(r"\b(not )?earned\b|credit|points", rest, re.I), line


# --- the grade is code's ----------------------------------------------------------------------

def test_messages_are_written_and_code_writes_every_grade(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    settings = desktop.get("/desktop/api/settings").json()["messages"]
    # The default: the grading model, at low effort.
    assert settings["provider_id"] == "" and settings["model"] == "" and settings["effort"] == "low"
    assert settings["resolved_model"] == "@aoai-general/gpt-4.1" and settings["blocked"] is None

    est = desktop.post(f"/desktop/api/messages/{rid}/estimate", json={"mode": "missing"}).json()
    assert est["answers"] == 13 and est["calls"] == 12 and est["new"] == 12 and est["cached"] == 0
    assert est["items"] == 24 and est["input_tokens"] > 0 and est["model"] == "@aoai-general/gpt-4.1"

    before = desktop.get(f"/desktop/api/messages/{rid}").json()
    assert before["written"] == 1 and before["needs_note"] == 0        # only the NA answer, by code
    with desktop:
        view = _write(desktop, rid)
    job = view["job"]
    assert job["status"] == "done" and job["calls"] == 12 and job["done"] == 12 and job["failed"] == 0
    assert job["prompt_version"] == messages.PROMPT_VERSION and job["effort"] == "low"
    assert view["total"] == 13 and view["written"] == 13 and view["needs_note"] == 0 and view["opened"] == 0
    _lines_match_grades(view, _finals(desktop, rid))
    na = next(a for a in view["answers"] if a["no_answer"])
    assert na["message"] == "Item 1 (not earned): No answer was submitted.\nItem 2 (not earned): No answer was submitted."
    some = next(a for a in view["answers"] if not a["no_answer"])
    assert some["items"][0]["source"] == "ai" and some["items"][0]["text"].startswith("Your answer")
    reqs = _message_requests(fake)
    # Made-up answers repeat, so some prompts are the same: the cache answers those.
    assert len(reqs) + job["cached"] == 12 and len(reqs) >= 2
    # gpt-4.1 takes no reasoning effort; requests carry the "do not track" header.
    assert all("reasoning_effort" not in r["body"] and r["headers"]["x-portkey-debug"] == "false" for r in reqs)

    # Opened: counted.
    desktop.post(f"/desktop/api/messages/{rid}/opened", json={"response_id": some["response_id"]})
    assert desktop.get(f"/desktop/api/messages/{rid}").json()["opened"] == 1
    # Writing everything again costs nothing: every call is cached.
    est = desktop.post(f"/desktop/api/messages/{rid}/estimate", json={"mode": "all"}).json()
    assert est["calls"] == 12 and est["cached"] == 12 and est["new"] == 0
    assert desktop.post(f"/desktop/api/messages/{rid}/estimate", json={"mode": "missing"}).json()["calls"] == 0
    # The messages are kept on the run, and survive a restart.
    runner._RUNS.clear()
    again = desktop.get(f"/desktop/api/messages/{rid}").json()
    assert [a["message"] for a in again["answers"]] == [a["message"] for a in view["answers"]]
    assert again["opened"] == 1


def test_a_message_never_states_a_grade_code_did_not_write(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    # A message model that talks about grades, and gets them wrong.
    res = desktop.put("/desktop/api/settings/messages", json={"provider_id": "orion", "model": "@aoai-general/gradetalk",
                                                              "effort": "low"})
    assert res.status_code == 200 and res.json()["messages"]["resolved_model"] == "@aoai-general/gradetalk"
    with desktop:
        view = _write(desktop, rid)
    assert view["job"]["status"] == "done" and view["job"]["model"] == "@aoai-general/gradetalk"
    _lines_match_grades(view, _finals(desktop, rid))
    for a in view["answers"]:
        assert "full credit" not in a["message"] and "lose points" not in a["message"]
        for it in a["items"]:
            if not a["no_answer"]:
                assert it["dropped"] == 1 and it["text"].startswith("Your answer") and not it["needs_note"]


def test_grade_free_keeps_physics_words():
    assert messages.grade_free("You earned this item. Your answer names gravity.") == ("Your answer names gravity.", 1)
    assert messages.grade_free("No credit: the speed is missing.") == ("", 1)
    assert messages.grade_free("This gets 1/2 points.")[1] == 1
    assert messages.grade_free("You lost a point here. Fine.") == ("Fine.", 1)
    for fine in ("At some points along the path the speed grows.", "The gradient of the potential is the force.",
                 "At no point does the ball stop.", "You learned the right law.", "Your work is correct."):
        assert messages.grade_free(fine) == (fine, 0)
    assert messages.grade_free("Line one.\nLine   two.") == ("Line one. Line two.", 0)


def test_a_model_that_skips_an_item_leaves_a_note(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    desktop.put("/desktop/api/settings/messages", json={"provider_id": "", "model": "@aoai-general/silent", "effort": "low"})
    with desktop:
        view = _write(desktop, rid)
    answered = [a for a in view["answers"] if not a["no_answer"]]
    assert view["needs_note"] == len(answered) == 12
    assert all(a["items"][-1]["needs_note"] == messages.NOTHING_WRITTEN for a in answered)


# --- needs your note ------------------------------------------------------------------------

def test_a_changed_grade_without_a_justification_is_marked(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    finals = _finals(desktop, rid)
    a_id, b_id, c_id = "S01", "S02", "S04"
    # A: item 1 changed, no words. B: item 1 changed, with the instructor's words.
    desktop.post(f"/grader/api/runs/{rid}/decide", json={"response_id": a_id, "grades": {"1": 1 - finals[f"{a_id}#1"]}})
    desktop.post(f"/grader/api/runs/{rid}/decide", json={"response_id": b_id, "grades": {"1": 1 - finals[f"{b_id}#1"]},
                                                        "justifications": {"1": "Your answer names the cause after all."}})
    before = desktop.get(f"/desktop/api/messages/{rid}").json()
    a_before = next(a for a in before["answers"] if a["response_id"] == a_id)
    assert a_before["items"][0]["needs_note"] == messages.CHANGED and a_before["needs_note"]
    with desktop:
        view = _write(desktop, rid)
    by_id = {a["response_id"]: a for a in view["answers"]}
    a, b = by_id[a_id], by_id[b_id]
    assert a["items"][0]["needs_note"] == messages.CHANGED and a["items"][0]["text"] == ""
    assert a["message"].split("\n")[0] == f"Item 1 ({messages.status(1 - finals[f'{a_id}#1'])})."
    assert a["items"][1]["text"] and not a["items"][1]["needs_note"]
    assert b["items"][0]["text"] and not b["items"][0]["needs_note"]
    assert view["needs_note"] == 1
    # The model was told the instructor's words for B, and nothing about A's changed item.
    prompts = [r["body"]["messages"][1]["content"] for r in _message_requests(fake)]
    b_prompt = next(p for p in prompts if "Your answer names the cause after all." in p)
    assert "Why (the instructor): Your answer names the cause after all." in b_prompt
    assert sum('<item number="1">' not in p for p in prompts) == 1          # A's call has item 2 only
    _lines_match_grades(view, _finals(desktop, rid))

    # A grade changed after its message was written: marked, and written again on request.
    desktop.post(f"/grader/api/runs/{rid}/decide", json={"response_id": c_id, "grades": {"2": 1 - finals[f"{c_id}#2"]},
                                                        "justifications": {"2": "It says the speed grows steadily."}})
    c = next(x for x in desktop.get(f"/desktop/api/messages/{rid}").json()["answers"] if x["response_id"] == c_id)
    assert c["items"][1]["needs_note"] == messages.STALE
    # The AI's words for the old grade are set aside: they would argue for it.
    assert c["items"][1]["text"] == "" and c["message"].split("\n")[1] == f"Item 2 ({messages.status(1 - finals[f'{c_id}#2'])})."
    # Changed after writing without the instructor's words: "changed" wins over "stale".
    d_id = "S05"
    desktop.post(f"/grader/api/runs/{rid}/decide", json={"response_id": d_id, "grades": {"1": 1 - finals[f"{d_id}#1"]}})
    d = next(x for x in desktop.get(f"/desktop/api/messages/{rid}").json()["answers"] if x["response_id"] == d_id)
    assert d["items"][0]["needs_note"] == messages.CHANGED and d["items"][0]["text"] == ""
    desktop.post(f"/grader/api/runs/{rid}/decide", json={"response_id": d_id, "grades": {"1": None}})   # undo
    # The instructor's own words win, and are never written over.
    res = desktop.put(f"/desktop/api/messages/{rid}/answer", json={"response_id": a_id, "texts": {"1": "  I read it\nagain. "}})
    assert res.status_code == 200
    with desktop:
        view = _write(desktop, rid)
    by_id = {x["response_id"]: x for x in view["answers"]}
    assert by_id[a_id]["items"][0] == {**by_id[a_id]["items"][0], "text": "I read it again.", "source": "you", "needs_note": ""}
    assert by_id[a_id]["edited"] and by_id[a_id]["opened"]
    assert not by_id[c_id]["items"][1]["needs_note"] and view["needs_note"] == 0
    assert view["job"]["calls"] == 1                                         # only C was written again
    with desktop:
        view = _write(desktop, rid, mode="all")
    assert next(x for x in view["answers"] if x["response_id"] == a_id)["items"][0]["text"] == "I read it again."


# --- what reaches a message prompt -----------------------------------------------------------

def test_no_ids_names_or_whole_answers_reach_a_message_prompt(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    with desktop:
        _write(desktop, rid)
    bank = desktop.get(f"/grader/api/assessments/{aid}").json()
    for r in _message_requests(fake):
        text = str(r["body"])
        for ident in ANSWER_IDS + [rid, aid]:
            assert not re.search(rf"\b{ident}\b", text), ident
        for problem in bank["problems"]:
            assert problem["text"] not in text                       # not the problem either
        assert "Gravity pulls it down steadily." not in text          # quotes only, never the whole answer
        assert "Made-up comparison." in text                          # the AI's reason, as justification


def _bank_with_secrets() -> tuple[Assessment, runner.Run]:
    """A made-up bank whose rubric item has a specification, an answer with ids that a model's
    reason repeats, and a quote that is not in the answer."""
    answer = "[STUDENT] says gravity pulls the ball down, so it speeds up."
    bank = Assessment(
        id="b1", name="Made up", source="csv", kind="bank",
        problems=[Problem(id="v1", text="SECRET PROBLEM TEXT: why does it speed up?")],
        criteria=[Criterion(id="*#1", problem_id="", key="1", label="Item 1", text="Names gravity as the cause",
                            specifications=["SECRET-SPEC: weight also counts"])],
        responses=[Response(id="S777", problem_id="v1", text=answer, external_id="ext-99887")],
    )
    cell = Cell(instance_id="S777#1", response_id="S777", criterion_id="*#1", samples=[
        Sample(verdict=1, comparison="Response S777 (ext-99887) names gravity.",
               evidence=["gravity pulls the ball down", "words never written"])])
    resolve(cell)
    run = runner.Run(id="r1", assessment_id="b1", config=runner.RunConfig(), cells={"S777#1": cell},
                     rubric_copy=rubric.rubric_copy(bank), response_fingerprints={"S777": text_fingerprint(answer)})
    return bank, run


def test_a_message_prompt_holds_the_statement_grade_reason_and_found_quotes_only():
    bank, run = _bank_with_secrets()
    [answer] = messages.answers_of(run, bank)
    msgs = messages.build_messages(answer.items)
    prompt = "\n".join(text for _, text in msgs)
    assert "Statement: Names gravity as the cause" in prompt and "Result: met" in prompt
    assert '- "gravity pulls the ball down"' in prompt
    for secret in ("S777", "ext-99887", "SECRET-SPEC", "SECRET PROBLEM TEXT", "words never written", bank.responses[0].text):
        assert secret not in prompt, secret
    assert "Why (the grader): Response [STUDENT] ([STUDENT]) names gravity." in prompt


def test_the_message_prompt_version_is_separate_and_stable():
    assert grade.PROMPT_VERSION == "21999e7c82"                       # the grading prompt is untouched
    assert messages.PROMPT_VERSION == "a32fbdf8e8"
    assert messages.PROMPT_VERSION != grade.PROMPT_VERSION


def test_writing_stops_after_repeated_failures(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    desktop.put("/desktop/api/settings/messages", json={"provider_id": "orion", "model": "@capped/gpt-5.4-mini", "effort": "low"})
    with desktop:
        view = _write(desktop, rid)
    assert view["job"]["status"] == "error" and view["job"]["stop_kind"] == "usage_limit"
    assert len(_message_requests(fake)) < 12


def test_messages_wait_for_a_full_run(desktop, fake, memory_keys):
    aid, rid = _graded_bank(desktop, fake)
    heads = desktop.get(f"/grader/api/runs?assessment_id={aid}").json()
    sample_id = next(h["id"] for h in heads if h["config"]["kind"] == "sample")
    assert desktop.get(f"/desktop/api/messages/{sample_id}").status_code == 409
    assert desktop.get("/desktop/api/messages/nope").status_code == 404
    # No message model without a provider.
    desktop.delete("/desktop/api/providers/orion")
    res = desktop.post(f"/desktop/api/messages/{rid}/write", json={"mode": "missing"})
    assert res.status_code == 409 and "No model provider" in res.json()["detail"]["message"]


# --- export through the window's dialogs ------------------------------------------------------

@pytest.fixture
def switches(monkeypatch, tmp_path):
    """create_app sets the grader's process switches (no drafting, the desktop's model host,
    sample first): put them back afterwards, as the desktop fixture does."""
    monkeypatch.setenv("GRADER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(draft, "DRAFTING_OFF", None)
    monkeypatch.setattr(runner, "MODEL_HOST", None)
    monkeypatch.setattr(runner, "SAMPLE_FIRST", None)
    store.reset_for_tests()
    yield
    store.reset_for_tests()


class FakeFiles:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.opened: Path | None = None
        self.save_to: Path | None = None
        self.asked: list[tuple[str, str]] = []

    def open_csv(self):
        return str(self.opened) if self.opened else None

    def save_csv(self, folder: str, name: str):
        self.asked.append((folder, name))
        return str(self.save_to) if self.save_to else None


def test_export_files_go_through_the_window_dialogs(tmp_path, switches):
    files = FakeFiles(tmp_path)
    app = create_app(TOKEN, PORT, None, mode="window", settings_folder=tmp_path, files=files)
    client = TestClient(app, base_url=ORIGIN, headers={"X-Grader-Token": TOKEN})
    exports = tmp_path / "exports"
    exports.mkdir()
    original = exports / "Quiz 3.csv"
    original.write_bytes("\ufeffID,ItemID,Explanation\nx1,v1,Café\n".encode("utf-8"))

    assert client.post("/desktop/api/export/choose").json() == {"cancelled": True}
    files.opened = original
    got = client.post("/desktop/api/export/choose").json()
    assert got == {"cancelled": False, "name": "Quiz 3.csv", "folder": str(exports), "text": "ID,ItemID,Explanation\nx1,v1,Café\n"}

    body = {"filename": "Quiz 3_ai.csv", "folder": str(exports), "text": "ID,feedback\nx1,\"Item 1 (earned): Café.\"\n"}
    assert client.post("/desktop/api/export/save", json=body).json() == {"cancelled": True}
    assert files.asked == [(str(exports), "Quiz 3_ai.csv")]
    files.save_to = exports / "Quiz 3_ai.csv"
    saved = client.post("/desktop/api/export/save", json={**body, "details": "a,b\n1,2\n"}).json()
    assert saved["path"] == str(files.save_to) and saved["details"] == str(exports / "Quiz 3_ai_details.csv")
    assert files.save_to.read_bytes() == b"\xef\xbb\xbf" + body["text"].encode("utf-8")    # a BOM for Excel
    assert (exports / "Quiz 3_ai_details.csv").read_text(encoding="utf-8-sig") == "a,b\n1,2\n"
    assert original.read_bytes().startswith("\ufeffID,ItemID".encode("utf-8"))             # never changed
    # A name from the page is only a suggestion: no folder parts, always .csv.
    client.post("/desktop/api/export/save", json={**body, "filename": "..\\..\\evil.txt", "folder": "C:/nope/none"})
    assert files.asked[-1] == ("", "evil.txt.csv")
    # Nothing of the export is kept in the data folder.
    assert not any(p.is_file() and b"x1" in p.read_bytes() for p in (tmp_path / "data").rglob("*"))


def test_a_file_open_in_excel_is_said_in_words(tmp_path, monkeypatch, switches):
    files = FakeFiles(tmp_path)
    files.save_to = tmp_path / "locked.csv"
    app = create_app(TOKEN, PORT, None, mode="window", settings_folder=tmp_path, files=files)
    client = TestClient(app, base_url=ORIGIN, headers={"X-Grader-Token": TOKEN})

    def locked(*_a, **_k):
        raise PermissionError("in use")

    monkeypatch.setattr("app.desktop.routes._write_text", locked)
    res = client.post("/desktop/api/export/save", json={"filename": "a.csv", "text": "x\n"})
    assert res.status_code == 409 and "open in Excel" in res.json()["detail"]["message"]


def test_no_window_no_dialogs(tmp_path, switches):
    app = create_app(TOKEN, PORT, None, mode="browser", settings_folder=tmp_path)
    client = TestClient(app, base_url=ORIGIN, headers={"X-Grader-Token": TOKEN})
    assert client.post("/desktop/api/export/choose").status_code == 409
    assert client.post("/desktop/api/export/save", json={"filename": "a.csv", "text": "x"}).status_code == 409


# --- the web app and batch ------------------------------------------------------------------

def test_the_web_app_has_no_messages_and_runs_list_without_them(desktop, fake, memory_keys):
    from fastapi import FastAPI

    from app.grader.api import router

    web = FastAPI()
    web.include_router(router)
    client = TestClient(web)
    assert client.get("/desktop/api/messages/x").status_code == 404
    assert client.post("/desktop/api/export/save", json={}).status_code == 404

    aid, rid = _graded_bank(desktop, fake)
    with desktop:
        _write(desktop, rid)
    heads = desktop.get(f"/grader/api/runs?assessment_id={aid}").json()
    assert all("messages" not in h for h in heads)
    assert "messages" not in desktop.get(f"/grader/api/runs/{rid}").json()
    runner._RUNS.clear()
    assert "messages" not in store.run_header(rid)
    assert runner.get_run(rid).messages["answers"]                    # still on the run itself
