"""The desktop's Settings routes, and the model host that tells the grader which model to
grade with (DESKTOP_PLAN.md sections 4 and 8).

    GET    /desktop/api/settings               providers (without keys: only whether one is
                                               saved), the grading choices, the kinds
    PUT    /desktop/api/settings/grading       the grading model, effort, votes, parallel calls
    POST   /desktop/api/providers              add or change a provider; a key typed with it
                                               goes to Credential Manager and is never sent back
    DELETE /desktop/api/providers/{id}         remove a provider and its key
    DELETE /desktop/api/providers/{id}/key     remove only its key
    POST   /desktop/api/providers/{id}/test    the three-stage Test connection
    PUT    /desktop/api/settings/review        the review rule's numbers
    POST   /desktop/api/review/{run}           a run's review (made once, with its seed; then the same)
    POST   /desktop/api/review/{run}/more      another sample of answers not in the review yet

Every refusal is ``{"detail": {"message": <a plain sentence>, "boxes": []}}``, as in the
grader's own routes.
"""

from __future__ import annotations

import os
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..grader import rubric, runner, store
from . import keys, providers, review
from .settings import EFFORTS, Grading, Provider, Review, Settings, SettingsFile, valid_id

NO_PROVIDER = ("No model provider is set up yet. Open Settings (the gear at the top right) to add "
               "one, for example UCF Orion.")
NO_MODEL = "Choose a grading model in Settings."
PROVIDER_GONE = "The grading model's provider is no longer set up. Choose a grading model in Settings."


def _stop(status: int, message: str) -> HTTPException:
    return HTTPException(status, {"message": message, "boxes": []})


class DesktopModels:
    """The model host for the grader's runner: the grading model chosen in Settings."""

    def __init__(self, store: SettingsFile):
        self.store = store

    def _choice(self) -> tuple[Settings, Provider | None, str | None]:
        settings = self.store.load()
        if not settings.providers:
            return settings, None, NO_PROVIDER
        g = settings.grading
        provider = settings.provider(g.provider_id) if g.provider_id else None
        if g.provider_id and provider is None:
            return settings, None, PROVIDER_GONE
        if provider is None or not g.model:
            return settings, provider, NO_MODEL
        if providers.needs_key(provider) and not keys.has(provider.id):
            return settings, provider, (f"The key for {providers.label(provider)} is not saved. "
                                        "Paste it in Settings.")
        return settings, provider, None

    def blocked(self) -> str | None:
        return self._choice()[2]

    def choose(self) -> runner.ChosenModel:
        settings, provider, why = self._choice()
        if why or provider is None:
            raise rubric.Refusal(why or NO_MODEL, kind="no_model")
        model = settings.grading.model
        reasoning = providers.guess_reasoning(provider, model)

        def build(effort: str):
            return providers.build_chat(provider, keys.get(provider.id), model, reasoning, effort)

        return runner.ChosenModel(name=model, build=build, provider=providers.label(provider),
                                  scrub=keys.scrub)


def view(settings: Settings) -> dict:
    """The settings as the Settings screen sees them: never a key."""
    out = []
    for p in settings.providers:
        item = p.model_dump()
        item["label"] = providers.label(p)
        item["key_saved"] = keys.has(p.id)
        item["needs_key"] = providers.needs_key(p)
        item["warnings"] = providers.warnings(p)
        out.append(item)
    g = settings.grading
    chosen = settings.provider(g.provider_id) if g.provider_id else None
    return {
        "providers": out,
        "review": settings.review.model_dump(),
        "grading": {**g.model_dump(),
                    "reasoning": providers.guess_reasoning(chosen, g.model) if chosen and g.model else None},
        "kinds": providers.KINDS,
        "efforts": list(EFFORTS),
        "azure_api_version": providers.AZURE_API_VERSION,
        "orion_default_model": providers.ORION_DEFAULT_MODEL,
    }


class ProviderIn(BaseModel):
    id: str | None = Field(None, max_length=40)       # None: a new provider
    kind: str = Field(..., max_length=20)
    name: str = Field("", max_length=80)
    address: str = Field("", max_length=500)
    api_version: str = Field("", max_length=40)
    deployments: list[str] = Field(default_factory=list, max_length=50)
    key: str | None = Field(None, max_length=8192)    # stored in Credential Manager, never sent back


class GradingIn(BaseModel):
    provider_id: str = Field("", max_length=40)
    model: str = Field("", max_length=300)
    effort: str = "minimal"
    votes: int = Field(3, ge=1, le=9)
    parallel: int = Field(6, ge=1, le=32)


class TestIn(BaseModel):
    model: str = Field("", max_length=300)


def _labels(run) -> dict[str, str]:
    return {item["key"]: item.get("label") or f"Item {item['key']}"
            for v in (run.rubric_copy or {}).get("versions", []) for item in v.get("items", [])}


def _versions(run) -> dict[str, str]:
    try:
        bank = store.get_assessment(run.assessment_id)
    except Exception:
        return {}
    return {r.id: r.problem_id for r in bank.responses}


