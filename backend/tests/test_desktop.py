"""The desktop grader's shell (app.desktop; DESKTOP_PLAN.md, Phase 1): the lock, which
routes it serves, where its data goes, that it never reads .env, one copy at a time, and
the server as the launcher runs it. No window is opened here; the built app checks its
window itself (python -m app.desktop --smoke-test)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.desktop.instance import Instance, Taken, running
from app.desktop.launcher import Served, bind_local, local_request
from app.desktop import keys
from app.desktop.routes import NO_PROVIDER
from app.desktop.server import CSP, DRAFTING_OFF, create_app
from app.grader import draft, runner, store

BACKEND = Path(__file__).resolve().parents[1]
PORT = 54321
TOKEN = "launch-token-for-tests"
ORIGIN = f"http://127.0.0.1:{PORT}"

PROBLEM_INFO = (
    "problem_id,problem_text,rubric_item,weight\n"
    "v1,A ball is dropped from rest. Why does it speed up?,Names gravity as the cause,1\n"
)
RESPONSES = "student_id,problem_id,response_text\nS001,v1,Gravity pulls it down.\n"


@pytest.fixture
def grader_state(tmp_path, monkeypatch):
    """A temporary data folder, and the grader's switches put back afterwards (the
    desktop app switches drafting and grading off in this process)."""
    monkeypatch.setenv("GRADER_DATA_DIR", str(tmp_path / "data"))
    store.reset_for_tests()
    runner._RUNS.clear()
    monkeypatch.setattr(draft, "DRAFTING_OFF", None)
    monkeypatch.setattr(runner, "MODEL_HOST", None)
    monkeypatch.setattr(runner, "SAMPLE_FIRST", None)
    keys.use(keys.MemoryKeys())     # never the real Credential Manager
    yield tmp_path
    keys.use(None)
    store.reset_for_tests()
    runner._RUNS.clear()


def _ui(tmp_path: Path) -> Path:
    ui = tmp_path / "ui"
    (ui / "assets").mkdir(parents=True)
    (ui / "desktop.html").write_text("<!doctype html><title>Rubric Grader</title>", encoding="utf-8")
    (ui / "assets" / "app.js").write_text("console.log('grader')", encoding="utf-8")
    return ui


@pytest.fixture
def window(grader_state):
    """The desktop app, and a client that behaves like the grader's window."""
    app = create_app(TOKEN, PORT, _ui(grader_state), mode="window", data_folder=str(grader_state))
    return TestClient(app, base_url=ORIGIN, headers={"X-Grader-Token": TOKEN})


def _detail(res) -> str:
    return res.json()["detail"]["message"]


# --- the lock ------------------------------------------------------------------------

def test_the_api_needs_the_launch_token(window):
    stranger = TestClient(window.app, base_url=ORIGIN)
    res = stranger.get("/grader/api/health")
    assert res.status_code == 401
    assert "grader's window" in _detail(res)
    assert stranger.get("/grader/api/health", headers={"X-Grader-Token": "wrong"}).status_code == 401
    assert stranger.get("/desktop/api/info").status_code == 401
    assert stranger.post("/grader/api/assessments/problem-info", json={"csv": PROBLEM_INFO}).status_code == 401
    assert window.get("/grader/api/health").status_code == 200


def test_another_host_is_refused(window):
    for host in ("evil.example", f"evil.example:{PORT}", "127.0.0.1:9999", f"192.168.0.2:{PORT}"):
        res = window.get("/grader/api/health", headers={"Host": host})
        assert res.status_code == 403, host
        assert "not the grader's" in _detail(res)
    assert window.get("/grader/api/health", headers={"Host": f"localhost:{PORT}"}).status_code == 200


def test_another_origin_is_refused(window):
    for origin in ("https://evil.example", "null", f"http://127.0.0.1:{PORT + 1}"):
        res = window.get("/grader/api/health", headers={"Origin": origin})
        assert res.status_code == 403, origin
    assert window.get("/grader/api/health", headers={"Origin": ORIGIN}).status_code == 200


