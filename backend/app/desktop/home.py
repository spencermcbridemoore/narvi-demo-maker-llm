"""Where the desktop grader keeps its data, and the process settings it needs before the
grader is imported.

The data folder (``%LOCALAPPDATA%\\RubricGrader`` unless another is given):

    data\\       the grader's banks, runs and sample cache (GRADER_DATA_DIR)
    logs\\       the desktop's own log: problems only, never answer text
    webview\\    the window's storage (WebView2's profile: the page's localStorage)
    instance.*  the one-copy-at-a-time lock and where the running copy can be reached
    settings.json  providers and grading choices, never a key (keys: Credential Manager)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

FOLDER_NAME = "RubricGrader"


@dataclass(frozen=True)
class Home:
    root: Path

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def webview(self) -> Path:
        return self.root / "webview"


def default_root() -> Path:
    base = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / FOLDER_NAME


def prepare(root: Path | str | None = None) -> Home:
    """Set this process up as the desktop grader, and make its folders. Must run before
    anything imports ``app.config`` (the grader does):

    * GRADER_DESKTOP=1 keeps the repository's .env out: the desktop's keys live in the
      Windows credential store only, never in a file;
    * the grader's data goes to the data folder;
    * LLM_PROFILE names no profile of models.yaml, whose profiles read their keys from
      the environment, so a model built from one fails at once instead of using a key
      from somewhere else;
    * API keys inherited from the environment are dropped from this process.
    """
    home = Home(Path(root).resolve() if root else default_root())
    for folder in (home.data, home.logs, home.webview):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ["GRADER_DESKTOP"] = "1"
    os.environ["GRADER_DATA_DIR"] = str(home.data)
    os.environ["LLM_PROFILE"] = "desktop"
    for name in [n for n in os.environ if n.upper().endswith(("API_KEY", "_KEY", "_TOKEN"))]:
        del os.environ[name]
    return home
