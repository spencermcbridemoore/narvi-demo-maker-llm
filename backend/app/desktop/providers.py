"""Model providers for the desktop grader (DESKTOP_PLAN.md sections 4 and 8).

Three kinds:

    orion    UCF Orion, UCF's Portkey gateway (https://api-gateway.it.ucf.edu/portkey/v1).
             Models are named "@group/model"; every request carries Portkey's "do not
             track" header (x-portkey-debug: false).
    azure    Azure OpenAI: the resource's endpoint, an API version, and deployment names.
    openai   Any OpenAI-compatible server (vLLM, for example). A warning when its address
             is plain http.

The chat model is built by the factory the web app uses (``app.llm.factory._build``), with
the key handed over explicitly: the desktop never reads keys from the environment or
``.env``. Every request names the grader with a generic User-Agent.

``test_connection`` checks a provider in three stages: the address answers; the key is
accepted (listing the models, which costs nothing); one tiny strict-JSON grading call on a
made-up answer, which also finds out whether the model takes a reasoning effort. Each
stage ends in a plain sentence. No text that leaves this module carries a key.
"""

from __future__ import annotations

import asyncio
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from . import VERSION, keys
from .settings import Provider

ORION_ADDRESS = "https://api-gateway.it.ucf.edu/portkey/v1"
ORION_DEFAULT_MODEL = "@aoai-general/gpt-5.4-mini"
AZURE_API_VERSION = "2024-10-21"
USER_AGENT = f"RubricGrader/{VERSION}"
PORTKEY_HEADERS = {"x-portkey-debug": "false"}    # Portkey's "do not track": no bodies in its logs
TIMEOUT = 120           # seconds, a grading call
LIST_TIMEOUT = 20       # seconds, the model list

KINDS = {
    "orion": {"label": "UCF Orion", "address": ORION_ADDRESS, "needs_key": True},
    "azure": {"label": "Azure OpenAI", "address": "", "needs_key": True},
    "openai": {"label": "OpenAI-compatible server", "address": "", "needs_key": False},
}


def label(provider: Provider) -> str:
    return provider.name or KINDS[provider.kind]["label"]


def needs_key(provider: Provider) -> bool:
    return bool(KINDS[provider.kind]["needs_key"])


def clean_address(kind: str, address: str) -> str:
    """The address as the grader uses it: no spaces, no trailing slash, and for Azure the
    resource's endpoint alone (an address copied with /openai/... after it is cut back)."""
    address = (address or "").strip().rstrip("/")
    if kind == "azure":
        cut = address.lower().find("/openai")
        if cut > 0:
            address = address[:cut]
    return address


def address_problem(address: str) -> str | None:
    """Why an address cannot be used, or None."""
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "The address must start with https:// (or http://) and name a server."
    if parts.username or parts.password:
        return "Leave names and passwords out of the address: the key goes in the key box."
    return None


def warnings(provider: Provider) -> list[str]:
    parts = urlsplit(provider.address)
    if parts.scheme == "http":
        if parts.hostname in ("127.0.0.1", "localhost", "::1"):
            return ["This address uses plain http on this PC (an SSH tunnel, for example). That is "
                    "fine if the tunnel itself is encrypted."]
        return ["This address uses plain http: the key and the students' answers would travel "
                "unencrypted. Use https if the server offers it."]
    return []


def headers(provider: Provider) -> dict[str, str]:
    """The headers every request to this provider carries, besides the key."""
    out = {"User-Agent": USER_AGENT}
    if provider.kind == "orion":
        out.update(PORTKEY_HEADERS)
    return out


def chat_block(provider: Provider, reasoning: bool, effort: str | None) -> dict:
    """The factory's profile block for this provider."""
    block: dict = {"timeout": TIMEOUT, "default_headers": headers(provider)}
    if reasoning:
        block["reasoning_effort"] = effort or "minimal"
    if provider.kind == "azure":
        block.update(provider="azure", azure_endpoint=provider.address,
                     api_version=provider.api_version or AZURE_API_VERSION)
    else:
        block.update(provider="openai_compatible", base_url=provider.address)
    return block


def build_chat(provider: Provider, key: str | None, model: str, reasoning: bool, effort: str | None):
    """The chat model, built by the web app's factory with the key passed in."""
    from ..llm.factory import _build

    if not key and needs_key(provider):
        raise RuntimeError(f"The key for {label(provider)} is not saved. Paste it in Settings.")
    return _build(model, chat_block(provider, reasoning, effort), f"desktop-{provider.kind}",
                  name_in_body=provider.kind == "azure", api_key=key or "not-needed")


def guess_reasoning(provider: Provider, model: str) -> bool:
    """Whether the model takes a reasoning effort: what the last Test found, else a guess
    from its name (gpt-5*, gpt-6*, o-series), as the batch tool does."""
    if model in provider.reasoning:
        return provider.reasoning[model]
    from ..grader.batch import takes_reasoning

    return takes_reasoning(model)