def test_the_page_needs_no_token_and_says_where_it_may_connect(window):
    stranger = TestClient(window.app, base_url=ORIGIN)
    page = stranger.get("/")
    assert page.status_code == 200
    assert "Rubric Grader" in page.text
    assert page.headers["content-security-policy"] == CSP
    assert "connect-src 'self'" in CSP and "frame-ancestors 'none'" in CSP
    assert page.headers["x-content-type-options"] == "nosniff"
    assert stranger.get("/assets/app.js").status_code == 200
    # Anything that is not the page or its files needs the token, even a path no route has.
    assert stranger.get("/anything-else").status_code == 401
    api = window.get("/grader/api/health")
    assert api.headers["cache-control"] == "no-store"
    assert api.headers["content-security-policy"] == CSP


def test_only_the_graders_and_the_desktops_routes(window):
    # FastAPI does not list an included router's paths in app.routes, so they are called.
    for there in ("/grader/api/health", "/grader/api/assessments", "/desktop/api/info"):
        assert window.get(there).status_code == 200, there
    for gone in ("/agent", "/agent/health", "/mermaid", "/config", "/health", "/docs", "/redoc",
                 "/openapi.json", "/thread/x/status"):
        assert window.get(gone).status_code == 404, gone
    assert window.post("/agent", json={}).status_code in (404, 405)


def test_a_page_that_is_not_built_says_so(grader_state):
    app = create_app(TOKEN, PORT, grader_state / "missing", mode="window")
    page = TestClient(app, base_url=ORIGIN).get("/")
    assert page.status_code == 200
    assert "not built yet" in page.text


# --- what the grader may do here ------------------------------------------------------------

def test_grading_waits_for_a_model_provider(window):
    health = window.get("/grader/api/health").json()
    assert health["grading_off"] == NO_PROVIDER and health["model"] == ""
    assert health["drafting"] is False and health["draft_model"] == ""
    assert health["profile"]  # whatever LLM_PROFILE says; the launcher sets "desktop"
    bank = window.post("/grader/api/assessments/problem-info",
                       json={"name": "Falling ball", "csv": PROBLEM_INFO, "responses_csv": RESPONSES}).json()
    assert window.post(f"/grader/api/assessments/{bank['id']}/rubric/approve").status_code == 200
    attached = window.post(f"/grader/api/assessments/{bank['id']}/responses", json={"use_held": True})
    assert attached.status_code == 200 and len(attached.json()["responses"]) == 1
    res = window.post("/grader/api/runs", json={"assessment_id": bank["id"]})
    assert res.status_code == 409
    assert _detail(res) == NO_PROVIDER
    assert window.get(f"/grader/api/runs?assessment_id={bank['id']}").json() == []


def test_drafting_is_off(window):
    res = window.post("/grader/api/assessments/material", json={"name": "x", "material": "Problem: a ball."})
    assert res.status_code == 409 and _detail(res) == DRAFTING_OFF
    assert window.get("/grader/api/assessments").json() == []     # nothing was saved
    bank = window.post("/grader/api/assessments/problem-info", json={"name": "Falling ball", "csv": PROBLEM_INFO}).json()
    ai = bank["ai"]
    assert ai["shared"] is True     # still says how the rubric is shaped
    assert not any(ai[k] for k in ("own_wording", "example", "from_example", "carry_over", "elaborate",
                                   "from_text", "from_material"))
    res = window.post(f"/grader/api/assessments/{bank['id']}/drafts", json={"mode": "elaborate"})
    assert res.status_code == 409 and _detail(res) == DRAFTING_OFF
    res = window.put(f"/grader/api/assessments/{bank['id']}/ai-fill", json={"on": True})
    assert res.status_code == 409 and _detail(res) == DRAFTING_OFF
    assert window.put(f"/grader/api/assessments/{bank['id']}/ai-fill", json={"on": False}).status_code == 200


def test_the_web_app_keeps_drafting_and_grading():
    """The switches are off only where the desktop app turns them on."""
    from fastapi import FastAPI

    from app.grader.api import router

    assert draft.DRAFTING_OFF is None and runner.MODEL_HOST is None
    web = FastAPI()
    web.include_router(router)
    health = TestClient(web).get("/grader/api/health").json()
    assert health["drafting"] is True and health["grading_off"] is None


