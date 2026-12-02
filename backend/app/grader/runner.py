"""Batch runs: every (response, criterion) pair x k samples, under a concurrency cap.

Runs execute as asyncio tasks inside the API process (the model calls are async,
so DemoBuilder's streams keep flowing). Each sample is cached by a hash of
(model, effort, prompt version, exact messages, sample #): re-running the same
settings is free, and a run interrupted by a restart resumes by starting it again.

A run starts only when ``rubric.check`` finds nothing that blocks grading, and it is
stamped with the rubric it used (hash, revision and a copy), so it stays readable
after the rubric is revised.

The model is the grade role's (or the batch command's choice), unless a host chooses it
(``MODEL_HOST``: the desktop grader, from its settings); the run records which. A run
stops once one kind of failure that repeats on every call (a bad key, a used-up key, an
unknown model) has happened ``failures.STOP_AFTER`` times, with the sentence that says so.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, Field

from . import failures, rubric, store
from .aggregate import addresses_grader, is_no_answer, quotes_found, resolve
from .grade import PROMPT_VERSION, build_messages, grade_once, model_name
from .model import Assessment, Cell, Sample, instance_id, text_fingerprint

INTERRUPTED = "Interrupted by a server restart. Start it again: finished samples are cached."

@dataclass
class ChosenModel:
    """The model a host chose for a run."""

    name: str                                   # recorded on the run; part of the cache key
    build: Callable[[str], Any]                 # effort -> the chat model, built once per run
    provider: str = ""                          # who serves it, recorded on the run
    scrub: Callable[[str], str] = field(default=lambda text: text)   # keys out of error texts


class ModelHost(Protocol):
    """A host that chooses the grading model itself (the desktop grader, app.desktop)."""

    def blocked(self) -> str | None:
        """The sentence that says why grading cannot start (no provider set up yet), or None."""

    def choose(self) -> ChosenModel:
        """The model to grade with now. Raises ``rubric.Refusal`` when there is none."""


# None, as in the web app and the CLI: grading uses the grade role's model.
MODEL_HOST: ModelHost | None = None

# Set by a host where grading everything waits for a sample round of the current rubric
# (the desktop grader, decision 2): the sentence that refuses a full run until then. None,
# as in the web app and the CLI: no such stop.
SAMPLE_FIRST: str | None = None


def grading_blocked() -> str | None:
    """Why this process cannot grade now, or None."""
    return MODEL_HOST.blocked() if MODEL_HOST is not None else None


def current_model_name() -> str:
    """The name of the model a run started now would use."""
    if MODEL_HOST is not None:
        return "" if MODEL_HOST.blocked() else MODEL_HOST.choose().name
    return model_name()


class RunConfig(BaseModel):
    k: int = Field(3, ge=1, le=9)                       # samples per pair; odd avoids ties
    effort: str = "minimal"                             # reasoning effort for the grade model
    concurrency: int = Field(6, ge=1, le=32)            # simultaneous model calls
    problem_ids: list[str] | None = None                # None = all versions
    max_responses: int | None = Field(None, ge=1)       # per version; None = all
    # The model and who serves it, when a host chose them (filled in when the run starts).
    model: str | None = None
    provider: str | None = None
    # "sample": a sample round of the answers named in response_ids (sample.pick, with its
    # seed); "full": every answer (narrowed only by problem_ids and max_responses).
    kind: Literal["full", "sample"] = "full"
    response_ids: list[str] | None = None
    seed: int | None = None
    # Take the instructor's decisions over from the bank's last full run where the answer
    # and the item's wording are unchanged (decision 5).
    carry_over: bool = False


class Run(BaseModel):
    id: str
    assessment_id: str
    config: RunConfig
    status: Literal["running", "done", "cancelled", "error"] = "running"
    model: str = ""
    prompt_version: str = ""
    total_calls: int = 0
    done_calls: int = 0
    failed_calls: int = 0
    cached_calls: int = 0
    started: float = 0.0
    finished: float | None = None
    usage: dict[str, int] = Field(default_factory=lambda: {
        "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "cached_tokens": 0,
    })
    cells: dict[str, Cell] = Field(default_factory=dict)
    error: str | None = None
    # Who served the model (a host's choice; empty for the grade role's model), and the kind
    # of failure that stopped the run, if one did (failures.SENTENCES).
    provider: str = ""
    stop_kind: str | None = None
    # A host's review of this run (the desktop's review rule: which answers, its seed),
    # kept with the run so it reopens with the same answers.
    review: dict | None = None
    # How many of the instructor's decisions came over from an earlier run (carry_over).
    carried: dict | None = None
    # A host's student messages for this run's answers and the job that wrote them (the
    # desktop's, app.desktop.messages), kept with the run until export. Not in summaries.
    messages: dict | None = None
    # The rubric this run graded with. Runs saved before this was recorded have none.
    rubric_hash: str = ""
    rubric_revision: int = 0
    rubric_copy: dict | None = None
    # response id -> fingerprint of the text that was graded. The bank's responses can
    # be replaced later, and one-time ids start again at S001 with every upload, so a
    # grade is shown only next to a response that still has both the id and the text.
    response_fingerprints: dict[str, str] | None = None

    def summary(self) -> dict:
        return self.model_dump(exclude={"cells", "messages"})


_RUNS: dict[str, Run] = {}
_TASKS: dict[str, asyncio.Task] = {}
_CHOSEN: dict[str, ChosenModel] = {}     # run id -> the host's model, until the run executes


def new_run(assessment: Assessment, config: RunConfig) -> Run:
    chosen = None
    if MODEL_HOST is not None:
        blocked = MODEL_HOST.blocked()
        if blocked:
            raise rubric.Refusal(blocked, kind="no_model")
    if assessment.kind != "bank":
        raise rubric.Refusal(rubric.LEGACY_SENTENCE, kind="legacy")
    blockers = rubric.check(assessment)["grade_blockers"]
    if blockers:
        raise rubric.Refusal("Grading cannot start yet.", boxes=blockers, kind="not_ready")
    if config.kind == "sample" and not config.response_ids:
        raise rubric.Refusal("A sample round needs its answers.", kind="not_ready")
    if SAMPLE_FIRST and config.kind == "full" and not has_sample_round(assessment):
        raise rubric.Refusal(SAMPLE_FIRST, kind="sample_first")
    pairs = select_pairs(assessment, config)
    if not pairs:
        raise rubric.Refusal("There is nothing to grade with these settings.", kind="not_ready")
    answered = [(resp, crit) for resp, crit in pairs if not is_no_answer(resp.text)]
    if MODEL_HOST is not None:
        chosen = MODEL_HOST.choose()
        config = config.model_copy(update={"model": chosen.name, "provider": chosen.provider})
    run = Run(
        id=uuid.uuid4().hex[:12], assessment_id=assessment.id, config=config,
        model=chosen.name if chosen else model_name(), provider=chosen.provider if chosen else "",
        prompt_version=PROMPT_VERSION, started=time.time(),
        total_calls=len(answered) * config.k,
        rubric_hash=assessment.rubric_hash, rubric_revision=assessment.rubric_revision,
        rubric_copy=rubric.rubric_copy(assessment),
        response_fingerprints={resp.id: text_fingerprint(resp.text) for resp, _ in pairs},
    )
    for resp, crit in pairs:
        iid = instance_id(resp, crit)
        run.cells[iid] = Cell(instance_id=iid, response_id=resp.id, criterion_id=crit.id)
        if is_no_answer(resp.text):     # decided now: 0, no model call
            resolve(run.cells[iid], no_answer=True)
    if config.carry_over and config.kind == "full":
        carry_over(run, assessment)
    _RUNS[run.id] = run
    if chosen is not None:
        _CHOSEN[run.id] = chosen
    persist(run)
    return run


def get_run(run_id: str) -> Run:
    if run_id not in _RUNS:
        run = Run.model_validate_json(store.load_run_json(run_id))
        if run.status == "running":  # on disk only => the process that ran it is gone
            run.status = "cancelled"
            run.error = INTERRUPTED
        _RUNS[run_id] = run
    return _RUNS[run_id]


def persist(run: Run) -> None:
    store.save_run_json(run.id, run.model_dump_json())


def _kept(run: Run) -> bool:
    """False once the run has been deleted. Calls still in flight at that moment must
    not write it, or its samples, back."""
    return _RUNS.get(run.id) is run


def is_running(assessment_id: str | None = None) -> bool:
    """Is a run in progress, for this bank or (with no id) for any bank?"""
    return any(
        r.status == "running" and assessment_id in (None, r.assessment_id)
        for r in _RUNS.values()
    )


def summaries(assessment_id: str | None = None) -> list[dict]:
    """Every saved run without its cells, newest first, optionally for one bank.
    Runs this process holds come from memory; the rest are read from disk without
    building the full run. A file that cannot be read is skipped."""
    out: list[dict] = []
    for rid in store.list_run_ids():
        try:
            if rid in _RUNS:
                head = _RUNS[rid].summary()
            else:
                head = store.run_header(rid)
                if head.get("status") == "running":   # on disk only: see get_run
                    head["status"], head["error"] = "cancelled", INTERRUPTED
        except Exception:
            continue
        if assessment_id is None or head.get("assessment_id") == assessment_id:
            head.pop("rubric_copy", None)
            head.pop("response_fingerprints", None)
            out.append(head)
    # By start time, not by file time: deciding a grade on an older run rewrites its file.
    return sorted(out, key=lambda head: head.get("started") or 0, reverse=True)


def select_pairs(assessment: Assessment, config: RunConfig) -> list:
    """The (response, item) pairs a run with this config grades."""
    pairs = assessment.instances(config.problem_ids, config.max_responses)
    if config.response_ids is not None:
        named = set(config.response_ids)
        pairs = [(resp, crit) for resp, crit in pairs if resp.id in named]
    return pairs


def estimate(assessment: Assessment, config: RunConfig) -> dict:
    """How many model calls a run with this config makes, and how many of them the cache
    already answers (for the model a run started now would use)."""
    pairs = select_pairs(assessment, config)
    answered = [(resp, crit) for resp, crit in pairs if not is_no_answer(resp.text)]
    calls = len(answered) * config.k
    try:
        model = current_model_name()
    except Exception:
        model = ""
    cached = 0
    if model:
        cache = store.cache()
        problems = {p.id: p for p in assessment.problems}
        for resp, crit in answered:
            msgs = build_messages(problems[resp.problem_id], crit, resp)
            cached += sum(cache.get(cache_key(msgs, config.effort, i, model)) is not None
                          for i in range(config.k))
    return {"answers": len({resp.id for resp, _ in pairs}), "grades": len(pairs), "calls": calls,
            "cached": cached, "new": calls - cached, "model": model}


def sample_rounds(assessment_id: str) -> list[dict]:
    """The bank's sample rounds, newest first (run summaries)."""
    return [h for h in summaries(assessment_id) if (h.get("config") or {}).get("kind") == "sample"]


