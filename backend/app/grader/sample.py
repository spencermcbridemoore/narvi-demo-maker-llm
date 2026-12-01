"""Sample rounds (DESKTOP_PLAN.md section 4, step 3): a few answers spread across versions,
graded before everything else, compared with a human's grades where the file has them.

    spread      n rows spread across versions as evenly as possible, chosen reproducibly
                (the batch tool's --sample uses it too)
    pick        the answers of a sample round
    agreement   a run's grades against the human's, item by item, in words
    rubric_yaml the bank's rubric written back as a rubric YAML file (judgment, rubrics)

A sample round is a run with ``kind="sample"`` and its answers named in the run
(``RunConfig.response_ids``). Grading the same answers again after an edit costs only the
changed items: every other call is answered from the cache.
"""

from __future__ import annotations

import random

import yaml

from .agreement import stats
from .aggregate import is_no_answer
from .model import SHARED, Assessment, text_fingerprint

MIN_SAMPLE, MAX_SAMPLE, DEFAULT_SAMPLE = 5, 30, 10


def spread(indices: list[int], version_of: dict[int, str], n: int, seed: int) -> list[int]:
    """``n`` rows spread across versions as evenly as possible, chosen reproducibly."""
    rng = random.Random(seed)
    by: dict[str, list[int]] = {}
    for i in indices:
        by.setdefault(version_of[i], []).append(i)
    order = sorted(by)
    rng.shuffle(order)
    for v in order:
        rng.shuffle(by[v])
    out: list[int] = []
    while len(out) < n and any(by.values()):
        for v in order:
            if by[v] and len(out) < n:
                out.append(by[v].pop())
    return sorted(out)


def eligible(assessment: Assessment) -> tuple[list[int], bool]:
    """Positions of the answers a sample may hold, and whether only those with a human's
    grades are used. Left out, version unknown or no answer: never. When some answers come
    with a human's grades, the sample comes from those (decision 3)."""
    ok = [i for i, r in enumerate(assessment.responses)
          if not r.excluded and r.problem_id and not is_no_answer(r.text)]
    graded = [i for i in ok if assessment.responses[i].human]
    return (graded, True) if graded else (ok, False)


def pick(assessment: Assessment, n: int, seed: int, avoid: set[str] | None = None) -> dict:
    """The answers of a sample round: ``n`` of them spread across versions, from answers not
    in ``avoid`` (earlier rounds) while there are enough, topped up from the rest."""
    pool, human_only = eligible(assessment)
    n = max(0, min(n, len(pool)))
    version_of = {i: assessment.responses[i].problem_id for i in pool}
    avoid = avoid or set()
    fresh = [i for i in pool if assessment.responses[i].id not in avoid]
    chosen = spread(fresh, version_of, n, seed)
    if len(chosen) < n:
        rest = [i for i in pool if i not in set(chosen)]
        chosen = sorted(chosen + spread(rest, version_of, n - len(chosen), seed + 1))
    return {
        "response_ids": [assessment.responses[i].id for i in chosen],
        "seed": seed,
        "available": len(pool),
        "human_only": human_only,
        "repeated": sum(1 for i in chosen if assessment.responses[i].id in avoid),
    }


def agreement(run, assessment: Assessment) -> dict:
    """The run's grades against the human's, item by item: the numbers of
    ``agreement.stats`` and a sentence such as "agree on 41 of 50 grades; AI stricter on 7,
    more generous on 2". Only answers whose text is the one that was graded count."""
    responses = {r.id: r for r in assessment.responses}
    graded = run.response_fingerprints or {}
    labels = {c.key: c.label for c in assessment.criteria}
    per_item: dict[str, list[tuple[int, int]]] = {}
    for cell in run.cells.values():
        r = responses.get(cell.response_id)
        if r is None or cell.final is None or (graded and graded.get(r.id) != text_fingerprint(r.text)):
            continue
        key = cell.instance_id.rsplit("#", 1)[-1]
        if key in r.human:
            per_item.setdefault(key, []).append((r.human[key], cell.final))
    items = []
    for key in sorted(per_item, key=lambda k: (len(k), k)):
        s = stats(per_item[key])
        items.append({"key": key, "label": labels.get(key, f"Item {key}"), **s, "sentence": sentence(s)})
    every = [pair for pairs in per_item.values() for pair in pairs]
    total = stats(every)
    return {"items": items, "overall": {**total, "sentence": sentence(total)} if every else None}


def sentence(s: dict) -> str:
    n = s["n"]
    if not n:
        return "No grades to compare."
    agree = round(s["agree"] * n)
    word = "grade" if n == 1 else "grades"
    if agree == n:
        return f"agree on all {n} {word}"
    return (f"agree on {agree} of {n} {word}; AI stricter on {s['too_strict']}, "
            f"more generous on {s['too_generous']}")


# --- the rubric as a YAML file ---------------------------------------------------------

class _Dumper(yaml.SafeDumper):
    pass


def _text(dumper, value: str):
    # Lines with sub-points stay on their own lines, as the reader expects them.
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _text)


class NotOneRubric(Exception):
    """The bank has a rubric per version, which one YAML file cannot hold."""


def rubric_yaml(assessment: Assessment) -> tuple[str, str]:
    """The rubric every version shares, as a rubric YAML file (``judgment: binary``,
    ``rubrics``: ``id``, ``item``, ``specifications``), and a note about what the file
    leaves out ("" when nothing). Raises ``NotOneRubric`` when there are no shared items."""
    shared = [c for c in assessment.criteria if c.problem_id == SHARED]
    if not shared:
        raise NotOneRubric(
            "This bank has a rubric per version, and a rubric file holds one rubric. Download the "
            "rubric as a Problem Info CSV instead (side box).")
    entries = []
    for c in shared:
        entry: dict = {"id": int(c.key) if c.key.isdigit() else c.key, "item": c.text.strip()}
        specs = [s.strip() for s in c.specifications if s.strip()]
        if specs:
            entry["specifications"] = specs
        entries.append(entry)
    text = yaml.dump({"judgment": "binary", "rubrics": entries}, Dumper=_Dumper, sort_keys=False,
                     allow_unicode=True, width=100)
    own = sorted({c.problem_id for c in assessment.criteria if c.problem_id != SHARED})
    weights = [c for c in shared if c.points != 1]
    notes = []
    if own:
        notes.append(f"{len(own)} {'version has' if len(own) == 1 else 'versions have'} its own wording "
                     "of some items; the file holds only the shared rubric.")
    if weights:
        notes.append("A rubric file has no weights: every item is worth 1 when it is read back.")
    return text, " ".join(notes)
