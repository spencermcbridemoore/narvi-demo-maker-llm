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
    PUT    /desktop/api/settings/messages      the message model (provider, model, effort)
    GET    /desktop/api/messages/{run}         every answer's grades and message, the counts, the job
    POST   /desktop/api/messages/{run}/estimate   what writing messages would cost
    POST   /desktop/api/messages/{run}/write   write messages (the missing ones, or all again)
    POST   /desktop/api/messages/{run}/cancel  stop writing
    PUT    /desktop/api/messages/{run}/answer  the instructor's own words for some items
    POST   /desktop/api/messages/{run}/opened  an answer's message was opened
    GET    /desktop/api/messages/{run}/details one row per answer and item, for the details file
    POST   /desktop/api/export/choose          a native Open dialog: the export file, read for the page
    POST   /desktop/api/export/save            a native Save dialog: the graded export (and details)

Every refusal is ``{"detail": {"message": <a plain sentence>, "boxes": []}}``, as in the
grader's own routes.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..grader import rubric, runner, store
from . import keys, messages, providers, review
from .settings import EFFORTS, Grading, MessageModel, Provider, Review, Settings, SettingsFile, valid_id

NO_PROVIDER = ("No model provider is set up yet. Open Settings (the gear at the top right) to add "
               "one, for example UCF Orion.")
NO_MODEL = "Choose a grading model in Settings."
PROVIDER_GONE = "The grading model's provider is no longer set up. Choose a grading model in Settings."
NO_MESSAGE_MODEL = "Choose a message model in Settings (or leave it empty to use the grading model)."
MESSAGE_PROVIDER_GONE = "The message model's provider is no longer set up. Choose a message model in Settings."
NO_WINDOW = "There is no window to open a file dialog in here."
SAVE_FAILED = ("The file could not be saved there. If it is open in Excel, close it and save again; "
               "otherwise choose another folder.")
MAX_EXPORT = 64 * 1024 * 1024       # bytes: an export file larger than this is refused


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


def message_choice(settings: Settings) -> tuple[Provider | None, str, str, str | None]:
    """The model that writes messages: (provider, model, effort, why it cannot write). An empty
    provider means the grading model's provider; an empty model there, the grading model."""
    m, g = settings.messages, settings.grading
    if not settings.providers:
        return None, "", m.effort, NO_PROVIDER
    pid = m.provider_id or g.provider_id
    model = m.model.strip() if (m.provider_id or m.model.strip()) else g.model
    provider = settings.provider(pid) if pid else None
    if provider is None:
        return None, "", m.effort, MESSAGE_PROVIDER_GONE if m.provider_id else NO_MODEL
    if not model:
        return provider, "", m.effort, NO_MESSAGE_MODEL if m.provider_id else NO_MODEL
    if providers.needs_key(provider) and not keys.has(provider.id):
        return provider, model, m.effort, (f"The key for {providers.label(provider)} is not saved. "
                                           "Paste it in Settings.")
    return provider, model, m.effort, None


def message_writer(settings: Settings) -> messages.Writer:
    provider, model, effort, why = message_choice(settings)
    if why or provider is None:
        raise _stop(409, why or NO_MODEL)
    reasoning = providers.guess_reasoning(provider, model)

    def build(e: str):
        return providers.build_chat(provider, keys.get(provider.id), model, reasoning, e)

    return messages.Writer(name=model, build=build, provider=providers.label(provider), effort=effort,
                           parallel=settings.grading.parallel, scrub=keys.scrub)


def message_view(settings: Settings) -> dict:
    provider, model, effort, why = message_choice(settings)
    return {**settings.messages.model_dump(), "resolved_provider": providers.label(provider) if provider else "",
            "resolved_model": model, "reasoning": providers.guess_reasoning(provider, model) if provider and model else None,
            "blocked": why}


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
        "messages": message_view(settings),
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


class MessageModelIn(BaseModel):
    provider_id: str = Field("", max_length=40)
    model: str = Field("", max_length=300)
    effort: str = "low"


class ModeIn(BaseModel):
    mode: Literal["missing", "all"] = "missing"


class AnswerTextsIn(BaseModel):
    response_id: str = Field(..., max_length=200)
    texts: dict[str, str] = Field(default_factory=dict, max_length=200)


class AnswerIn(BaseModel):
    response_id: str = Field(..., max_length=200)


class SaveIn(BaseModel):
    filename: str = Field(..., max_length=260)
    folder: str = Field("", max_length=2000)            # where the Save dialog starts
    text: str = Field(..., max_length=MAX_EXPORT)
    details: str | None = Field(None, max_length=MAX_EXPORT)


def _labels(run) -> dict[str, str]:
    return {item["key"]: item.get("label") or f"Item {item['key']}"
            for v in (run.rubric_copy or {}).get("versions", []) for item in v.get("items", [])}


