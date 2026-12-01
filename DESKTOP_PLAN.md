# Desktop grader: plan

Proposed 2026-11-24 and agreed with every default on 2026-11-30. This file is the spec for the
desktop grader. Update it when a decision changes; do not let it drift. The web grader's plan is
[GRADER_PLAN.md](GRADER_PLAN.md), and [GRADER.md](GRADER.md) describes what is built.

- **Status:** Phase 1 (the shell) is built on branch `desktop-p1-shell` (section 14) and
  waits for the owner's gate.
- **Each phase:** its own branch off `grader-mvp`, one PR into `grader-mvp`, runnable with tests
  at the end, and the owner's OK before the next. Ask before every commit, push and PR. Nothing
  here touches the server: the web grader on Jetstream2 stays as it is.

## 1. Goal

A standalone version of the rubric grader for instructors, running entirely on their own Windows
PC. Student data never leaves the PC except inside the model calls. It is built on the existing
grader (`backend/app/grader`, `frontend/src/grader`), not rewritten. Binary rubric items only.

## 2. Packaging (decision 1)

**The Python backend bundled with PyInstaller (one folder), and the built UI in a native window**
(pywebview on Edge WebView2, which comes with Windows 11 and current Windows 10). The default
browser is the fallback inside the same build: used when WebView2 is missing, or with `--browser`.
A zip for the pilot; a per-user installer that needs no admin rights in Phase 6. If antivirus
flags the PyInstaller exe on test PCs, the fallback layout is Python's own signed `pythonw.exe`
plus our code: the same app. Unsigned for the pilot (SmartScreen warns on the first run) until a
code-signing certificate is available.

Not chosen: an Electron or Tauri shell with Python beside it (a second toolchain to maintain, for
no gain in reuse), and a rewrite in TypeScript (it would throw away the Python core).

**The local lock**, in the window and in the browser alike:
- The API listens only on 127.0.0.1, at a random port.
- Every API request carries a random token made at launch. The window opens the page with the
  token after `#`, which is never sent to the server; the page keeps it in `sessionStorage`.
- A request that names another host (DNS rebinding) or comes from another page's origin is
  refused. There is no CORS, and the page's Content-Security-Policy lets it talk only to itself.
- One copy runs at a time per Windows user, because two would write the same files. Starting it
  again brings the running one forward.

Without the lock, any web page the instructor opens could call the local API, spend their key or
read grades.

## 3. Reused, added, new

**Reused, behaviour unchanged.**
- Backend: banks, items and responses (`model.py`); the rubric lifecycle (`rubric.py`: check,
  hash, approve and unlock, revisions, the rubric copy); the grading call and its prompts
  (`grade.py`; the prompt version stays `21999e7c82`); vote counting (`aggregate.py`: confidence,
  hard flags, the NA rule); runs (`runner.py`: parallel calls, cache, resume, cancel, overrides);
  `store.py`; the rubric YAML reader; `agreement.py`; the API routes.
- UI: `csv.ts` (file recognition, Canvas HTML to text with LaTeX kept, name stripping, one-time
  ids, export into the original file), `Rubric.tsx`, and the grid and drawer in `Results.tsx`.
- From `batch.py`: `spread()` (a sample spread across versions), the prices and the estimate, and
  reasoning auto-detection. They move to a shared module; the batch output stays identical.

**Additions to shared code.** The web app and batch behave as now, and their tests keep passing.
- A run can name its answers (the sample) and its model (provider, model, effort); both are
  recorded on the run. Today the model is set for the whole process.
- A run stops after repeated errors of one kind (bad key, usage limit, unknown model) with one
  plain sentence. Today every remaining call fails one by one.
