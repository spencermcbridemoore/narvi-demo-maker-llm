"""The desktop grader's providers (app.desktop; DESKTOP_PLAN.md, Phase 2): Settings, keys in
the credential store, the three-stage Test connection, grading with the chosen model, and a
run that stops after repeated failures of one kind.

No real provider is called. A fake provider server runs on this PC, one request style per
kind: Portkey (UCF Orion: Bearer or x-portkey-api-key, models named "@group/model", the "do
not track" header), Azure (/openai/deployments/<deployment>/chat/completions?api-version,
an api-key header) and OpenAI/vLLM (Bearer, plain model names). It checks each request's
shape and its strict json_schema, and answers with made-up verdicts or with the failures
real providers give: 401, 403 "Public access is disabled", 404, 412, 429. Every error it
returns repeats the key it was sent, so the tests can check that no key is ever kept.
Keys are fake and live in an in-memory key store.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.desktop import keys, providers
from app.desktop.launcher import KeepAwake
from app.desktop.routes import NO_MODEL, NO_PROVIDER
from app.desktop.server import create_app
from app.desktop.settings import Provider
from app.grader import draft, failures, grade, runner, store

PORT = 54322
TOKEN = "launch-token-for-tests"
ORIGIN = f"http://127.0.0.1:{PORT}"

GOOD_KEY = "fake-key-1234567890-abcdefghij-KLMNOP"
BAD_KEY = "fake-wrong-key-0987654321-zyxwvutsrq"
BUSY_KEY = "fake-busy-key-1111111111-aaaaaaaaaa"

ORION_MODELS = ["@aoai-general/gpt-5.4-mini", "@aoai-general/gpt-4.1", "@aif-general/Llama-3.3-70B-Instruct",
                "@private-group/gpt-5.4", "@capped/gpt-5.4-mini", "@aoai-general/gpt-5-flat"]
SCHEMA_FIELDS = {"comparison", "evidence", "verdict"}
MESSAGE_FIELDS = {"items"}            # the message model's reply (app.desktop.messages)

PROBLEM_INFO = (
    "problem_id,problem_text,rubric_item,weight\n"
    "v1,A ball is dropped from rest. Why does it speed up?,Names gravity as the cause,1\n"
)
RESPONSES = ("student_id,problem_id,response_text\n"
             "S001,v1,Gravity pulls it down.\nS002,v1,It just does.\nS003,v1,The Earth pulls on it.\n"
             "S004,v1,Gravity accelerates it.\nS005,v1,Because of weight.\n")


# --- the fake provider ----------------------------------------------------------------------

class Fake:
    def __init__(self):
        self.requests: list[dict] = []
        self.chat_calls = 0
        self.limit_after: int | None = None     # 412 for every chat call after this many
        self.busy_once: set[str] = set()        # models that answer 429 once
        self.lock = threading.Lock()
        self.server: ThreadingHTTPServer | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"


def _handler(fake: Fake):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):     # quiet
            pass

        def _send(self, status: int, body: dict, extra: dict | None = None):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _style(self, path: str) -> str:
            if path.startswith("/openai/"):
                return "azure"
            if path.startswith("/portkey/"):
                return "portkey"
            return "openai"

        def _key(self, style: str) -> str:
            if style == "azure":
                return self.headers.get("api-key", "")
            if style == "portkey" and self.headers.get("x-portkey-api-key"):
                return self.headers["x-portkey-api-key"]
            auth = self.headers.get("Authorization", "")
            return auth[7:] if auth.startswith("Bearer ") else ""

        def _record(self, style: str, body: dict | None):
            with fake.lock:
                fake.requests.append({"method": self.command, "path": self.path, "style": style,
                                      "headers": {k.lower(): v for k, v in self.headers.items()},
                                      "body": body})

        def do_GET(self):
            parts = urlsplit(self.path)
            style = self._style(parts.path)
            self._record(style, None)
            key = self._key(style)
            if key == BUSY_KEY:
                return self._send(429, {"error": {"message": f"Too many requests for key {key}"}})
            if key != GOOD_KEY:
                return self._send(401, {"error": {"message": f"Invalid API key provided: {key}", "code": "03"}})
            if style == "azure":
                if parts.path != "/openai/models" or "api-version" not in parse_qs(parts.query):
                    return self._send(404, {"error": {"message": "Resource not found"}})
                return self._send(200, {"data": [{"id": "gpt-4o"}, {"id": "gpt-5-mini"}]})
            if style == "portkey":
                if parts.path != "/portkey/v1/models":
                    return self._send(404, {"error": {"message": "Not found"}})
                return self._send(200, {"object": "list", "data": [{"id": m} for m in ORION_MODELS]})
            if parts.path != "/v1/models":
                return self._send(404, {"error": {"message": "Not found"}})
            return self._send(200, {"object": "list", "data": [{"id": "my-llama"}, {"id": "other"}]})

        def do_POST(self):
            parts = urlsplit(self.path)
            style = self._style(parts.path)
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            self._record(style, body)
            key = self._key(style)
            if key != GOOD_KEY:
                return self._send(401, {"error": {"message": f"Invalid API key provided: {key}", "code": "03"}})
            if style == "azure":
                found = re.fullmatch(r"/openai/deployments/([^/]+)/chat/completions", parts.path)
                if not found or "api-version" not in parse_qs(parts.query):
                    return self._send(404, {"error": {"message": "Resource not found"}})
                model = found.group(1)
                if model != "gpt-5-mini":
                    return self._send(404, {"error": {"code": "DeploymentNotFound",
                                                      "message": "The API deployment for this resource does not exist."}})
            else:
                want = "/portkey/v1/chat/completions" if style == "portkey" else "/v1/chat/completions"
                if parts.path != want:
                    return self._send(404, {"error": {"message": "Not found"}})
                model = body.get("model", "")
                if style == "portkey" and not re.fullmatch(r"@[\w-]+/.+", model):
                    return self._send(400, {"error": {"message": "Model must be named @group/model"}})
            problem = _shape_problem(body)
            if problem:
                return self._send(400, {"error": {"message": problem}})
            if "private" in model:
                return self._send(403, {"error": {"message": "Public access is disabled. Please configure "
                                                             f"private endpoint. (key {key})"}})
            if "capped" in model:
                return self._send(412, {"status": "failure", "message": f"API Key Usage Limit Exceeded ({key})",
                                        "code": "04"})
            if model == "nope" or model == "@aoai-general/nope":
                return self._send(404, {"error": {"message": f"Model {model} not found"}})
            if "flat" in model and "reasoning_effort" in body:
                return self._send(400, {"error": {"message": "Unsupported parameter: 'reasoning_effort' is "
                                                             "not supported with this model."}})
            with fake.lock:
                if model in fake.busy_once:
                    fake.busy_once.discard(model)
                    return self._send(429, {"error": {"message": "Rate limit"}}, {"retry-after-ms": "10"})
                fake.chat_calls += 1
                limited = fake.limit_after is not None and fake.chat_calls > fake.limit_after
            if limited:
                return self._send(412, {"status": "failure", "message": "API Key Usage Limit Exceeded", "code": "04"})
            user = next(m["content"] for m in body["messages"] if m["role"] == "user")
            if _is_message_request(body):
                return self._send(200, {
                    "id": "chatcmpl-fake", "object": "chat.completion", "created": int(time.time()), "model": model,
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": json.dumps(_message_reply(model, user))}}],
                    "usage": {"prompt_tokens": 150, "completion_tokens": 40, "total_tokens": 190},
                })
            answer = user.split("<response>")[-1].split("</response>")[0].strip() if "<response>" in user else ""
            credit = "gravity" in answer.lower() or "earth" in answer.lower()
            evidence = [answer[:20]] if answer else []
            if "split" in model:            # a model that is unsure: every third vote disagrees
                with fake.lock:
                    credit = credit != (fake.chat_calls % 3 == 0)
            if "misquote" in model:         # a model that quotes words the answer does not contain
                evidence = ["words the student never wrote"]
            verdict = {"comparison": "Made-up comparison.", "evidence": evidence,
                       "verdict": "credit" if credit else "no_credit"}
            return self._send(200, {
                "id": "chatcmpl-fake", "object": "chat.completion", "created": int(time.time()), "model": model,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": json.dumps(verdict)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            })

    return Handler


def _is_message_request(body: dict) -> bool:
    schema = ((body.get("response_format") or {}).get("json_schema") or {}).get("schema") or {}
    return set(schema.get("properties", {})) == MESSAGE_FIELDS


def _message_reply(model: str, user: str) -> dict:
    """Made-up explanations for a message request, one per item it names. Models named
    "gradetalk" state a grade (the opposite of the result, too); "silent" ones skip the
    last item."""
    items = re.findall(r'<item number="([^"]+)">(.*?)</item>', user, re.S)
    out = []
    for key, block in items:
        met = "Result: met" in block
        text = "Your answer shows this clearly." if met else "Your answer does not show this yet."
        if "gradetalk" in model:
            text = ("You earned full credit for this item. " if not met else "You lose points here. ") + text
        out.append({"item": key, "explanation": text})
    if "silent" in model and out:
        out.pop()
    return {"items": out}


def _shape_problem(body: dict) -> str | None:
    """What is wrong with a grading or message request, or None: the grader's messages, and
    strict json_schema output with exactly the verdict's (or the message reply's) fields."""
    roles = [m.get("role") for m in body.get("messages", [])]
    if roles != ["system", "user"]:
        return f"unexpected messages {roles}"
    fmt = body.get("response_format") or {}
    if fmt.get("type") != "json_schema":
        return "response_format must be json_schema"
    js = fmt.get("json_schema") or {}
    schema = js.get("schema") or {}
    if js.get("strict") is not True:
        return "json_schema must be strict"
    fields = MESSAGE_FIELDS if _is_message_request(body) else SCHEMA_FIELDS
    if set(schema.get("properties", {})) != fields or set(schema.get("required", [])) != fields:
        return "schema fields"
    if schema.get("additionalProperties") is not False:
        return "schema must not allow other fields"
    if fields is MESSAGE_FIELDS:
        item = schema["properties"]["items"].get("items") or {}
        if "$ref" in item:
            item = (schema.get("$defs") or {}).get(item["$ref"].rsplit("/", 1)[-1], {})
        if set(item.get("required", [])) != {"item", "explanation"} or item.get("additionalProperties") is not False:
            return "message items must be strict"
    return None


@pytest.fixture
def fake(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    f = Fake()
    f.server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(f))
    thread = threading.Thread(target=f.server.serve_forever, daemon=True)
    thread.start()
    yield f
    f.server.shutdown()
    f.server.server_close()


@pytest.fixture
def memory_keys():
    store_ = keys.MemoryKeys()
    keys.use(store_)
    yield store_
    keys.use(None)
    keys._seen.clear()


@pytest.fixture
def desktop(tmp_path, monkeypatch, memory_keys):
    """The desktop app with a temporary data folder, and a client like its window that
    keeps every reply, so a test can check that none of them holds a key."""
    monkeypatch.setenv("GRADER_DATA_DIR", str(tmp_path / "data"))
    store.reset_for_tests()
    runner._RUNS.clear()
    monkeypatch.setattr(draft, "DRAFTING_OFF", None)
    monkeypatch.setattr(runner, "MODEL_HOST", None)
    monkeypatch.setattr(runner, "SAMPLE_FIRST", None)
    app = create_app(TOKEN, PORT, None, mode="server", data_folder=str(tmp_path), settings_folder=tmp_path)
    client = TestClient(app, base_url=ORIGIN, headers={"X-Grader-Token": TOKEN})
    replies: list[str] = []
    original = client.request

    def request(*args, **kwargs):
        res = original(*args, **kwargs)
        replies.append(res.text)
        return res

    client.request = request
    client.replies = replies
    client.root = tmp_path
    yield client
    store.reset_for_tests()
    runner._RUNS.clear()


@pytest.fixture
def full_runs(desktop, monkeypatch):
    """Grading everything without a sample round first (the desktop asks for one: Phase 3)."""
    monkeypatch.setattr(runner, "SAMPLE_FIRST", None)


def orion(fake: Fake) -> Provider:
    return Provider(id="orion", kind="orion", address=f"{fake.base}/portkey/v1")


def _no_key_anywhere(root: Path, *more: str) -> None:
    for path in root.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            for key in (GOOD_KEY, BAD_KEY, BUSY_KEY):
                assert key.encode() not in data, f"a key in {path}"
                assert key[:8].encode() not in data or key[:8] in ("fake-key",), path
    for text in more:
        for key in (GOOD_KEY, BAD_KEY, BUSY_KEY):
            assert key not in text


async def _test(provider: Provider, key: str | None, model: str = ""):
    return await providers.test_connection(provider, key, model)


def run(coro):
    import asyncio

    return asyncio.run(coro)


# --- Test connection, one request style at a time --------------------------------------------

def test_orion_test_connection_lists_models_and_grades(fake, memory_keys):
    result = run(_test(orion(fake), GOOD_KEY))
    out = result.as_dict()
    assert out["ok"], out["stages"]
    assert [s["name"] for s in out["stages"]] == ["reach", "key", "grade"]
    assert out["models"] == sorted(ORION_MODELS)
    assert out["groups"]["@aoai-general"] == 3 and "6 models in 4 groups" in out["stages"][1]["message"]
    assert out["model"] == providers.ORION_DEFAULT_MODEL and out["reasoning"] is True
    assert out["verdict"] == "credit"
    listing, chat = fake.requests
    for req in (listing, chat):
        assert req["headers"]["x-portkey-debug"] == "false"          # Portkey's "do not track"
        assert req["headers"]["user-agent"] == providers.USER_AGENT  # generic, the same for everyone
        assert req["headers"]["authorization"] == f"Bearer {GOOD_KEY}"
    assert listing["path"] == "/portkey/v1/models"
    assert chat["body"]["model"] == providers.ORION_DEFAULT_MODEL
    assert chat["body"]["reasoning_effort"] == "minimal"
    assert "temperature" not in chat["body"]


def test_azure_test_connection(fake, memory_keys):
    p = Provider(id="azure", kind="azure", address=fake.base, api_version="2024-10-21", deployments=["gpt-5-mini"])
    out = run(_test(p, GOOD_KEY)).as_dict()
    assert out["ok"], out["stages"]
    assert out["models"] == ["gpt-5-mini"] and "does not list deployments" in out["stages"][1]["message"]
    listing, chat = fake.requests
    assert listing["path"] == "/openai/models?api-version=2024-10-21"
    assert chat["path"] == "/openai/deployments/gpt-5-mini/chat/completions?api-version=2024-10-21"
    for req in (listing, chat):
        assert req["headers"]["api-key"] == GOOD_KEY and "authorization" not in req["headers"]
        assert req["headers"]["user-agent"] == providers.USER_AGENT
        assert "x-portkey-debug" not in req["headers"]
    # An unknown deployment, said plainly.
    out = run(_test(p, GOOD_KEY, "gpt-9")).as_dict()
    assert out["stages"][2]["ok"] is False and "no deployment named \"gpt-9\"" in out["stages"][2]["message"]


def test_openai_compatible_test_connection(fake, memory_keys):
    p = Provider(id="openai", kind="openai", address=f"{fake.base}/v1")
    out = run(_test(p, GOOD_KEY, "my-llama")).as_dict()
    assert out["ok"], out["stages"]
    assert out["models"] == ["my-llama", "other"] and out["reasoning"] is False
    chat = fake.requests[-1]
    assert chat["body"]["model"] == "my-llama" and "reasoning_effort" not in chat["body"]
    assert "x-portkey-debug" not in chat["headers"]
    assert providers.warnings(p) and "SSH tunnel" in providers.warnings(p)[0]
    far = Provider(id="openai", kind="openai", address="http://h100.example.edu:8000/v1")
    assert "unencrypted" in providers.warnings(far)[0]
    assert providers.warnings(Provider(id="o", kind="orion", address=providers.ORION_ADDRESS)) == []


def test_reasoning_effort_is_found_out(fake, memory_keys):
    """A model whose name says it reasons but which refuses an effort: tried again without."""
    out = run(_test(orion(fake), GOOD_KEY, "@aoai-general/gpt-5-flat")).as_dict()
    assert out["ok"] and out["reasoning"] is False
    tries = [r["body"] for r in fake.requests if r["method"] == "POST"]
    assert "reasoning_effort" in tries[0] and "reasoning_effort" not in tries[1]
    out = run(_test(orion(fake), GOOD_KEY, "@aif-general/Llama-3.3-70B-Instruct")).as_dict()
    assert out["ok"] and out["reasoning"] is False


@pytest.mark.parametrize("key, model, stage, words", [
    (BAD_KEY, "", "key", "The key was not accepted (401)"),
    (BUSY_KEY, "", "key", "(429)"),
    (GOOD_KEY, "@private-group/gpt-5.4", "grade", "UCF's private gateway"),
    (GOOD_KEY, "@capped/gpt-5.4-mini", "grade", "usage limit (412)"),
    (GOOD_KEY, "@aoai-general/nope", "grade", "does not know the model"),
])
def test_test_connection_failures_in_plain_words(fake, memory_keys, key, model, stage, words):
    out = run(_test(orion(fake), key, model)).as_dict()
    assert out["ok"] is False
    stages = {s["name"]: s for s in out["stages"]}
    assert stages["reach"]["ok"] is True
    assert stages[stage]["ok"] is False and words in stages[stage]["message"], stages[stage]
    # The fake repeats the key in every error: none of it comes back.
    _no_key_anywhere(Path("does-not-exist"), json.dumps(out))


def test_an_address_that_does_not_answer(memory_keys):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
    out = run(_test(Provider(id="orion", kind="orion", address=f"http://127.0.0.1:{closed}/v1"), GOOD_KEY)).as_dict()
    reach = out["stages"][0]
    assert reach["ok"] is False and "could not be reached" in reach["message"]
    assert out["stages"][1]["ok"] is None and out["stages"][2]["ok"] is None
    assert GOOD_KEY not in json.dumps(out)


def test_no_key_no_test(memory_keys):
    out = run(_test(Provider(id="orion", kind="orion", address=providers.ORION_ADDRESS), None)).as_dict()
    assert out["ok"] is False and "save the key first" in out["stages"][0]["message"]


def test_a_retry_after_429_still_grades(fake, memory_keys):
    fake.busy_once.add("my-llama")
    out = run(_test(Provider(id="openai", kind="openai", address=f"{fake.base}/v1"), GOOD_KEY, "my-llama")).as_dict()
    assert out["ok"], out["stages"]


# --- the factory builds with the key it is given -----------------------------------------------

def test_the_factory_uses_the_key_it_is_given(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "key-from-the-environment")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://env.example")
    p = Provider(id="azure", kind="azure", address="https://mine.openai.azure.com", api_version="2024-10-21")
    m = providers.build_chat(p, GOOD_KEY, "gpt-5-mini", True, "low")
    assert m.openai_api_key.get_secret_value() == GOOD_KEY
    assert m.azure_endpoint == "https://mine.openai.azure.com" and m.reasoning_effort == "low"
    o = providers.build_chat(orion_like := Provider(id="orion", kind="orion", address=providers.ORION_ADDRESS),
                             GOOD_KEY, "@aoai-general/gpt-4.1", False, "minimal")
    assert o.openai_api_key.get_secret_value() == GOOD_KEY and o.reasoning_effort is None
    assert o.default_headers["x-portkey-debug"] == "false" and o.default_headers["User-Agent"] == providers.USER_AGENT
    with pytest.raises(RuntimeError, match="not saved"):
        providers.build_chat(orion_like, None, "@aoai-general/gpt-4.1", False, None)


# --- Settings through the local API -------------------------------------------------------------

def test_settings_keep_the_key_in_the_credential_store_only(desktop, fake, memory_keys):
    info = desktop.get("/desktop/api/info").json()
    assert info["needs_setup"] is True
    health = desktop.get("/grader/api/health").json()
    assert health["grading_off"] == NO_PROVIDER and health["model"] == ""

    res = desktop.post("/desktop/api/providers", json={"kind": "orion", "address": f"{fake.base}/portkey/v1/",
                                                       "key": f"  {GOOD_KEY}\n"})
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["id"] == "orion" and memory_keys.keys == {"orion": GOOD_KEY}
    p = saved["providers"][0]
    assert p["key_saved"] is True and p["address"] == f"{fake.base}/portkey/v1" and p["label"] == "UCF Orion"
    assert desktop.get("/grader/api/health").json()["grading_off"] == NO_MODEL

    tested = desktop.post("/desktop/api/providers/orion/test", json={}).json()
    assert tested["ok"], tested["stages"]
    after = tested["settings"]
    assert after["grading"]["provider_id"] == "orion" and after["grading"]["model"] == providers.ORION_DEFAULT_MODEL
    assert after["providers"][0]["reasoning"] == {providers.ORION_DEFAULT_MODEL: True}
    health = desktop.get("/grader/api/health").json()
    assert health["grading_off"] is None and health["model"] == providers.ORION_DEFAULT_MODEL

    settings_file = json.loads((desktop.root / "settings.json").read_text(encoding="utf-8"))
    assert settings_file["providers"][0]["models"] == sorted(ORION_MODELS)

    # Grading choices.
    res = desktop.put("/desktop/api/settings/grading", json={"provider_id": "orion", "model": "@aoai-general/gpt-4.1",
                                                             "effort": "low", "votes": 5, "parallel": 4})
    assert res.json()["grading"] == {"provider_id": "orion", "model": "@aoai-general/gpt-4.1", "effort": "low",
                                     "votes": 5, "parallel": 4, "reasoning": False}
    assert desktop.put("/desktop/api/settings/grading", json={"provider_id": "nobody"}).status_code == 422
    assert desktop.put("/desktop/api/settings/grading", json={"effort": "huge"}).status_code == 422

    # A body that cannot be read is refused without repeating the key that came with it.
    res = desktop.post("/desktop/api/providers", json={"kind": "orion", "deployments": "not a list", "key": GOOD_KEY})
    assert res.status_code == 422 and "deployments" in res.json()["detail"]["message"]
    res = desktop.post("/desktop/api/providers", json={"kind": "orion", "key": GOOD_KEY, "address": "ftp://x"})
    assert res.status_code == 422 and "https://" in res.json()["detail"]["message"]

    # Replace, then remove the key; remove the provider.
    assert desktop.post("/desktop/api/providers", json={"id": "orion", "kind": "orion",
                                                        "address": f"{fake.base}/portkey/v1",
                                                        "key": BAD_KEY}).status_code == 200
    assert memory_keys.keys == {"orion": BAD_KEY}
    bad = desktop.post("/desktop/api/providers/orion/test", json={}).json()
    assert bad["ok"] is False and "(401)" in bad["stages"][1]["message"]
    gone = desktop.delete("/desktop/api/providers/orion/key").json()
    assert memory_keys.keys == {} and gone["providers"][0]["key_saved"] is False
    assert "not saved" in desktop.get("/grader/api/health").json()["grading_off"]
    assert desktop.delete("/desktop/api/providers/orion").json()["providers"] == []
    assert desktop.delete("/desktop/api/providers/orion").status_code == 404

    _no_key_anywhere(desktop.root, *desktop.replies)


def test_azure_and_openai_providers_through_the_api(desktop, fake, memory_keys):
    res = desktop.post("/desktop/api/providers", json={
        "kind": "azure", "address": f"{fake.base}/openai/deployments/x/chat/completions?api-version=1",
        "deployments": ["gpt-5-mini", " "], "key": GOOD_KEY}).json()
    az = res["providers"][0]
    assert az["address"] == fake.base and az["deployments"] == ["gpt-5-mini"]
    assert az["api_version"] == providers.AZURE_API_VERSION
    assert res["grading"]["provider_id"] == "azure" and res["grading"]["model"] == "gpt-5-mini"
    assert desktop.post("/desktop/api/providers/azure/test", json={}).json()["ok"]
    res = desktop.post("/desktop/api/providers", json={"kind": "openai", "address": f"{fake.base}/v1",
                                                       "key": GOOD_KEY}).json()
    vllm = res["providers"][1]
    assert vllm["id"] == "openai" and vllm["needs_key"] is False and vllm["warnings"]
    assert desktop.post("/desktop/api/providers/openai/test", json={"model": "my-llama"}).json()["ok"]
    _no_key_anywhere(desktop.root, *desktop.replies)


# --- grading with the chosen model ------------------------------------------------------------------

def _bank(client) -> str:
    bank = client.post("/grader/api/assessments/problem-info",
                       json={"name": "Falling ball", "csv": PROBLEM_INFO, "responses_csv": RESPONSES}).json()
    assert client.post(f"/grader/api/assessments/{bank['id']}/rubric/approve").status_code == 200
    assert client.post(f"/grader/api/assessments/{bank['id']}/responses", json={"use_held": True}).status_code == 200
    return bank["id"]


def _finish(client, rid: str, timeout: float = 30) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got = client.get(f"/grader/api/runs/{rid}").json()
        if got["status"] != "running":
            return got
        time.sleep(0.05)
    raise AssertionError("the run did not finish")


def _set_up(client, fake, model: str) -> None:
    client.post("/desktop/api/providers", json={"kind": "orion", "address": f"{fake.base}/portkey/v1", "key": GOOD_KEY})
    client.put("/desktop/api/settings/grading", json={"provider_id": "orion", "model": model})


def test_a_run_grades_with_the_chosen_model(desktop, full_runs, fake, memory_keys):
    _set_up(desktop, fake, "@aoai-general/gpt-5.4-mini")
    aid = _bank(desktop)
    with desktop:       # the run is an asyncio task: keep the app's loop running
        started = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 3, "effort": "low"})
        assert started.status_code == 200, started.text
        done = _finish(desktop, started.json()["id"])
    assert done["status"] == "done", done.get("error")
    assert done["model"] == "@aoai-general/gpt-5.4-mini" and done["provider"] == "UCF Orion"
    assert done["config"]["model"] == "@aoai-general/gpt-5.4-mini" and done["config"]["provider"] == "UCF Orion"
    assert done["prompt_version"] == grade.PROMPT_VERSION == "21999e7c82"
    assert done["done_calls"] == done["total_calls"] == 15 and done["failed_calls"] == 0
    finals = {c["response_id"]: c["final"] for c in done["cells"]}
    assert finals == {"S001": 1, "S002": 0, "S003": 1, "S004": 1, "S005": 0}
    chats = [r for r in fake.requests if r["method"] == "POST"]
    assert len(chats) == 15
    assert all(r["body"]["reasoning_effort"] == "low" and r["headers"]["x-portkey-debug"] == "false" for r in chats)
    # The cache key is the model name, effort, prompt version, messages and vote: the same run again is free.
    with desktop:
        again = _finish(desktop, desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 3,
                                                                       "effort": "low"}).json()["id"])
    assert again["cached_calls"] == 15 and len([r for r in fake.requests if r["method"] == "POST"]) == 15
    _no_key_anywhere(desktop.root, *desktop.replies)


def test_a_run_stops_at_the_usage_limit_and_keeps_its_answers(desktop, full_runs, fake, memory_keys):
    _set_up(desktop, fake, "@aoai-general/gpt-4.1")
    aid = _bank(desktop)
    fake.limit_after = 2
    with desktop:
        rid = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1, "concurrency": 1}).json()["id"]
        stopped = _finish(desktop, rid)
    assert stopped["status"] == "error" and stopped["stop_kind"] == "usage_limit"
    assert stopped["error"] == failures.SENTENCES["usage_limit"]
    assert stopped["failed_calls"] == failures.STOP_AFTER
    assert stopped["done_calls"] == 2 + failures.STOP_AFTER < stopped["total_calls"] + 1
    graded = [c for c in stopped["cells"] if c["final"] is not None]
    assert len(graded) == 2
    # Once the limit is lifted, starting again costs only the rest.
    fake.limit_after = None
    with desktop:
        again = _finish(desktop, desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1,
                                                                       "concurrency": 1}).json()["id"])
    assert again["status"] == "done" and again["cached_calls"] == 2 and again["failed_calls"] == 0
    _no_key_anywhere(desktop.root, *desktop.replies)


def test_a_run_with_a_bad_key_stops_with_a_sentence(desktop, full_runs, fake, memory_keys):
    _set_up(desktop, fake, "@aoai-general/gpt-4.1")
    memory_keys.keys["orion"] = BAD_KEY
    keys.remember(BAD_KEY)
    aid = _bank(desktop)
    with desktop:
        rid = desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 3, "concurrency": 2}).json()["id"]
        stopped = _finish(desktop, rid)
    assert stopped["status"] == "error" and stopped["stop_kind"] == "bad_key"
    assert stopped["error"] == failures.SENTENCES["bad_key"]
    assert stopped["failed_calls"] < stopped["total_calls"]
    # Each failed vote keeps the provider's error, without the key the provider repeated.
    cell = desktop.post(f"/grader/api/runs/{rid}/cell", json={"instance_id": stopped["cells"][0]["instance_id"]}).json()
    errors = [s["error"] for s in cell["samples"] if s["error"]]
    assert errors and all(keys.HIDDEN in e and "401" in e for e in errors)
    _no_key_anywhere(desktop.root, *desktop.replies)


@pytest.mark.parametrize("model, kind", [("@private-group/gpt-5.4", "private_route"),
                                         ("@aoai-general/nope", "unknown_model")])
def test_other_repeated_failures_stop_a_run(desktop, full_runs, fake, memory_keys, model, kind):
    _set_up(desktop, fake, model)
    aid = _bank(desktop)
    with desktop:
        stopped = _finish(desktop, desktop.post("/grader/api/runs", json={"assessment_id": aid, "k": 1,
                                                                         "concurrency": 1}).json()["id"])
    assert stopped["stop_kind"] == kind and stopped["error"] == failures.SENTENCES[kind]
    _no_key_anywhere(desktop.root, *desktop.replies)


def test_failure_kinds():
    assert failures.kind_of("AuthenticationError: Error code: 401 - {...}") == "bad_key"
    assert failures.kind_of("APIStatusError: Error code: 412 - {'message': 'API Key Usage Limit Exceeded'}") == "usage_limit"
    assert failures.kind_of("PermissionDeniedError: Error code: 403 - Public access is disabled.") == "private_route"
    assert failures.kind_of("PermissionDeniedError: Error code: 403 - nope") == "no_access"
    assert failures.kind_of("NotFoundError: Error code: 404 - model") == "unknown_model"
    assert failures.kind_of("BadRequestError: Error code: 400 - 'reasoning_effort' is not supported") == "no_reasoning"
    for passing in ("RateLimitError: Error code: 429 - slow down", "BadRequestError: Error code: 400 - content filter",
                    "APITimeoutError: Request timed out.", "unparseable output: x", None, ""):
        assert failures.kind_of(passing) is None


# --- keys out of texts and logs --------------------------------------------------------------------

def test_scrub_takes_keys_out_of_texts_and_logs(tmp_path, memory_keys):
    keys.save("orion", GOOD_KEY)
    assert keys.scrub(f"Invalid key {GOOD_KEY}!") == f"Invalid key {keys.HIDDEN}!"
    assert GOOD_KEY[:8] not in keys.scrub(f"key {GOOD_KEY[:8]}...{GOOD_KEY[-6:]}")
    assert keys.scrub("nothing secret") == "nothing secret"
    assert keys.scrub("x " + BAD_KEY, extra=[BAD_KEY]) == f"x {keys.HIDDEN}"

    handler = logging.FileHandler(tmp_path / "desktop.log", encoding="utf-8")
    handler.addFilter(keys.ScrubLogs())
    log = logging.getLogger("test.scrub")
    log.addHandler(handler)
    try:
        log.error("the provider said: %s", f"bad key {GOOD_KEY}")
        try:
            raise ValueError(f"boom {GOOD_KEY}")
        except ValueError:
            log.exception("failed")
    finally:
        handler.close()
        log.removeHandler(handler)
    text = (tmp_path / "desktop.log").read_text(encoding="utf-8")
    assert "the provider said" in text and "ValueError" in text
    assert GOOD_KEY not in text and keys.HIDDEN in text


def test_the_windows_store_names_its_credentials():
    assert keys.target("orion") == "Rubric Grader: orion"


# --- the launcher ---------------------------------------------------------------------------------

def test_keep_awake_follows_grading():
    busy = {"now": True}
    awake = KeepAwake(busy=lambda: busy["now"], every=0.01).start()
    try:
        deadline = time.monotonic() + 2
        while not awake.awake and time.monotonic() < deadline:
            time.sleep(0.01)
        assert awake.awake
        busy["now"] = False
        deadline = time.monotonic() + 2
        while awake.awake and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not awake.awake
    finally:
        awake.stop()
    assert not awake.awake


def test_the_prompt_version_is_unchanged():
    assert grade.PROMPT_VERSION == "21999e7c82"