def _versions(run) -> dict[str, str]:
    try:
        bank = store.get_assessment(run.assessment_id)
    except Exception:
        return {}
    return {r.id: r.problem_id for r in bank.responses}


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _write_text(path: Path, text: str) -> None:
    """A CSV for Excel: UTF-8 with a byte-order mark (without one Excel misreads accents)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(("" if text.startswith("\ufeff") else "\ufeff").encode("utf-8") + text.encode("utf-8"))
    os.replace(tmp, path)


def make_router(store_: SettingsFile, files=None) -> APIRouter:
    """``files``: the window's native Open and Save dialogs (launcher.WindowFiles), or None
    where there is no window (the browser, tests)."""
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

    # --- student messages ----------------------------------------------------------------

    def message_run(rid: str):
        try:
            run = runner.get_run(rid)
        except Exception:
            raise _stop(404, "That run was not found.")
        if (run.config.kind or "full") == "sample":
            raise _stop(409, "Messages are written for a run that graded everything, not a sample round.")
        if run.status == "running":
            raise _stop(409, "Grading is still running. Messages can be written when it is done.")
        try:
            bank = store.get_assessment(run.assessment_id)
        except Exception:
            bank = None
        return run, bank

    @router.put("/settings/messages")
    async def put_messages(body: MessageModelIn):
        settings = store_.load()
        if body.provider_id and settings.provider(body.provider_id) is None:
            raise _stop(422, "That provider is not set up.")
        if body.effort not in EFFORTS:
            raise _stop(422, f"Reasoning effort must be one of: {', '.join(EFFORTS)}.")
        settings.messages = MessageModel(provider_id=body.provider_id, model=body.model.strip(), effort=body.effort)
        store_.save(settings)
        return view(settings)

    @router.get("/messages/{rid}")
    async def get_messages(rid: str):
        run, bank = message_run(rid)
        return messages.view(run, bank, {"model": message_view(store_.load()),
                                         "writing": messages.is_writing(run.id)})

    @router.post("/messages/{rid}/estimate")
    async def estimate_messages(rid: str, body: ModeIn):
        run, bank = message_run(rid)
        provider, model, effort, why = message_choice(store_.load())
        from ..grader.batch import _price

        price = _price(model, None) if model else None
        return {**messages.estimate(run, bank, body.mode, model, effort, price),
                "provider": providers.label(provider) if provider else "", "blocked": why}

    @router.post("/messages/{rid}/write")
    async def write_messages(rid: str, body: ModeIn):
        run, bank = message_run(rid)
        if messages.is_writing(run.id):
            raise _stop(409, "Messages are being written already.")
        if runner.is_running(run.assessment_id):
            raise _stop(409, "Grading is in progress for this bank. Wait for it to finish first.")
        writer = message_writer(store_.load())
        messages.start_job(run, bank, writer, body.mode, runner.persist)
        return messages.view(run, bank, {"model": message_view(store_.load()), "writing": True})

    @router.post("/messages/{rid}/cancel")
    async def cancel_messages(rid: str):
        run, bank = message_run(rid)
        messages.cancel(run)
        return messages.view(run, bank, {"model": message_view(store_.load()),
                                         "writing": messages.is_writing(run.id)})

    @router.put("/messages/{rid}/answer")
    async def edit_message(rid: str, body: AnswerTextsIn):
        run, bank = message_run(rid)
        try:
            messages.edit(run, bank, body.response_id, body.texts)
        except KeyError:
            raise _stop(404, "That answer is not in this run.")
        runner.persist(run)
        return {"ok": True}

    @router.post("/messages/{rid}/opened")
    async def opened_message(rid: str, body: AnswerIn):
        run, _bank = message_run(rid)
        messages.mark_opened(run, body.response_id)
        runner.persist(run)
        return {"ok": True}

    @router.get("/messages/{rid}/details")
    async def message_details(rid: str):
        run, bank = message_run(rid)
        return {"rows": messages.details(run, bank)}

    # --- export through the window's own file dialogs ----------------------------------------
    # The export file is read for the page and the graded copy written where the instructor
    # chooses; neither is kept here (original ids are never stored: DESKTOP_PLAN.md section 7).

    @router.post("/export/choose")
    async def choose_export():
        if files is None:
            raise _stop(409, NO_WINDOW)
        picked = await asyncio.to_thread(files.open_csv)
        if not picked:
            return {"cancelled": True}
        path = Path(picked)
        try:
            if path.stat().st_size > MAX_EXPORT:
                raise _stop(413, "That file is too large to be an export.")
            text = _read_text(path)
        except HTTPException:
            raise
        except OSError:
            raise _stop(409, "That file could not be read. If it is open in another program, close it and try again.")
        return {"cancelled": False, "name": path.name, "folder": str(path.parent), "text": text}

    @router.post("/export/save")
    async def save_export(body: SaveIn):
        if files is None:
            raise _stop(409, NO_WINDOW)
        name = Path(body.filename.replace("\\", "/")).name.strip() or "export_ai.csv"
        if not name.lower().endswith(".csv"):
            name += ".csv"
        folder = body.folder if body.folder and Path(body.folder).is_dir() else ""
        picked = await asyncio.to_thread(files.save_csv, folder, name)
        if not picked:
            return {"cancelled": True}
        path = Path(picked)
        if path.suffix.lower() != ".csv":
            path = path.with_name(path.name + ".csv")
        details = path.with_name(f"{path.stem}_details.csv") if body.details is not None else None
        try:
            _write_text(path, body.text)
            if details is not None:
                _write_text(details, body.details or "")
        except OSError:
            raise _stop(409, SAVE_FAILED)
        return {"cancelled": False, "path": str(path), "name": path.name, "folder": str(path.parent),
                "details": str(details) if details else None}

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
        if settings.messages.provider_id == pid:
            settings.messages = MessageModel(effort=settings.messages.effort)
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