def test_data_goes_to_the_data_folder_only(window, grader_state):
    default = BACKEND / "app" / "data" / "grader"
    before = sorted(default.rglob("*")) if default.exists() else []
    bank = window.post("/grader/api/assessments/problem-info", json={"name": "Falling ball", "csv": PROBLEM_INFO}).json()
    assert (grader_state / "data" / "assessments" / f"{bank['id']}.json").is_file()
    after = sorted(default.rglob("*")) if default.exists() else []
    assert after == before


# --- the desktop's own routes ------------------------------------------------------------------

def test_quit_and_show(grader_state):
    calls: list[str] = []
    for mode, can_quit in (("browser", True), ("window", False)):
        app = create_app(TOKEN, PORT, None, mode=mode, data_folder="D:/data",
                         on_show=lambda: calls.append("show"), on_quit=lambda: calls.append("quit"))
        client = TestClient(app, base_url=ORIGIN, headers={"X-Grader-Token": TOKEN})
        info = client.get("/desktop/api/info").json()
        assert info["mode"] == mode and info["can_quit"] is can_quit and info["data_folder"] == "D:/data"
        assert client.post("/desktop/api/quit").json() == {"quitting": can_quit}
        assert client.post("/desktop/api/show").json() == {"shown": True}
    assert calls == ["quit", "show", "show"]   # quit only in the browser, where there is no window


# --- the process: .env, keys, one copy at a time, the server in its thread -------------------------

_PREPARED = textwrap.dedent("""
    import os, sys
    import dotenv
    calls = []
    dotenv.load_dotenv = lambda *args, **kwargs: calls.append(args) or True
    if sys.argv[2] == "desktop":
        from app.desktop.home import prepare
        prepare(sys.argv[1])
    from app.desktop.server import create_app
    create_app("token", 1, None)        # imports the grader, and with it app.config
    import app.config
    print(len(calls), os.getenv("GRADER_DESKTOP"), os.getenv("LLM_PROFILE"),
          "SOME_API_KEY" in os.environ, os.getenv("GRADER_DATA_DIR") == os.path.join(sys.argv[1], "data"))
""")


@pytest.mark.parametrize("how, expected", [
    ("desktop", ["0", "1", "desktop", "False", "True"]),
    ("web", ["1", "None"]),
])
def test_the_desktop_never_reads_dotenv(tmp_path, how, expected):
    env = {k: v for k, v in os.environ.items() if k not in ("GRADER_DESKTOP", "GRADER_DATA_DIR")}
    env.update(SOME_API_KEY="sk-must-not-be-seen", PYTHONPATH=str(BACKEND))
    done = subprocess.run([sys.executable, "-c", _PREPARED, str(tmp_path), how], cwd=BACKEND, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split()[:len(expected)] == expected
    if how == "desktop":
        assert {p.name for p in tmp_path.iterdir()} >= {"data", "logs", "webview"}


def test_one_copy_at_a_time(tmp_path):
    first = Instance(tmp_path)
    first.acquire()
    first.publish(1234, "tok")
    assert running(tmp_path) == {"pid": os.getpid(), "port": 1234, "token": "tok"}
    second = Instance(tmp_path)
    with pytest.raises(Taken):
        second.acquire()
    first.release()
    assert running(tmp_path) is None
    second.acquire()        # free again once the first copy has stopped
    second.release()


def test_the_server_as_the_launcher_runs_it(grader_state):
    sock = bind_local()
    host, port = sock.getsockname()
    assert host == "127.0.0.1"
    served = Served(create_app("tok", port, None, mode="server"), sock)
    served.start()
    try:
        assert local_request(port, "/grader/api/health", None) == 401
        assert local_request(port, "/grader/api/health", "tok") == 200
        assert local_request(port, "/desktop/api/info", "tok") == 200
    finally:
        served.stop()
    with pytest.raises(OSError):
        local_request(port, "/grader/api/health", "tok")