# --- the three-stage test --------------------------------------------------------------

@dataclass
class Stage:
    name: str                   # reach | key | grade
    ok: bool | None = None      # None: not tried
    message: str = ""
    detail: str = ""            # the provider's own words, shortened, keys removed

    def as_dict(self) -> dict:
        return {"name": self.name, "ok": self.ok, "message": self.message, "detail": self.detail}


@dataclass
class TestResult:
    stages: list[Stage]
    models: list[str] = field(default_factory=list)
    model: str = ""                     # the model the grading call used
    reasoning: bool | None = None       # whether it takes a reasoning effort
    verdict: str = ""                   # what it decided on the made-up answer

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.stages)

    def as_dict(self) -> dict:
        groups: dict[str, int] = {}
        for m in self.models:
            if m.startswith("@") and "/" in m:
                group = m.split("/", 1)[0]
                groups[group] = groups.get(group, 0) + 1
        return {"ok": self.ok, "stages": [s.as_dict() for s in self.stages], "models": self.models,
                "groups": groups, "model": self.model, "reasoning": self.reasoning,
                "verdict": self.verdict}


def _provider_words(body: str) -> str:
    """The message in a provider's error reply, else the start of the reply."""
    import json

    try:
        data = json.loads(body)
    except ValueError:
        return " ".join(body.split())[:200]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:200]
        if isinstance(err, str):
            return err[:200]
        if data.get("message"):
            return str(data["message"])[:200]
    return " ".join(body.split())[:200]


def explain(status: int, words: str, provider: Provider, model: str = "") -> str:
    """A provider's refusal in plain words."""
    low = (words or "").lower()
    if status == 401:
        return "The key was not accepted (401). Check that you pasted the whole key, or replace it."
    if status == 403 and "public access is disabled" in low:
        return ("This model group is not on this address (403, \"Public access is disabled\"): it needs "
                f"UCF's private gateway. Use UCF's gateway, {ORION_ADDRESS}.")
    if status == 403 and "1010" in low:
        return ("The provider's firewall turned this program away (Cloudflare 1010). Ask the provider "
                "whether programs like this one may connect.")
    if status == 403:
        return "The key may not use this (403). Ask the provider for access to it."
    if status == 412 or "usage limit" in low:
        return ("This key reached its usage limit (412). Check its limit in the Orion portal "
                "(Controls & Limits), or ask UCF IT.")
    if status == 404 and model:
        if provider.kind == "azure":
            return f"This Azure resource has no deployment named \"{model}\" (404). Check the deployment name."
        return f"The provider does not know the model \"{model}\" (404). Check its name in the list."
    if status == 404:
        return ("The address answered, but there is no model list there (404). Check the address: it "
                "usually ends in /v1" + (" (UCF Orion: /portkey/v1)." if provider.kind == "orion" else "."))
    if status == 429:
        return "The provider is busy, or this key is sending too fast (429). Try again in a minute."
    if status >= 500:
        return f"The provider had a problem ({status}). Try again later."
    if status == 400:
        return "The provider refused the request (400)."
    return f"The provider answered with an error ({status})."


