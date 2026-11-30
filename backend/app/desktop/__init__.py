"""The desktop grader: the rubric grader on the instructor's own Windows PC.

    cd backend
    python -m app.desktop [--browser] [--data-dir DIR]

The plan is DESKTOP_PLAN.md at the repository root. Student data never leaves the PC
except inside the model calls.

    home.py       where the data lives (%LOCALAPPDATA%\\RubricGrader), and the process
                  settings that must be in place before the grader is imported
    instance.py   one copy at a time per Windows user
    server.py     the local API: the grader's routes, the desktop's own and the built UI,
                  behind the lock (127.0.0.1 only, a launch token, no other host or origin)
    launcher.py   picks a port and a token, starts the server, opens the window (or the
                  browser), and stops everything when the window closes

Only launcher.py and server.py import the grader, and the launcher does so after
``home.prepare``: the grader then never reads the repository's .env.
"""

APP_TITLE = "Rubric Grader"
VERSION = "0.1.0"