- A grade can carry the instructor's justification and a "reviewed" mark, saved like overrides.
- `csv.ts` reads human grades (`rubric_1..N`) for agreement. A rubric can be saved back as YAML.
- A host can switch drafting off (the desktop's first version) and say why grading cannot start.

**New, desktop only.**
- `backend/app/desktop/`: the launcher (port, token, data folder, window or browser, one copy at
  a time; from Phase 2 it keeps the PC awake while grading and asks before closing during a run);
  the server (the grader routes, the desktop routes, the built UI, the lock; no DemoBuilder,
  LangGraph or CopilotKit; never reads `.env`); later `providers.py`, `settings.py`, `review.py`,
  and `messages.py` with its own prompt and prompt version.
- UI: a desktop entry with its own small bundle, and the screens in section 4. The web UI keeps
  its look and steps.
- Build: a lean requirements file, the PyInstaller spec, a build script in Windows PowerShell 5.1,
  and later the installer script.

The sample cache key stays as it is (model name, effort, prompt version, exact messages, vote
number), so the desktop can reuse the batch tool's cached answers. That gives a free fidelity
check in Phase 4.

## 4. Screens

0. **Settings.** Opens on first launch, then from a gear.
   - Add a provider: UCF Orion (UCF's gateway, `https://api-gateway.it.ucf.edu/portkey/v1`, filled
     in), Azure OpenAI (endpoint, API version, deployment names), or an OpenAI-compatible server
     such as vLLM. A key box.
   - **Test connection**, in three stages: reach the address; check the key is accepted by listing
     the models (free; Portkey's list is grouped by `@group`); one tiny strict-JSON grading call on
     a made-up answer, which also finds out whether the model takes a reasoning effort. Results in
     plain words ("This group needs UCF's private gateway", "This key reached its usage limit").
   - The grading model, effort, votes and parallel calls; an optional message model and its
     effort; the review numbers; the data folder and "Delete all data".
1. **Load.** The explanations CSV, and the rubric YAML if there is one: versions, answers, how
   many have no answer, whether human grades were found. Names to strip in the side box.
2. **Rubric.** Today's Rubric step: upload the YAML, or type items and specifications. New: Save
   as YAML.
3. **Sample.** A slider from 5 to 30 answers (default 10), spread across versions, an estimate,
   Grade sample. Each answer shows its text with the quotes highlighted; each item Credit or No
   credit, the votes and the AI's reasoning (every vote on a click). With human grades, also the
   human grade, a match mark and a summary per item in words ("agree on 41 of 50 grades; AI
   stricter on 7, more generous on 2"). Edit rubric, then "Same answers again" (only changed items
   cost anything) or "New sample". A history of the rounds. **Grade all** opens once the current
   rubric revision has had a sample round.
4. **Grade all.** An estimate from the sample's measured tokens and speed, the revision it grades
   with, progress, cancel.
5. **Review.** For example "64 answers: 30 picked at random, 34 with low confidence or a flag".
   The random ones come first. One answer at a time with every item: a grade switch, a
   justification box, Checked. After the random part, an estimate: "you changed 9 of 150 grades
   (6%), mostly item 1; about that share of the unchecked grades may be wrong."
6. **Next step.** Change the rubric and re-grade everything; review another sample (10% or 30, new
   answers only); or write messages and export.
7. **Messages and export.** Write messages (with an estimate). A list per answer: its grades and
   message, both editable; "needs your note" where a changed grade has no matching justification.
   After a confirmation, **Save graded export** through a Save dialog: `<export>_ai.csv` next to
   the original, every row and column as in the file, grades in `rubric_1..N`, the messages in one
   new column, and an optional details file.

## 5. The review rule (decision 4)

- **Flagged:** an item below the vote threshold (80%, so a 2-of-3 split) or with a hard flag.
- **The review** holds every flagged answer, plus random unflagged answers spread across versions:
  at least R of them, and enough that the review reaches the larger of 10% of answers and 30
  answers. R defaults to 30. The random answers come first; the unit is one answer with all its
  items.
- **Why the random part:** most model errors are unanimous (75-85% in our tests), so confidence
  never flags them; the random part finds systematic misreadings. An item the AI gets wrong on 10%
  of answers shows up among 30 random answers 96% of the time (at 5%: 79%). On Q7, at least 12 of
  15 models got item 1 wrong on 64 of 144 answers; 30 random answers would show about 13.
- The threshold, the 10%, the 30 and R are settings. A review keeps its seed, so it reopens with
  the same answers.

## 6. Student messages (decisions 6 to 8)

- One message per answer, covering every item, written to the student ("you"), one or two
  sentences per item.
- Code writes "earned" or "not earned" for each item; the model writes only the explanation, so
  it cannot change a grade.
- The model sees the item statement (not its specifications), the final grade, and the
  justification with its quotes (the instructor's where they edited it). Not the whole answer,
  and no ids.
- A grade the instructor changed, with no justification that matches it, is marked "needs your
  note".
- Export after a confirmation; the screen counts how many messages were opened. Messages go into
  one new column, `feedback`, in `<export>_ai.csv`.

## 7. What stays on the PC

| Data | Where | Leaves the PC? |
|---|---|---|
| The export you load | Where it is; read by the window, never changed | No |
| Cleaned answers, problem texts, rubric | Data folder (banks) | One answer, its problem text and one item per grading call |
| Human grades | Data folder, as reference grades | No; a test checks they never reach a prompt |
| Votes, reasons, quotes, your changes, review marks | Data folder (runs, cache) | Justifications and quotes go to the message model when you ask for messages |
| Messages | Data folder until export | No |
| Original ids | Not stored; worked out again from your export file at export, as now | No |
| Settings | `settings.json`, without keys | No |
| Keys | Windows Credential Manager | Only as the sign-in header to that provider |
| Logs | Data folder: problems only, no answer text, keys removed | No |

The data folder is `%LOCALAPPDATA%\RubricGrader\`. The app makes no other connections: no fonts
or scripts from the internet, no telemetry, no update checks. Portkey requests carry Portkey's
"do not track" header (`x-portkey-debug: false`), which keeps request and response bodies out of
its logs; whether UCF's workspace logs them anyway is a question for UCF IT.

## 8. Keys

- Stored with Python's `keyring`, which on Windows writes to Credential Manager: one credential
  per provider, encrypted for the Windows user.
- Typed once in Settings. A key crosses the locked local connection once and is never sent back;
  the screen shows "Key saved", Replace and Remove.
- Never written to settings, runs, logs or the screen. Error texts are scrubbed of the key before
  they are saved; a test uses a fake provider error that repeats the key.
- The desktop never reads `.env` or environment variables for keys. The repository's `.env` stays
  for the web app and batch.
- The owner pastes real keys; tests use fake keys and an in-memory key store.
- Limit: any program running as the same Windows user can read Credential Manager.

## 9. Phases

| Phase | Builds | Tests | Gate (the owner checks) |
|---|---|---|---|
| **0** | The branch from `grader-mvp`; this file; a pointer in GRADER_PLAN.md. No code. | — | The owner approves the commit. |
| **1 Shell** | Launcher, desktop server, lock, data folder, one copy at a time, desktop UI entry, lean requirements, PyInstaller build. Grading says a model provider comes next; AI drafting is off. | Only grader and desktop routes exist (no `/agent`); a missing token, a foreign host or a foreign origin is refused; files go only to the data folder; `.env` is never read; existing tests unchanged; the built app starts, loads its page, answers with its token, and exits with its window. | The owner starts the built app, loads Q7 and its rubric, and sees its versions and answer counts. |
| **2 Providers** | Settings, providers, Credential Manager, the three-stage Test, a model per run, stopping on repeated errors, key scrubbing, a generic User-Agent, keep awake and confirm close while grading. | A fake server: model lists, strict JSON, 401, 403, 412 and 429 replies; the key absent from every file, log and API reply; a run that hits the usage limit stops with a sentence and keeps its answers; prompt version unchanged. Real, if a key works: under 10 calls on made-up answers. | The owner saves a key, Test lists the models, Credential Manager shows the entry, and 3 Q7 answers grade through it. |
| **3 Sample** | Slider and spread, sample rounds, reasoning, quotes, agreement, the edit loop, the round history, the "sample first" stop, Save as YAML. | The spread is even and repeatable; a sample grades exactly its answers; after one item is edited only that item is called again; agreement equals `agreement.stats`; human grades never reach a prompt; YAML round-trip. Real: two 10-answer Q7 rounds, about 180 calls. | Two rounds with an edit between them; agreement per item changes as expected. |
| **4 Review** | Full run with an estimate, the review rule and screen, the estimate after review, the three choices, decisions carried over where the item and answer are unchanged. | Size-rule edge cases (few answers, all flagged, none flagged); the random part never empty; the same set after reopening; carry-over only for unchanged items. Offline, no calls: replay the rule on the batch runs for Q7 and Q6, counting how many model errors it would show. Fidelity: Q7's 144 human-graded answers match the batch report for gpt-5-mini (67%, kappa 0.37), every call served from a copy of the batch cache. | The owner grades Q7, reviews, changes some grades and tries each choice. |
| **5 Messages** | The message module and prompt, the message model setting, the message screen, export with messages, the details file. | A message never states a grade code did not write; a changed grade without a matching justification is marked; no ids or names in message prompts; export round-trip (only `rubric_N` and the message column change). Real: about 10 messages. | The owner exports Q7 with messages and opens it in Excel. |
| **6 Install** | Per-user installer, Start-menu entry, an uninstall that keeps data unless asked, a short instructor guide, a GRADER.md section. | Install and uninstall on the owner's PC; a clean run in Windows Sandbox (turning it on is a Windows feature change: ask first) or on a second PC; Q6 end to end as the held-out question. | The owner installs from the installer and grades Q6. |

Development rules for every phase: real student files never enter git (check them by counts only,
never print answer text); fixtures are made up; before each commit, leak-scan every changed file
against the real data.

## 10. Decisions (agreed 2026-11-30: every default)

1. **Packaging:** section 2. Unsigned pilot until a code-signing certificate is available.
2. **The rubric during sample rounds:** a sample round locks the rubric as a revision, as any run
   does, and "Edit rubric" starts the next revision. No hard stop of the web app is relaxed. One
   new stop: no full grading until the current revision has had a sample round, also when
   re-grading after a change (that costs only the changed items on the sample answers).
3. **Sample:** 10 answers by default; after an edit, the same answers by default, and a new sample
   is one click. When the export has human grades, the sample comes from rows that have them.
4. **Review:** section 5, with R = 30, random answers first, one answer with all its items as the
   unit.
5. **Re-grade:** the instructor's changed grades and justifications carry over where the item's
   wording and the answer are unchanged. For a changed item the old decision is shown and the
   answer goes back to review.
6. **Messages may restate the rubric item's statement, not its specifications.** Second person,
   one or two sentences per item.
7. **Message review:** not every message has to be opened; the instructor confirms after reading,
   and the screen counts how many were opened.
8. **Export:** one new column, `feedback`, in `<export>_ai.csv`.
9. **Orion:** UCF's gateway (`https://api-gateway.it.ucf.edu/portkey/v1`), where every model group
   the grader uses answers, off campus and on the VPN (section 11); Portkey's "do not track" header on every request; the rest waits on UCF
   IT (section 11).
10. **vLLM:** any reachable OpenAI-compatible address; a warning when it is plain `http`.
11. **AI rubric drafting:** off in the first version, so only grading and messages call a model.
12. **Figures:** not in v1. The app says how many figures the export names and that the grader
    cannot see them.
13. **Name:** "Rubric Grader" for the window, the data folder and the Credential Manager entries.

## 11. Open, waiting on others

- UCF IT: whether the Orion workspace logs request bodies anyway; whether Orion is approved for
  student work; the key's usage limit. *Answered 2026-11-30:* UCF's gateway works now, off campus
  too. It has a valid certificate, every model group answers through it (Azure OpenAI, Azure AI,
  Claude, the GPU cluster, Gemini), and strict-JSON grading worked there on `gpt-5.4-mini`,
  Llama 3.3 70B and Claude Haiku 4.5 (one made-up answer each). Portkey's public address still
  reaches only the Gemini group. On the UCF VPN the gateway's name points to its private address
  (172.24.94.118), which has the same valid certificate; there Azure OpenAI, Azure AI, Claude and
  Gemini answer, but the GPU cluster (Gemma) fails every time ("fetch failed ... other side
  closed"), though it works off campus. None of the grader's models run there; still worth
  reporting to UCF IT.
- A code-signing certificate (UCF, or a paid signing service).
- How messages reach Canvas: through the same tool that made the export?
- How an instructor's PC would reach vLLM on the H100s (campus only, an SSH tunnel).

## 12. Testing without a valid key (agreed 2026-11-24)

- A fake provider server on the PC, one per request style. Azure:
  `/openai/deployments/<deployment>/chat/completions?api-version=...` with an `api-key` header.
  Portkey: `Authorization: Bearer` or `x-portkey-api-key`, models named `@group/model`.
  OpenAI and vLLM: `Authorization: Bearer`, plain model names. It checks the request's shape and
  its strict `json_schema`, and returns made-up verdicts and failures. Used by the automated tests.
- A dummy key against the real service: each failure means something different. A connection or
  certificate error means the address is not reachable (as UCF's gateway was until late November
  2026); 401 (Portkey code 03): reached, bad key; 403 "Public access is disabled": that model group
  is not on this route (Portkey's public address, for every group but Gemini);
  412 (code 04): the usage cap; Cloudflare 1010: the client was blocked by how it identifies
  itself (send a proper, generic User-Agent).
- A few real replies on the made-up question are recorded, then replayed in tests.

## 13. Not in the first version

Data cleaning, non-binary items, several questions at once, figures, AI rubric drafting,
auto-update, and Mac.

## 14. Phase 1 as built (2026-11-30)

How to build and start it is in GRADER.md, "Desktop grader".

**New files.**
- `backend/app/desktop/`: `home.py` (the data folder, and the process settings made before
  the grader is imported), `instance.py` (one copy at a time), `server.py` (the lock, the
  desktop's routes, the built UI), `launcher.py` (port, token, window or browser, smoke test),
  `__main__.py`.
- `desktop/run.py` (start from the source tree; the built app's entry point),
  `desktop/RubricGrader.spec` (PyInstaller, one folder, no console), `desktop/build.ps1`
  (environment, UI, PyInstaller, smoke test, zip).
- `frontend/desktop.html`, `frontend/src/desktop/` (the page, the launch token, the desktop's
  own routes), `frontend/vite.desktop.config.ts` and `frontend/.env.desktop` (the build into
  `frontend/dist-desktop`, `npm run build:desktop`).
- `backend/requirements-desktop.txt` and `requirements-desktop-build.txt`, installed into
  `.venv-desktop` at the repository root.
- A `desktop` entry in `.claude/launch.json` for development (port 8766, a browser you open
  yourself, data in `scratch/desktop-dev`).

**Changes to shared code**, all switched off in the web app and the CLI:
- `app/config.py` does not read `.env` when `GRADER_DESKTOP=1`.
- `draft.DRAFTING_OFF` and `runner.GRADING_OFF` hold the sentence that refuses drafting or
  grading in a host that sets them; then `draft.options` offers nothing, and drafting, pasted
  material, "let the AI fill gaps" and runs are refused with that sentence. `/health` says
  `drafting` and `grading_off`, and builds no model while grading is off.
- The UI hides the AI drafting tools when `/health` says drafting is off, and the Grade step
  shows `grading_off`. Every request carries the launch token once the desktop page has set it;
  the two downloads that were plain links (Problem Info CSV, predictions.csv) are fetched with
  it there. The web app's requests and links are as before.

**Decided while building.**
- The running copy writes its port and launch token to `instance.json` in the data folder, so
  that a second start can bring it forward (in the browser, after its tab was closed, too). Only
  programs running as the same Windows user can read it, as with Credential Manager.
- The model libraries are pinned to the versions the batch tool's comparisons ran on
  (`langchain-openai` 1.3.2, `openai` 2.43.0).
- The window allows text selection and zooming (pywebview turns both off by default), and
  downloads (CSV exports and templates): pywebview then asks where to save each one, in a
  Save dialog that starts in the Downloads folder.
- The build script calls `npm.cmd`: in Windows PowerShell, `npm` runs npm's `npm.ps1`, which
  re-reads the command line and garbles the arguments.
- A built app writes nothing to a console; its log is `logs\desktop.log` in the data folder.
- The Content-Security-Policy is strict (no inline scripts or styles), and the built page
  breaks none of it.

**Checked.**
- Backend tests: 142 passed, 4 skipped (15 new in `tests/test_desktop.py`: the token, another
  host, another origin, the page without a token, only the grader's and the desktop's routes,
  grading and drafting refused with their sentences, the web app unchanged, data only in the
  data folder, `.env` never read and API keys dropped, one copy at a time, the server in its
  thread). Frontend: 20 tests (6 new: the launch token, the header, the token-aware download).
- The build: a 46.7 MB folder, a 25.2 MB zip. The built app's smoke test passes (its window
  loads the page, the page reaches the API with its token, a request without it gets 401).
  A second start brings the running copy forward and quits; after the first copy is killed,
  the next start takes over.
- In a browser, with the made-up `chen_like` fixtures: the page without the token says it must
  be opened by the grader; with it, the address loses the token, the files load (2 versions,
  4 answers, 3 rubric items), no AI tools show, the Problem Info CSV download goes through the
  lock, the Grade step says grading needs a model provider, "Quit the grader" stops the server,
  and nothing reaches `%LOCALAPPDATA%\RubricGrader`.

**Not checked yet:** the file picker and downloads inside the window itself (the owner's gate,
with Q7), and a PC other than the owner's.