def has_sample_round(assessment: Assessment) -> bool:
    """Whether the rubric as it is now has had a finished sample round."""
    return any(h.get("status") == "done" and h.get("rubric_hash") == assessment.rubric_hash
               for h in sample_rounds(assessment.id))


def delete_run(run_id: str) -> None:
    _RUNS.pop(run_id, None)
    _CHOSEN.pop(run_id, None)
    store.delete_run(run_id)


def delete_runs_for(assessment_id: str) -> int:
    ids = [head["id"] for head in summaries(assessment_id)]
    for rid in ids:
        delete_run(rid)
    return len(ids)


def cache_key(messages: list[tuple[str, str]], effort: str, idx: int, model: str) -> str:
    blob = json.dumps([model, effort, PROMPT_VERSION, messages, idx], ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


async def execute(run: Run, assessment: Assessment,
                  on_progress: Callable[[Run], None] | None = None) -> Run:
    cfg = run.config
    sem = asyncio.Semaphore(cfg.concurrency)
    cache = store.cache()
    generation = cache.generation   # answers that arrive after a clear are not stored
    problems = {p.id: p for p in assessment.problems}
    criteria = {c.id: c for c in assessment.criteria}
    responses = {r.id: r for r in assessment.responses}
    directed = {rid: addresses_grader(r.text) for rid, r in responses.items()}
    last_save = time.time()
    chosen = _CHOSEN.pop(run.id, None)
    scrub = chosen.scrub if chosen else (lambda text: text)
    model = None
    repeated: dict[str, int] = {}       # failures that repeat on every call, by kind

    async def one(cell: Cell, idx: int) -> None:
        nonlocal last_save
        async with sem:
            if run.status != "running":
                return
            resp = responses[cell.response_id]
            msgs = build_messages(problems[resp.problem_id], criteria[cell.criterion_id], resp)
            key = cache_key(msgs, cfg.effort, idx, run.model)
            hit = cache.get(key)
            if hit is not None:
                sample = Sample(**hit, cached=True)
                run.cached_calls += 1
            else:
                # The host's model only when there is one: callers that replace grade_once
                # (tests) keep its old signature.
                sample, usage = await (grade_once(msgs, cfg.effort) if model is None
                                       else grade_once(msgs, cfg.effort, model=model))
                if sample.error:
                    sample.error = scrub(sample.error)
                for name, n in usage.items():
                    run.usage[name] = run.usage.get(name, 0) + n
                if sample.verdict is not None and _kept(run):
                    cache.put(key, sample.model_dump(include={"verdict", "comparison", "evidence"}),
                              bank=run.assessment_id, generation=generation)
            sample.quotes_found = quotes_found(sample.evidence, resp.text)
            if sample.verdict is None:
                run.failed_calls += 1
                kind = failures.kind_of(sample.error)
                if kind:
                    repeated[kind] = repeated.get(kind, 0) + 1
                    if repeated[kind] >= failures.STOP_AFTER and run.status == "running":
                        run.status = "error"
                        run.stop_kind = kind
                        run.error = failures.SENTENCES[kind]
            cell.samples.append(sample)
            resolve(cell, directed[resp.id])
            run.done_calls += 1
            if on_progress:
                on_progress(run)
            if time.time() - last_save > 5 and _kept(run):
                persist(run)
                last_save = time.time()

    try:
        if chosen is not None:
            model = chosen.build(cfg.effort)
        await asyncio.gather(*(one(c, i) for c in run.cells.values() for i in range(cfg.k)
                               if "no_answer" not in c.flags))
        if run.status == "running":
            run.status = "done"
    except Exception as exc:  # unexpected bug, not a model error (those become samples)
        run.status = "error"
        run.error = scrub(f"{type(exc).__name__}: {exc}")[:300]
    finally:
        run.finished = time.time()
        if _kept(run):
            persist(run)
    return run


def start(run: Run, assessment: Assessment) -> None:
    # The run grades a snapshot, so nothing done to the bank afterwards can reach it.
    snapshot = assessment.model_copy(deep=True)
    task = asyncio.get_running_loop().create_task(execute(run, snapshot))
    _TASKS[run.id] = task  # keep a reference so the task isn't garbage-collected
    task.add_done_callback(lambda _t: _TASKS.pop(run.id, None))


def cancel(run_id: str) -> Run:
    run = get_run(run_id)
    if run.status == "running":
        run.status = "cancelled"
    return run


def _item_words(copy: dict | None, problem_id: str, key: str) -> tuple | None:
    """An item's wording as a run graded it (its rubric copy), or None."""
    for version in (copy or {}).get("versions", []):
        if version.get("id") == problem_id:
            for item in version.get("items", []):
                if item.get("key") == key:
                    return (item.get("text", "").strip(), tuple(item.get("specifications") or []))
    return None


def last_full_run(assessment_id: str, before: str | None = None) -> Run | None:
    """The bank's most recent full run with grades (not a sample round)."""
    for head in summaries(assessment_id):
        if head["id"] == before or (head.get("config") or {}).get("kind") == "sample":
            continue
        if head.get("status") in ("done", "cancelled", "error"):
            try:
                return get_run(head["id"])
            except Exception:
                continue
    return None


def carry_over(run: Run, assessment: Assessment) -> dict:
    """Take the instructor's decisions over from the bank's last full run: where the answer's
    text and the item's wording are unchanged, the changed grade, the justification and the
    check mark; where the item's wording changed, only a note of the old decision
    (``previous``), and the answer goes back to review."""
    before = last_full_run(assessment.id, before=run.id)
    counts = {"kept": 0, "changed_item": 0}
    if before is None:
        run.carried = counts
        return counts
    old_prints = before.response_fingerprints or {}
    new_prints = run.response_fingerprints or {}
    problem_of = {r.id: r.problem_id for r in assessment.responses}
    for iid, cell in run.cells.items():
        old = before.cells.get(iid)
        if old is None or not (old.override is not None or old.justification or old.reviewed):
            continue
        rid = cell.response_id
        if not old_prints.get(rid) or old_prints.get(rid) != new_prints.get(rid):
            continue                                  # the answer is not the one decided on
        key = iid.rsplit("#", 1)[-1]
        then = _item_words(before.rubric_copy, problem_of.get(rid, ""), key)
        now = _item_words(run.rubric_copy, problem_of.get(rid, ""), key)
        if then is not None and then == now:
            cell.override, cell.justification, cell.reviewed = old.override, old.justification, old.reviewed
            resolve(cell, "addresses_grader" in cell.flags, no_answer="no_answer" in cell.flags)
            counts["kept"] += 1
        else:
            cell.previous = {"final": old.final, "justification": old.justification}
            counts["changed_item"] += 1
    run.carried = counts
    return counts


def decide(run_id: str, response_id: str, grades: dict[str, int | None], justifications: dict[str, str],
           checked: bool | None) -> list[Cell]:
    """The instructor's decisions on one answer: a grade per item (None: the model's grade
    stands), their own words per item, and whether they checked the answer."""
    run = get_run(run_id)
    cells = [c for c in run.cells.values() if c.response_id == response_id]
    for cell in cells:
        key = cell.instance_id.rsplit("#", 1)[-1]
        if key in grades:
            cell.override = grades[key]
        if key in justifications:
            cell.justification = justifications[key].strip()
        if checked is not None:
            cell.reviewed = checked
        resolve(cell, "addresses_grader" in cell.flags, no_answer="no_answer" in cell.flags)
    persist(run)
    return cells


def set_override(run_id: str, iid: str, final: int | None) -> Cell:
    run = get_run(run_id)
    cell = run.cells[iid]
    cell.override = final
    # The flag was set from the response as it was graded; keep it rather than
    # re-reading a bank whose responses may have been replaced since.
    resolve(cell, "addresses_grader" in cell.flags, no_answer="no_answer" in cell.flags)
    persist(run)
    return cell
