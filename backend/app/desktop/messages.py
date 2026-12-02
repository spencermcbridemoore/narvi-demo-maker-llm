"""Student messages (DESKTOP_PLAN.md section 6, decisions 6 to 8; Phase 5).

One message per answer, covering every item of the rubric, written to the student ("you"),
one or two sentences per item:

    Item 1 (earned): You name gravity as the cause of the speeding up.
    Item 2 (not earned): Your answer does not say how the speed changes with time.

* **Code writes the grade.** "earned" or "not earned" comes from the final grade (the AI's,
  or the instructor's where they changed it). The model writes only the explanation, and a
  sentence of it that talks about a grade, a score, points or credit is left out
  (``grade_free``), so a message can never state a grade that code did not write.
* **What the model sees**, per item: the item's statement (not its specifications), whether
  it was met, and the justification with its quotes: the instructor's own words where they
  wrote some in Review, else the reason the AI's winning vote gave, with only the quotes
  that are found word for word in the answer. Never the whole answer, the problem text, an
  id or a name (an answer's ids are taken out of every text before it is sent).
* **"Needs your note":** an item whose grade the instructor changed without saying why
  (the AI's reason argues for the other grade, so the model is not asked about it), an item
  without a grade, an item whose AI explanation was left out because it spoke about the
  grade, and an item whose grade changed after its explanation was written.
* **The instructor's words win.** An explanation they edit is theirs (``source: "you"``) and
  is never written over by the model again.

Messages are kept on the run (``Run.messages``) until export, with the job that wrote them.
Each call is cached like a grading vote (model, effort, this prompt's version, the exact
messages), so writing again after a restart pays only for what changed. The prompt and its
version (``PROMPT_VERSION``) are this module's own: the grading prompt is untouched.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from ..grader import failures, store
from ..grader.aggregate import model_final, quotes_found
from ..grader.grade import _RETRYABLE, _fill, _usage
from ..grader.model import text_fingerprint

_PROMPTS = Path(__file__).parent / "prompts"
SYSTEM_TEMPLATE = (_PROMPTS / "message_system.txt").read_text(encoding="utf-8").strip()
USER_TEMPLATE = (_PROMPTS / "message_user.txt").read_text(encoding="utf-8").strip()


class ItemNote(BaseModel):
    item: str = Field(description="The item's number, exactly as given.")
    explanation: str = Field(
        description='One or two sentences to the student ("you"): what in the answer meets the item, '
        "or what is missing. Never a grade, score, points or credit."
    )


class MessageReply(BaseModel):
    """What the message model must return: one explanation per item, nothing else."""

    items: list[ItemNote] = Field(description="One entry per item, in the order given.")


PROMPT_VERSION = hashlib.sha1(
    (SYSTEM_TEMPLATE + USER_TEMPLATE
     + json.dumps(MessageReply.model_json_schema(), sort_keys=True)).encode()
).hexdigest()[:10]

EARNED, NOT_EARNED, NO_GRADE = "earned", "not earned", "no grade yet"
NO_ANSWER_TEXT = "No answer was submitted."

# Why an item needs the instructor's note (shown on the Messages screen).
CHANGED = "You changed this grade without saying why: add a note."
UNGRADED = "This item has no grade (its model calls failed): add a note."
SPOKE_OF_GRADE = "The AI's words spoke about the grade, so they were left out: add a note."
NOTHING_WRITTEN = "The AI wrote nothing for this item: add a note."
STALE = ("The grade changed after the AI wrote this item's words, so they were set aside: write the "
         "missing messages again, or add a note.")
EMPTY = "There is no note for this item."

# Words that state or hint at a grade. A sentence of the model's that uses one is left out:
# the grade is code's to write. ("points" alone is not here: answers speak of points in space.)
_GRADE_TALK = re.compile(
    r"\b(?:earn(?:s|ed|ing|t)?|credit(?:s|ed)?|scor(?:e|es|ed|ing)|grad(?:e|es|ed|ing)|marks?|"
    r"(?:lose|loses|lost|deduct(?:s|ed)?|award(?:s|ed)?|receive[sd]?|get|gets|got|gain(?:s|ed)?|"
    r"full|partial|zero)\s+(?:a\s+|the\s+|full\s+|partial\s+|any\s+|all\s+)?points?|"
    r"\d+\s*(?:/\s*\d+\s*)?(?:points?|pts))\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def status(grade: int | None) -> str:
    return EARNED if grade == 1 else NOT_EARNED if grade == 0 else NO_GRADE


def grade_free(text: str) -> tuple[str, int]:
    """The model's explanation on one line, without the sentences that talk about a grade.
    Returns the text and how many sentences were left out."""
    flat = " ".join((text or "").split())
    if not flat:
        return "", 0
    parts = [p for p in _SENTENCE_END.split(flat) if p.strip()]
    kept = [p for p in parts if not _GRADE_TALK.search(p)]
    return " ".join(kept).strip(), len(parts) - len(kept)


def line(label: str, grade: int | None, text: str) -> str:
    """One item of a message: code writes the label and the grade, then the explanation."""
    head = f"{label} ({status(grade)})"
    return f"{head}: {text}" if text else f"{head}."


# --- what each item's explanation is written from -------------------------------------------

@dataclass
class Item:
    key: str
    label: str
    statement: str
    grade: int | None           # the final grade now (the instructor's where they changed it)
    ai_grade: int | None        # the model's grade before any decision
    changed: bool               # the instructor's grade differs from the model's
    justification: str          # what the message model is told about why
    quotes: list[str]           # from the student's answer, found word for word in it
    by_you: bool                # the justification is the instructor's
    blocked: str = ""           # why the model is not asked about this item ("" = it is)
    # For the details file only (never sent to the model).
    ai_reason: str = ""
    your_note: str = ""
    votes: str = ""
    confidence: float | None = None
    flags: list[str] = field(default_factory=list)
    checked: bool = False


@dataclass
class Answer:
    response_id: str
    problem_id: str
    version: str
    no_answer: bool
    items: list[Item]


def _scrub(text: str, ids: list[str]) -> str:
    """An answer's ids taken out of a text (a model's reason could repeat one)."""
    for ident in ids:
        if ident and len(ident) >= 3:
            text = re.sub(re.escape(ident), "[STUDENT]", text, flags=re.IGNORECASE)
    return text


def _ai_reason(cell, answer_text: str | None) -> tuple[str, list[str]]:
    """The reason and the quotes of the model's winning vote: one whose quotes are all in the
    answer where there is one. Only quotes found word for word in the answer are kept."""
    final = model_final(cell)
    winners = [s for s in cell.samples if s.verdict is not None and s.verdict == final]
    if not winners:
        return "", []
    best = next((s for s in winners if s.quotes_found is not False), winners[0])
    quotes = [q for q in best.evidence if answer_text and quotes_found([q], answer_text)]
    return best.comparison.strip(), quotes


def answers_of(run, bank) -> list[Answer]:
    """Every answer of the run, in the bank's order, with what each item's explanation is
    written from."""
    copy = {v["id"]: v for v in (run.rubric_copy or {}).get("versions", [])}
    prints = run.response_fingerprints or {}
    by_answer: dict[str, dict[str, Any]] = {}
    for cell in run.cells.values():
        by_answer.setdefault(cell.response_id, {})[cell.instance_id.rsplit("#", 1)[-1]] = cell
    responses = {r.id: r for r in bank.responses} if bank is not None else {}
    order = [r.id for r in bank.responses if r.id in by_answer] if bank is not None else []
    order += sorted(rid for rid in by_answer if rid not in set(order))
    out: list[Answer] = []
    for rid in order:
        cells = by_answer[rid]
        resp = responses.get(rid)
        # The answer's text, to check quotes, only if it is still the text that was graded.
        text = resp.text if resp is not None and prints.get(rid) == text_fingerprint(resp.text) else None
        ids = [rid] + ([resp.external_id] if resp is not None and resp.external_id else [])
        problem_id = resp.problem_id if resp is not None else ""
        version = copy.get(problem_id)
        if version is None:     # the bank changed since: the version from the cell's item id
            some = next(iter(cells.values()))
            problem_id = problem_id or some.criterion_id.split("#", 1)[0]
            version = copy.get(problem_id, {"items": []})
        rubric_items = [i for i in version.get("items", []) if i.get("key") in cells]
        rubric_items += [{"key": k, "label": f"Item {k}", "text": ""} for k in cells
                         if k not in {i.get("key") for i in rubric_items}]
        no_answer = any("no_answer" in c.flags for c in cells.values())
        items: list[Item] = []
        for spec in rubric_items:
            key = spec["key"]
            cell = cells[key]
            ai = model_final(cell)
            changed = cell.override is not None and cell.override != ai
            reason, quotes = _ai_reason(cell, text)
            mine = cell.justification.strip()
            item = Item(key=key, label=spec.get("label") or f"Item {key}", statement=(spec.get("text") or "").strip(),
                        grade=cell.final, ai_grade=ai, changed=changed, justification="", quotes=[],
                        by_you=False, ai_reason=reason, your_note=mine, votes=cell.votes,
                        confidence=cell.confidence, flags=list(cell.flags), checked=cell.reviewed)
            if no_answer:                               # 0: code writes NO_ANSWER_TEXT
                item.blocked = CHANGED if cell.final != 0 else ""
            elif cell.final is None:
                item.blocked = UNGRADED
            elif mine:
                item.justification, item.by_you = _scrub(mine, ids), True
                item.quotes = [_scrub(q, ids) for q in quotes] if not changed else []
            elif changed:
                item.blocked = CHANGED
            elif reason:
                item.justification = _scrub(reason, ids)
                item.quotes = [_scrub(q, ids) for q in quotes]
            items.append(item)
        out.append(Answer(response_id=rid, problem_id=problem_id,
                          version=(resp.version_label or problem_id) if resp is not None else problem_id,
                          no_answer=no_answer, items=items))
    return out


def writable(answer: Answer, item: Item) -> bool:
    """Whether the model may write this item's explanation."""
    return not answer.no_answer and not item.blocked and item.grade is not None