def _unreachable(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    cause = exc
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(cause):
            return ("The address answered with a certificate this PC does not trust, so the key was not "
                    "sent. Check the address; if it is right, the provider has to fix its certificate.")
        cause = cause.__cause__ or cause.__context__
    if isinstance(exc, httpx.TimeoutException):
        return f"The address did not answer within {LIST_TIMEOUT} seconds. Check it, and your connection."
    if "getaddrinfo" in text or "Name or service not known" in text or "nodename" in text:
        return ("No server has this name. Check the address; some addresses work only on the campus "
                "network or the UCF VPN.")
    return ("The address could not be reached. Check it, your internet connection, and whether this "
            "server needs the campus network or the UCF VPN.")


def list_url(provider: Provider) -> str:
    if provider.kind == "azure":
        return f"{provider.address}/openai/models?api-version={provider.api_version or AZURE_API_VERSION}"
    return f"{provider.address}/models"


def _auth(provider: Provider, key: str | None) -> dict[str, str]:
    if provider.kind == "azure":
        return {"api-key": key or ""}
    return {"Authorization": f"Bearer {key or 'not-needed'}"}


# A made-up answer that clearly earns the item, graded with the grader's real prompts.
SAMPLE_PROBLEM = "A ball is dropped from rest near the ground. Explain why its speed increases as it falls."
SAMPLE_ITEM = "Names gravity (the Earth's pull) as the force that speeds the ball up."
SAMPLE_ANSWER = "The Earth's gravity pulls the ball downward the whole time, so it keeps speeding up."


def sample_messages() -> list[tuple[str, str]]:
    from ..grader.grade import build_messages
    from ..grader.model import Criterion, Problem, Response

    problem = Problem(id="made-up", text=SAMPLE_PROBLEM)
    item = Criterion(id="made-up#1", problem_id="made-up", key="1", label="Item 1", text=SAMPLE_ITEM)
    answer = Response(id="S000", problem_id="made-up", text=SAMPLE_ANSWER)
    return build_messages(problem, item, answer)


async def _one_call(provider: Provider, key: str | None, model: str, reasoning: bool):
    from ..grader.grade import grade_once

    chat = build_chat(provider, key, model, reasoning, "minimal" if reasoning else None)
    started = time.monotonic()
    sample, _usage = await grade_once(sample_messages(), "minimal", attempts=2, model=chat)
    return sample, time.monotonic() - started


async def test_connection(provider: Provider, key: str | None, model: str = "",
                          transport: httpx.AsyncBaseTransport | None = None) -> TestResult:
    """Reach the address, check the key, make one tiny grading call. Never raises."""
    from ..grader import failures

    extra = [key] if key else []
    reach, accepted, grading = Stage("reach"), Stage("key"), Stage("grade")
    result = TestResult([reach, accepted, grading])
    if needs_key(provider) and not key:
        reach.message = "Not tried: save the key first."
        return result

    try:
        async with httpx.AsyncClient(timeout=LIST_TIMEOUT, transport=transport) as client:
            res = await client.get(list_url(provider), headers={**headers(provider), **_auth(provider, key)})
    except Exception as exc:  # connection, certificate, timeout
        reach.ok = False
        reach.message = _unreachable(exc)
        reach.detail = keys.scrub(f"{type(exc).__name__}: {exc}", extra)[:200]
        return result
    reach.ok = True
    reach.message = f"Reached {urlsplit(provider.address).hostname}."

    body = res.text
    if res.status_code != 200:
        accepted.ok = False
        accepted.message = explain(res.status_code, _provider_words(body), provider)
        accepted.detail = keys.scrub(_provider_words(body), extra)
        return result
    try:
        listed = [str(m["id"]) for m in res.json().get("data", []) if isinstance(m, dict) and m.get("id")]
    except (ValueError, AttributeError):
        accepted.ok = False
        accepted.message = "The address answered with a web page, not a model list. Check the address."
        return result
    accepted.ok = True
    if provider.kind == "azure":
        result.models = list(provider.deployments)
        accepted.message = ("Key accepted. Azure does not list deployments; the grader uses the "
                            "deployment names you typed.")
    else:
        result.models = sorted(set(listed))
        groups = {m.split("/", 1)[0] for m in result.models if m.startswith("@") and "/" in m}
        accepted.message = f"Key accepted. {len(result.models)} models" + (
            f" in {len(groups)} groups." if groups else ".")

    model = (model or "").strip() or default_model(provider, result.models)
    if not model:
        grading.message = ("Not tried: type a deployment name first." if provider.kind == "azure"
                           else "Not tried: choose a model first.")
        return result
    result.model = model
    reasoning = guess_reasoning(provider, model)
    try:
        sample, seconds = await _one_call(provider, key, model, reasoning)
        if failures.kind_of(sample.error) == "no_reasoning" and reasoning:
            reasoning = False
            sample, seconds = await _one_call(provider, key, model, reasoning)
    except Exception as exc:  # building the model
        grading.ok = False
        grading.message = "The grading call could not be made."
        grading.detail = keys.scrub(f"{type(exc).__name__}: {exc}", extra)[:200]
        return result
    if sample.verdict is None:
        error = keys.scrub(sample.error or "", extra)
        status = failures.status_of(error)
        grading.ok = False
        grading.detail = error[:200]
        if status:
            grading.message = explain(status, error, provider, model)
        elif error.startswith("unparseable output"):
            grading.message = ("The model answered, but not in the strict JSON form the grader needs. "
                               "Choose another model.")
        else:
            grading.message = _unreachable(Exception(error)) if "Connection" in error else (
                "The grading call failed.")
        return result
    result.reasoning = reasoning
    result.verdict = "credit" if sample.verdict == 1 else "no credit"
    grading.ok = True
    grading.message = (f"{model} graded a made-up answer in {seconds:.1f} s ({result.verdict}), in the "
                       "strict JSON form the grader needs. "
                       + ("It takes a reasoning effort." if reasoning else "It takes no reasoning effort."))
    return result


def default_model(provider: Provider, listed: list[str]) -> str:
    """The model to try when none was chosen."""
    if provider.kind == "azure":
        return provider.deployments[0] if provider.deployments else ""
    if provider.kind == "orion" and ORION_DEFAULT_MODEL in listed:
        return ORION_DEFAULT_MODEL
    return listed[0] if listed else ""


def run_test(provider: Provider, key: str | None, model: str = "") -> TestResult:
    """``test_connection`` from code that is not async."""
    return asyncio.run(test_connection(provider, key, model))
