"""Model call failures that repeat on every call, and the sentence that says so.

A bad key, a used-up key, a model the provider does not know or a model group this
address does not serve fails every call the same way. ``runner.execute`` stops a run once
the same kind has failed ``STOP_AFTER`` times, instead of failing every remaining call one
by one; the answers graded so far stay cached. Other failures (rate limits, timeouts, one
odd reply) are retried by ``grade.grade_once`` and never stop a run.

The kinds are read from the error text a failed call leaves on its sample
("PermissionDeniedError: Error code: 403 - {...}"): the status code the OpenAI client
puts there, and a few words providers use.
"""

from __future__ import annotations

import re

STOP_AFTER = 3

_STATUS = re.compile(r"Error code: (\d{3})")
_REASONING = re.compile(r"reasoning[_ ]effort|reasoning is not supported|does not support reasoning", re.I)

# The kinds that repeat on every call, and the sentence a stopped run shows.
SENTENCES = {
    "bad_key": "Grading stopped: the provider did not accept the key (401). Check or replace the "
               "key, then start again; the answers graded so far are kept.",
    "usage_limit": "Grading stopped: the key reached its usage limit (412). The answers graded so far "
                   "are kept; starting again once the limit is raised or reset costs only the rest.",
    "private_route": "Grading stopped: this model group is not available at this address (403, "
                     "\"Public access is disabled\"). For UCF Orion, use UCF's gateway, "
                     "https://api-gateway.it.ucf.edu/portkey/v1; the answers graded so far are kept.",
    "no_access": "Grading stopped: the key may not use this model (403). Choose another model or "
                 "ask for access, then start again; the answers graded so far are kept.",
    "unknown_model": "Grading stopped: the provider does not know this model (404). Check its name "
                     "(or the Azure deployment name), then start again; the answers graded so far are kept.",
    "no_reasoning": "Grading stopped: this model does not take a reasoning effort. Test the "
                    "connection again so the grader can find that out, then start again.",
}


def status_of(error: str) -> int | None:
    found = _STATUS.search(error or "")
    return int(found.group(1)) if found else None


def classify(status: int | None, text: str = "") -> str | None:
    """The kind of a failure that repeats on every call, or None for any other failure."""
    text = text or ""
    if status == 401:
        return "bad_key"
    if status == 412 or "usage limit" in text.lower():
        return "usage_limit"
    if status == 403:
        return "private_route" if "public access is disabled" in text.lower() else "no_access"
    if status == 404:
        return "unknown_model"
    if status == 400 and _REASONING.search(text):
        return "no_reasoning"
    return None


def kind_of(error: str | None) -> str | None:
    """The kind of the failure a sample's error text records, or None."""
    if not error:
        return None
    return classify(status_of(error), error)
