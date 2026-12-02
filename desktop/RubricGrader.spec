# PyInstaller spec for the desktop grader (DESKTOP_PLAN.md). Build it with desktop\build.ps1,
# which builds the UI first (frontend\dist-desktop) and checks the result with --smoke-test.
#
# One folder, not one file: it starts faster, and one-file builds unpack themselves into a
# temporary folder on every start, which antivirus programs distrust more. No console window.
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent      # the repository
BACKEND = ROOT / "backend"
UI = ROOT / "frontend" / "dist-desktop"

if not (UI / "desktop.html").is_file():
    raise SystemExit("The desktop UI is not built: run npm run build:desktop in frontend first.")

a = Analysis(
    [str(ROOT / "desktop" / "run.py")],
    pathex=[str(BACKEND)],
    datas=[
        (str(UI), "ui"),                                                    # the page (launcher.ui_dir)
        (str(BACKEND / "app" / "grader" / "prompts"), "app/grader/prompts"),  # read next to the code
        (str(BACKEND / "app" / "desktop" / "prompts"), "app/desktop/prompts"),  # the message prompt
    ],
    # uvicorn loads its loop, protocol and lifespan parts by name.
    hiddenimports=collect_submodules("uvicorn"),
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="RubricGrader",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="RubricGrader")