# --- the prompt -------------------------------------------------------------------------------

def build_messages(items: list[Item]) -> list[tuple[str, str]]:
    """The message prompt for one answer's items: statement, met or not, why, quotes. Nothing
    else about the answer or the student."""
    blocks = []
    for it in items:
        rows = [f'<item number="{it.key}">',
                f"Statement: {it.statement or '(no statement)'}",
                f"Result: {'met' if it.grade == 1 else 'not met'}",
                f"Why ({'the instructor' if it.by_you else 'the grader'}): {it.justification or '(no reason given)'}"]
        if it.quotes:
            rows.append("Quotes from the student's answer:")
            rows += [f'- "{q}"' for q in it.quotes]
        rows.append("</item>")
        blocks.append("\n".join(rows))
    user = _fill(USER_TEMPLATE, items="\n".join(blocks), numbers=", ".join(it.key for it in items))
    return [("system", SYSTEM_TEMPLATE), ("human", user)]


def cache_key(messages: list[tuple[str, str]], effort: str, model: str) -> str:
    blob = json.dumps(["message", model, effort, PROMPT_VERSION, messages], ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


async def call_once(model, messages: list[tuple[str, str]], attempts: int = 6) -> tuple[dict | None, str, dict]:
    """One structured call with backoff on rate limits and timeouts. Never raises. Returns
    the explanations by item number (or None), the error text, and the tokens used."""
    runnable = model.with_structured_output(MessageReply, method="json_schema", include_raw=True)
    last, usage = "unknown error", {}
    for attempt in range(attempts):
        try:
            out = await runnable.ainvoke(messages)
        except Exception as exc:  # provider errors vary; classify by name
            last = f"{type(exc).__name__}: {exc}"
            if type(exc).__name__ in _RETRYABLE and attempt < attempts - 1:
                await asyncio.sleep(min(60.0, 2 ** (attempt + 1) + random.random()))
                continue
            return None, last[:300], usage
        usage = _usage(out.get("raw"))
        parsed = out.get("parsed")
        if parsed is None:
            last = f"unparseable output: {out.get('parsing_error')}"
            continue
        return {str(n.item).strip(): n.explanation for n in parsed.items}, "", usage
    return None, last[:300], usage


# --- the saved messages -----------------------------------------------------------------------

def state(run) -> dict:
    if run.messages is None:
        run.messages = {"answers": {}, "job": None}
    return run.messages


def _record(run, rid: str) -> dict:
    return state(run)["answers"].setdefault(rid, {"items": {}, "opened": False, "edited": False})


def _stale(saved: dict, item: Item) -> bool:
    """The AI wrote this explanation for another grade than the item has now."""
    return saved.get("source") == "ai" and saved.get("for") != item.grade


def item_text(answer: Answer, item: Item, rec: dict | None) -> tuple[str, str]:
    """The explanation shown and exported for an item, and who wrote it (ai | you | code | "").
    The AI's words written for another grade are set aside: they would argue for that one."""
    saved = ((rec or {}).get("items") or {}).get(item.key) or {}
    if saved.get("source") == "you":
        return saved.get("text", ""), "you"
    if answer.no_answer and item.grade == 0:
        return NO_ANSWER_TEXT, "code"
    if _stale(saved, item):
        return "", ""
    return saved.get("text", ""), saved.get("source", "")


def needs_note(answer: Answer, item: Item, rec: dict | None) -> str:
    """Why this item needs the instructor's note, or ""."""
    saved = ((rec or {}).get("items") or {}).get(item.key) or {}
    text, source = item_text(answer, item, rec)
    if source == "code":
        return ""
    if item.grade is None:
        return UNGRADED
    if text:
        return ""
    if source == "you":
        return EMPTY
    if item.blocked:
        return item.blocked
    if _stale(saved, item):
        return STALE
    if saved.get("reason"):
        return saved["reason"]
    return EMPTY if saved else ""        # nothing written yet is not a note to add


def message_text(answer: Answer, rec: dict | None) -> str:
    return "\n".join(line(it.label, it.grade, item_text(answer, it, rec)[0]) for it in answer.items)


def targets(answer: Answer, rec: dict | None, mode: Literal["missing", "all"]) -> list[Item]:
    """The items of an answer the model writes now: in "missing" mode the ones with no
    explanation yet or written for another grade; in "all" mode every one it may write.
    Never one the instructor wrote."""
    out = []
    for it in answer.items:
        if not writable(answer, it):
            continue
        saved = ((rec or {}).get("items") or {}).get(it.key) or {}
        if saved.get("source") == "you":
            continue
        if mode == "all" or not saved.get("text") or saved.get("for") != it.grade:
            out.append(it)
    return out


def plan(run, bank, mode: Literal["missing", "all"]) -> list[tuple[Answer, list[Item]]]:
    answers = state(run)["answers"]
    out = []
    for a in answers_of(run, bank):
        items = targets(a, answers.get(a.response_id), mode)
        if items:
            out.append((a, items))
    return out


def estimate(run, bank, mode: Literal["missing", "all"], model: str, effort: str, price=None) -> dict:
    """What writing would cost: calls (one per answer), how many the cache answers, tokens
    (input counted from the prompts, about 4 characters a token; output about 60 a item)."""
    from ..grader.batch import _cost

    todo = plan(run, bank, mode)
    cache = store.cache()
    cached = chars = items = 0
    for _answer, its in todo:
        msgs = build_messages(its)
        if model and cache.get(cache_key(msgs, effort, model)) is not None:
            cached += 1
            continue
        chars += sum(len(text) for _, text in msgs)
        items += len(its)
    usage = {"input_tokens": chars // 4, "output_tokens": items * 60}
    cost = _cost(usage, price)
    return {"answers": len(answers_of(run, bank)), "calls": len(todo), "cached": cached,
            "new": len(todo) - cached, "items": sum(len(i) for _, i in todo),
            "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
            "cost": round(cost, 2) if cost is not None else None, "model": model, "effort": effort}


def edit(run, bank, rid: str, texts: dict[str, str]) -> None:
    """The instructor's own explanations for some items of an answer: theirs from now on."""
    answer = next((a for a in answers_of(run, bank) if a.response_id == rid), None)
    if answer is None:
        raise KeyError(rid)
    rec = _record(run, rid)
    grades = {it.key: it.grade for it in answer.items}
    for key, text in texts.items():
        if key not in grades:
            continue
        rec["items"][key] = {"text": " ".join((text or "").split()), "source": "you", "for": grades[key],
                             "dropped": 0, "reason": ""}
    rec["edited"] = True
    rec["opened"] = True


def mark_opened(run, rid: str) -> None:
    if rid in {c.response_id for c in run.cells.values()}:
        _record(run, rid)["opened"] = True


def view(run, bank, job_extra: dict | None = None) -> dict:
    answers = state(run)["answers"]
    out, opened, needing, written = [], 0, 0, 0
    for a in answers_of(run, bank):
        rec = answers.get(a.response_id)
        items = []
        for it in a.items:
            text, source = item_text(a, it, rec)
            items.append({"key": it.key, "label": it.label, "statement": it.statement, "grade": it.grade,
                          "ai_grade": it.ai_grade, "changed": it.changed, "text": text, "source": source,
                          "needs_note": needs_note(a, it, rec),
                          "dropped": (((rec or {}).get("items") or {}).get(it.key) or {}).get("dropped", 0)})
        is_open = bool(rec and rec.get("opened"))
        opened += is_open
        needs = any(i["needs_note"] for i in items)
        needing += needs
        written += bool(rec and any(i["source"] for i in items)) or a.no_answer
        out.append({"response_id": a.response_id, "problem_id": a.problem_id, "version": a.version,
                    "no_answer": a.no_answer, "items": items, "message": message_text(a, rec),
                    "opened": is_open, "edited": bool(rec and rec.get("edited")), "needs_note": needs})
    return {"run_id": run.id, "answers": out, "total": len(out), "opened": opened, "needs_note": needing,
            "written": written, "job": state(run).get("job"), "prompt_version": PROMPT_VERSION,
            **(job_extra or {})}


def details(run, bank) -> list[dict]:
    """One row per answer and item for the details file (one-time ids: the page maps them back)."""
    answers = state(run)["answers"]
    rows = []
    for a in answers_of(run, bank):
        rec = answers.get(a.response_id)
        for it in a.items:
            text, source = item_text(a, it, rec)
            rows.append({
                "response_id": a.response_id, "problem_id": a.problem_id, "item": it.key, "label": it.label,
                "statement": it.statement, "grade": it.grade, "ai_grade": it.ai_grade,
                "decided_by": "no answer" if a.no_answer and not it.changed else ("you" if it.changed else "AI"),
                "votes": it.votes, "confidence": it.confidence, "flags": " ".join(it.flags),
                "checked": it.checked, "your_justification": it.your_note, "ai_reason": it.ai_reason,
                "message_line": line(it.label, it.grade, text), "written_by": source,
                "needs_note": needs_note(a, it, rec),
            })
    return rows


# --- writing ----------------------------------------------------------------------------------

_TASKS: dict[str, asyncio.Task] = {}


def is_writing(run_id: str | None = None) -> bool:
    return any(not t.done() for rid, t in _TASKS.items() if run_id in (None, rid))


@dataclass
class Writer:
    """The message model for one job: its name, how to build it, who serves it, and how to
    take keys out of error texts."""

    name: str
    build: Callable[[str], Any]
    provider: str = ""
    effort: str = "low"
    parallel: int = 6
    scrub: Callable[[str], str] = field(default=lambda text: text)


def start_job(run, bank, writer: Writer, mode: Literal["missing", "all"], persist: Callable[[Any], None]) -> dict:
    todo = plan(run, bank, mode)
    job = {"status": "running", "mode": mode, "model": writer.name, "provider": writer.provider,
           "effort": writer.effort, "prompt_version": PROMPT_VERSION, "calls": len(todo), "done": 0,
           "cached": 0, "failed": 0, "error": None, "stop_kind": None, "started": time.time(),
           "finished": None, "usage": {"input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
                                       "cached_tokens": 0}}
    state(run)["job"] = job
    persist(run)
    task = asyncio.get_running_loop().create_task(_write(run, todo, writer, job, persist))
    _TASKS[run.id] = task      # keep a reference so the task is not garbage-collected
    return job


def cancel(run) -> dict | None:
    job = state(run).get("job")
    if job and job.get("status") == "running":
        job["status"] = "cancelled"
    return job


async def _write(run, todo: list[tuple[Answer, list[Item]]], writer: Writer, job: dict,
                 persist: Callable[[Any], None]) -> None:
    sem = asyncio.Semaphore(max(1, writer.parallel))
    cache = store.cache()
    generation = cache.generation
    repeated: dict[str, int] = {}
    last_save = time.time()
    model = None

    async def one(answer: Answer, items: list[Item]) -> None:
        nonlocal last_save
        async with sem:
            if job["status"] != "running":
                return
            msgs = build_messages(items)
            key = cache_key(msgs, writer.effort, writer.name)
            hit = cache.get(key)
            if hit is not None:
                notes, error = hit.get("items") or {}, ""
                job["cached"] += 1
            else:
                notes, error, usage = await call_once(model, msgs)
                for name, n in usage.items():
                    job["usage"][name] = job["usage"].get(name, 0) + n
                if notes is not None:
                    cache.put(key, {"items": notes}, bank=run.assessment_id, generation=generation)
            job["done"] += 1
            if notes is None:
                job["failed"] += 1
                error = writer.scrub(error)
                kind = failures.kind_of(error)
                if kind:
                    repeated[kind] = repeated.get(kind, 0) + 1
                    if repeated[kind] >= failures.STOP_AFTER and job["status"] == "running":
                        job["status"], job["stop_kind"], job["error"] = "error", kind, failures.SENTENCES[kind]
                elif not job["error"]:
                    job["error"] = error[:300]
                return
            rec = _record(run, answer.response_id)
            for it in items:
                saved = rec["items"].get(it.key) or {}
                if saved.get("source") == "you":        # edited by the instructor meanwhile
                    continue
                text, dropped = grade_free(notes.get(it.key, ""))
                reason = "" if text else (SPOKE_OF_GRADE if dropped else NOTHING_WRITTEN)
                rec["items"][it.key] = {"text": text, "source": "ai" if text else "", "for": it.grade,
                                        "dropped": dropped, "reason": reason}
            rec["written"] = time.time()
            if time.time() - last_save > 5:
                persist(run)
                last_save = time.time()

    try:
        model = writer.build(writer.effort)
        await asyncio.gather(*(one(a, its) for a, its in todo))
        if job["status"] == "running":
            job["status"] = "done"
    except Exception as exc:  # an unexpected bug, not a model error
        job["status"] = "error"
        job["error"] = writer.scrub(f"{type(exc).__name__}: {exc}")[:300]
    finally:
        job["finished"] = time.time()
        persist(run)
