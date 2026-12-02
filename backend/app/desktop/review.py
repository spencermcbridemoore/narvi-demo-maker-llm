"""The review rule (DESKTOP_PLAN.md section 5, decision 4) and what a review found.

* **Flagged:** an answer with an item below the vote threshold (80%: a 2-of-3 split) or with
  a hard flag, or one whose decision on an earlier run did not carry over because the item's
  wording changed (decision 5).
* **The review** holds every flagged answer, plus random unflagged answers spread across
  versions: at least R of them, and enough that the review reaches the larger of 10% of the
  answers and 30 answers. R defaults to 30. The random answers come first; the unit is one
  answer with all its items. A review keeps its seed, so it reopens with the same answers.
* **Most model errors are unanimous**, so confidence never flags them; the random part finds
  systematic misreadings, and what the instructor changes there estimates how many of the
  unchecked grades may be wrong.
* **Another sample:** more random answers that are not in the review yet (10% or 30, the larger).

Answers with no answer (0 on every item without a model call) are never reviewed.
The review is kept on the run (``Run.review``).
"""

from __future__ import annotations

import math
import random
import time

from ..grader.aggregate import flagged as cell_flagged
from ..grader.aggregate import model_final
from ..grader.sample import spread

THRESHOLD, SHARE, FLOOR, RANDOM = 0.8, 0.10, 30, 30


def answers_of(run) -> dict[str, list]:
    """The run's answers that the model graded: response id -> its cells."""
    out: dict[str, list] = {}
    for cell in run.cells.values():
        if "no_answer" in cell.flags:
            continue
        out.setdefault(cell.response_id, []).append(cell)
    return out


def compose(answers: list[tuple[str, str, bool]], seed: int, share: float = SHARE, floor: int = FLOOR,
            least_random: int = RANDOM) -> dict:
    """``answers`` = (response id, version, flagged). Returns the random part (spread across
    versions, in a fixed order) and the flagged part."""
    flagged = [rid for rid, _, f in answers if f]
    unflagged = [(rid, v) for rid, v, f in answers if not f]
    target = max(math.ceil(share * len(answers)), floor)
    n_random = min(len(unflagged), max(least_random, target - len(flagged)))
    version_of = {i: v for i, (_, v) in enumerate(unflagged)}
    picked = spread(list(version_of), version_of, n_random, seed)
    rng = random.Random(seed)
    rng.shuffle(picked)                     # random first, but not grouped by version
    return {"random": [unflagged[i][0] for i in picked], "flagged": flagged}


def build(run, versions: dict[str, str], seed: int, threshold: float = THRESHOLD, share: float = SHARE,
          floor: int = FLOOR, least_random: int = RANDOM) -> dict:
    """A new review of ``run`` (``versions``: response id -> version)."""
    answers = []
    for rid, cells in sorted(answers_of(run).items()):
        is_flagged = any(cell_flagged(c, threshold) or c.previous for c in cells)
        answers.append((rid, versions.get(rid, ""), is_flagged))
    parts = compose(answers, seed, share, floor, least_random)
    return {
        "seed": seed, "threshold": threshold, "share": share, "floor": floor, "least_random": least_random,
        "created": time.time(), "answers": len(answers),
        "rounds": [{"random": parts["random"], "flagged": parts["flagged"], "added": time.time()}],
    }


def more(review: dict, run, versions: dict[str, str]) -> list[str]:
    """Another random sample of answers not in the review yet: 10% of the answers or 30, the
    larger, spread across versions. Adds it as a new round and returns its answers."""
    inside = {rid for r in review["rounds"] for rid in r["random"] + r["flagged"]}
    rest = [rid for rid in sorted(answers_of(run)) if rid not in inside]
    n = min(len(rest), max(math.ceil(review["share"] * review["answers"]), review["floor"]))
    version_of = {i: versions.get(rid, "") for i, rid in enumerate(rest)}
    seed = review["seed"] + len(review["rounds"])
    picked = spread(list(version_of), version_of, n, seed)
    random.Random(seed).shuffle(picked)
    added = [rest[i] for i in picked]
    review["rounds"].append({"random": added, "flagged": [], "added": time.time()})
    return added


def order(review: dict) -> list[dict]:
    """Every answer of the review in the order it is checked: each round's random answers
    first, then its flagged ones."""
    out = []
    for n, r in enumerate(review["rounds"], start=1):
        out += [{"response_id": rid, "part": "random", "round": n} for rid in r["random"]]
        out += [{"response_id": rid, "part": "flagged", "round": n} for rid in r["flagged"]]
    return out


def estimate(review: dict, run, labels: dict[str, str]) -> dict:
    """What the random part says about the grades nobody checked: of the grades in checked
    random answers, how many the instructor changed (overall and per item), and so about how
    many of the unchecked grades may be wrong."""
    answers = answers_of(run)
    random_ids = [rid for r in review["rounds"] for rid in r["random"]]
    checked = [rid for rid in random_ids if answers.get(rid) and all(c.reviewed for c in answers[rid])]
    graded = changed = 0
    by_item: dict[str, int] = {}
    for rid in checked:
        for c in answers[rid]:
            mine = model_final(c)
            if mine is None:
                continue
            graded += 1
            if c.override is not None and c.override != mine:
                changed += 1
                key = c.instance_id.rsplit("#", 1)[-1]
                by_item[key] = by_item.get(key, 0) + 1
    unchecked = sum(1 for rid, cells in answers.items() for c in cells
                    if not c.reviewed and model_final(c) is not None)
    share = changed / graded if graded else None
    out = {"random_answers": len(random_ids), "checked_random": len(checked), "graded": graded,
           "changed": changed, "by_item": by_item, "share": share, "unchecked_grades": unchecked,
           "likely_wrong": round(share * unchecked) if share is not None else None, "sentence": ""}
    if not graded:
        return out
    pct = round(100 * share)
    text = f"You changed {changed} of {graded} grades in the random part ({pct}%)"
    if by_item:
        top = max(by_item, key=lambda k: by_item[k])
        if by_item[top] * 2 > changed or len(by_item) == 1:
            text += f", mostly {labels.get(top, 'item ' + top)}"
    text += "."
    if changed:
        text += (f" About that share of the {unchecked} unchecked grades may be wrong: about "
                 f"{out['likely_wrong']}.")
    else:
        text += " The unchecked grades are probably mostly right."
    if len(checked) < len(random_ids):
        text += f" ({len(random_ids) - len(checked)} random answers are not checked yet.)"
    out["sentence"] = text
    return out


def view(review: dict, run, labels: dict[str, str]) -> dict:
    answers = answers_of(run)
    items = order(review)
    for it in items:
        cells = answers.get(it["response_id"], [])
        it["checked"] = bool(cells) and all(c.reviewed for c in cells)
        it["changed_item"] = any(c.previous for c in cells)
    first = review["rounds"][0]
    n_random, n_flagged = len(first["random"]), len(first["flagged"])
    total = len(items)
    summary = (f"{total} answers: {n_random} picked at random, {n_flagged} with low confidence or a flag"
               + (f", {total - n_random - n_flagged} more in later samples" if total > n_random + n_flagged else "")
               + ".")
    return {"run_id": run.id, "summary": summary, "items": items,
            "checked": sum(1 for it in items if it["checked"]), "total": total,
            "random_done": all(it["checked"] for it in items if it["part"] == "random"),
            "estimate": estimate(review, run, labels),
            "settings": {k: review[k] for k in ("threshold", "share", "floor", "least_random", "seed")},
            "answers": review["answers"], "carried": run.carried}
