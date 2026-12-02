"""The desktop grader's settings: ``settings.json`` in the data folder, never a key.

    providers   each model provider: its kind, address, and what the last Test found
                (the models it lists, which of them take a reasoning effort)
    grading     the grading model (provider and model), its effort, votes per item and
                parallel calls: what the Grade step starts with
    review      the review rule's numbers (threshold, 10%, 30, R)
    messages    the model that writes student messages (provider, model, effort); empty
                means the grading model, at low effort

Keys live in Windows Credential Manager (keys.py), never here.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

FILE_NAME = "settings.json"
EFFORTS = ("minimal", "low", "medium", "high")

Kind = Literal["orion", "azure", "openai"]


class Provider(BaseModel):
    id: str
    kind: Kind
    name: str = ""
    address: str = ""                       # the base address; for Azure, the resource's endpoint
    api_version: str = ""                   # Azure only
    deployments: list[str] = Field(default_factory=list)    # Azure only: the names typed in
    models: list[str] = Field(default_factory=list)         # what the last Test listed
    reasoning: dict[str, bool] = Field(default_factory=dict)  # model -> takes a reasoning effort (Test)
    tested: float | None = None             # when the last Test passed every stage


class Grading(BaseModel):
    provider_id: str = ""
    model: str = ""
    effort: str = "minimal"
    votes: int = Field(3, ge=1, le=9)
    parallel: int = Field(6, ge=1, le=32)


class Review(BaseModel):
    """The review rule's numbers (review.py): the vote threshold below which an item is
    flagged, and the size of the review: the larger of share x answers and floor, with at
    least ``least_random`` random answers."""

    threshold: float = Field(0.8, ge=0.5, le=1.0)
    share: float = Field(0.10, ge=0.0, le=1.0)
    floor: int = Field(30, ge=0, le=1000)
    least_random: int = Field(30, ge=1, le=1000)


class MessageModel(BaseModel):
    """The model that writes student messages (messages.py). An empty provider and model mean
    the grading model's; the effort defaults to low (used only by models that take one)."""

    provider_id: str = ""
    model: str = ""
    effort: str = "low"


class Settings(BaseModel):
    version: int = 1
    providers: list[Provider] = Field(default_factory=list)
    grading: Grading = Field(default_factory=Grading)
    review: Review = Field(default_factory=Review)
    messages: MessageModel = Field(default_factory=MessageModel)

    def provider(self, provider_id: str) -> Provider | None:
        return next((p for p in self.providers if p.id == provider_id), None)

    def new_id(self, kind: str) -> str:
        taken = {p.id for p in self.providers}
        if kind not in taken:
            return kind
        n = 2
        while f"{kind}-{n}" in taken:
            n += 1
        return f"{kind}-{n}"


_ID = re.compile(r"^[a-z]+(-\d+)?$")


def valid_id(provider_id: str) -> bool:
    return bool(_ID.match(provider_id or ""))


class SettingsFile:
    """``settings.json`` in a folder, or settings in memory only when there is no folder."""

    def __init__(self, folder: Path | str | None):
        self.path = Path(folder) / FILE_NAME if folder else None
        self._lock = threading.Lock()
        self._memory = Settings()

    def load(self) -> Settings:
        with self._lock:
            if self.path is None:
                return self._memory.model_copy(deep=True)
            try:
                return Settings.model_validate(json.loads(self.path.read_text(encoding="utf-8")))
            except FileNotFoundError:
                return Settings()
            except (OSError, ValueError, ValidationError):
                # Unreadable: start again from the defaults, keeping the old file beside it.
                try:
                    os.replace(self.path, self.path.with_suffix(".unreadable.json"))
                except OSError:
                    pass
                return Settings()

    def save(self, settings: Settings) -> None:
        with self._lock:
            if self.path is None:
                self._memory = settings.model_copy(deep=True)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
