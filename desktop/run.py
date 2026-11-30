"""Start the desktop grader: from the source tree, and as the built app's entry point.

    .venv-desktop\\Scripts\\python.exe desktop\\run.py [--browser] [--data-dir DIR]

The options are the launcher's (backend/app/desktop/launcher.py).
"""

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):      # the built app has the grader inside it
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.desktop.launcher import main  # noqa: E402

raise SystemExit(main())