def make_router(store_: SettingsFile) -> APIRouter:
    router = APIRouter(prefix="/desktop/api")

    def provider_or_404(settings: Settings, pid: str) -> Provider:
        p = settings.provider(pid) if valid_id(pid) else None
        if p is None:
            raise _stop(404, "That provider is not set up.")
        return p

    def in_use_while_grading(settings: Settings, pid: str) -> bool:
        return runner.is_running() and settings.grading.provider_id == pid

    @router.get("/settings")
    async def get_settings():
        return view(store_.load())

    @router.put("/settings/grading")
    async def put_grading(body: GradingIn):
        settings = store_.load()
        if body.provider_id and settings.provider(body.provider_id) is None:
            raise _stop(422, "That provider is not set up.")
        if body.effort not in EFFORTS:
            raise _stop(422, f"Reasoning effort must be one of: {', '.join(EFFORTS)}.")
        settings.grading = Grading(provider_id=body.provider_id, model=body.model.strip(),
                                   effort=body.effort, votes=body.votes, parallel=body.parallel)
        store_.save(settings)
        return view(settings)

    @router.put("/settings/review")
    async def put_review(body: Review):
        settings = store_.load()
        settings.review = body
        store_.save(settings)
        return view(settings)

    def reviewable(rid: str):
        try:
            run = runner.get_run(rid)
        except Exception:
            raise _stop(404, "That run was not found.")
        if (run.config.kind or "full") == "sample":
            raise _stop(409, "A sample round is not reviewed here: grade everything first.")
        if run.status == "running":
            raise _stop(409, "Grading is still running. The review opens when it is done.")
        return run

    @router.post("/review/{rid}")
    async def open_review(rid: str):
        """The run's review: made the first time (with a seed of its own), then the same."""
        run = reviewable(rid)
        if run.review is None:
            r = store_.load().review
            seed = int.from_bytes(os.urandom(4), "big")
            run.review = review.build(run, _versions(run), seed, r.threshold, r.share, r.floor, r.least_random)
            runner.persist(run)
        return review.view(run.review, run, _labels(run))

    @router.post("/review/{rid}/more")
    async def more_review(rid: str):
        """Another random sample of answers not in the review yet (10% or 30, new answers only)."""
        run = reviewable(rid)
        if run.review is None:
            raise _stop(409, "Open the review first.")
        added = review.more(run.review, run, _versions(run))
        if not added:
            raise _stop(409, "Every answer is in the review already.")
        runner.persist(run)
        return review.view(run.review, run, _labels(run))

    @router.post("/providers")
    async def save_provider(body: ProviderIn):
        settings = store_.load()
        if body.kind not in providers.KINDS:
            raise _stop(422, "Choose UCF Orion, Azure OpenAI or an OpenAI-compatible server.")
        address = providers.clean_address(body.kind, body.address or providers.KINDS[body.kind]["address"])
        problem = providers.address_problem(address)
        if problem:
            raise _stop(422, problem)
        deployments = [d.strip() for d in body.deployments if d.strip()]
        if body.id:
            p = provider_or_404(settings, body.id)
            if p.kind != body.kind:
                raise _stop(422, "A provider's kind cannot change. Add a new provider instead.")
            changed = (p.address != address or p.api_version != body.api_version.strip())
            p.name, p.address = body.name.strip(), address
            p.api_version = body.api_version.strip()
            p.deployments = deployments
            if changed:         # what the last Test found may no longer hold
                p.models, p.reasoning, p.tested = [], {}, None
        else:
            p = Provider(id=settings.new_id(body.kind), kind=body.kind, name=body.name.strip(),
                         address=address, api_version=body.api_version.strip(), deployments=deployments)
            settings.providers.append(p)
            if not settings.grading.provider_id:
                settings.grading.provider_id = p.id
                if p.kind == "azure" and deployments:
                    settings.grading.model = deployments[0]
        if p.kind == "azure" and not p.api_version:
            p.api_version = providers.AZURE_API_VERSION
        key = (body.key or "").strip()
        if key:
            try:
                keys.save(p.id, key)
            except Exception:
                raise _stop(500, "The key could not be saved in Windows Credential Manager.")
        store_.save(settings)
        return {"id": p.id, **view(settings)}

    @router.delete("/providers/{pid}")
    async def delete_provider(pid: str):
        settings = store_.load()
        p = provider_or_404(settings, pid)
        if in_use_while_grading(settings, pid):
            raise _stop(409, "Grading is in progress with this provider. Wait for it to finish, or cancel it first.")
        try:
            keys.remove(p.id)
        except Exception:
            raise _stop(500, "The key could not be removed from Windows Credential Manager.")
        settings.providers = [x for x in settings.providers if x.id != pid]
        if settings.grading.provider_id == pid:
            settings.grading = Grading(effort=settings.grading.effort, votes=settings.grading.votes,
                                       parallel=settings.grading.parallel)
        store_.save(settings)
        return view(settings)

    @router.delete("/providers/{pid}/key")
    async def delete_key(pid: str):
        settings = store_.load()
        p = provider_or_404(settings, pid)
        if in_use_while_grading(settings, pid):
            raise _stop(409, "Grading is in progress with this provider. Wait for it to finish, or cancel it first.")
        try:
            keys.remove(p.id)
        except Exception:
            raise _stop(500, "The key could not be removed from Windows Credential Manager.")
        return view(settings)

    @router.post("/providers/{pid}/test")
    async def test_provider(pid: str, body: TestIn):
        settings = store_.load()
        p = provider_or_404(settings, pid)
        try:
            key = keys.get(p.id)
        except Exception:
            raise _stop(500, "The key could not be read from Windows Credential Manager.")
        model = body.model.strip() or (settings.grading.model if settings.grading.provider_id == pid else "")
        result = await providers.test_connection(p, key, model)
        # What the test found is kept for the Settings screen and for grading.
        settings = store_.load()
        p = settings.provider(pid)
        if p is not None:
            if result.models:
                p.models = result.models
            if result.reasoning is not None and result.model:
                p.reasoning[result.model] = result.reasoning
            if result.ok:
                p.tested = time.time()
                g = settings.grading
                if not g.model and g.provider_id in ("", pid):
                    g.provider_id, g.model = pid, result.model
            store_.save(settings)
        return {**result.as_dict(), "settings": view(settings)}

    return router
