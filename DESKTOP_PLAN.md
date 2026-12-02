# Desktop grader: plan

Proposed 2026-11-24 and agreed with every default on 2026-11-30. This file is the spec for the
desktop grader. Update it when a decision changes; do not let it drift. The web grader's plan is
[GRADER_PLAN.md](GRADER_PLAN.md), and [GRADER.md](GRADER.md) describes what is built.

- **Status:** Phases 1 to 4 (the shell, providers, sample rounds, review; PRs #11 to #15) are
  merged into `grader-mvp` (sections 14 to 17). Phase 5 (messages) is built on branch
  `desktop-p5-messages` (section 18); its gate waits for the owner.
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


## 15. Phase 2 as built (2026-11-30)

How to start it and set up a provider is in GRADER.md, "Desktop grader".

**New files.**
- `backend/app/desktop/providers.py`: the three kinds (UCF Orion, Azure OpenAI, any
  OpenAI-compatible server), the chat model built by the web app's factory with the key passed
  in, the generic User-Agent (`RubricGrader/<version>`), Portkey's `x-portkey-debug: false` on
  every Orion request, the plain-http warning, and the three-stage Test connection.
- `backend/app/desktop/keys.py`: keys in Windows Credential Manager through `keyring` (one
  credential per provider, "Rubric Grader: <provider id>"); an in-memory store for tests and
  `--memory-keys`; `scrub`, which takes every key this process has handled out of a text, and a
  log filter that does the same for every log line.
- `backend/app/desktop/settings.py`: `settings.json` in the data folder (providers, what each
  last Test found, the grading model, effort, votes and parallel calls; never a key).
- `backend/app/desktop/routes.py`: the Settings routes (`/desktop/api/settings`,
  `/settings/grading`, `/providers`, `/providers/{id}`, `/providers/{id}/key`,
  `/providers/{id}/test`) and `DesktopModels`, which tells the grader's runner which model to
  grade with.
- `backend/app/grader/failures.py`: the failures that repeat on every call (401 bad key, 412
  usage limit, 403 "Public access is disabled", other 403, 404 unknown model, 400 that refuses a
  reasoning effort), read from a failed call's error text, and the sentence for each.
- `frontend/src/desktop/Settings.tsx` (the screen) and the Settings calls in `desktop.ts`.
- Tests: `backend/tests/test_desktop_providers.py` (25), `frontend/src/desktop/desktop.test.ts` (2).

**Changes to shared code** (the web app and batch behave as before; their tests pass unchanged):
- `llm/factory.py` `_build` takes an explicit `api_key` (used as given, never read from the
  environment; Azure then takes its endpoint and API version from the block too), and passes
  `default_headers` and `max_retries` when a block has them.
- `grader/runner.py`: `MODEL_HOST` replaces Phase 1's `GRADING_OFF`. A host that sets it
  chooses the model when a run starts, or says why grading cannot start ("No model provider is
  set up yet ..."); without it (web app, batch), runs use the grade role's model as before.
  `RunConfig` gains `model` and `provider`, filled in by the host; a run records `provider` and
  `stop_kind`. The cache key is unchanged (model name, effort, prompt version, messages, vote;
  prompt version `21999e7c82`), so Orion runs share answers with batch `--profile orion` runs of
  the same "@group/model". The host's model is built once per run; error texts pass through the
  host's `scrub` before they are kept.
- A run stops once one repeating kind has failed 3 times (`failures.STOP_AFTER`): status
  `error`, the kind in `stop_kind`, its sentence in `error`. Answers already graded stay in the
  cache, so starting again costs only the rest. This holds in the web app and batch too, where
  a used-up key used to fail every remaining call one by one.
- `grade.grade_once` takes an optional chat model (the host's, already set to its effort).
- `grader/api.py` `/health` asks the runner for the model name and for `grading_off`.
- `GraderApp.tsx`: the desktop shell can add a Settings button, open Settings first, set what
  the Grade step starts with, and ask before the browser tab closes while grading. The Grade
  step's "cannot start" sentence gets an "Open Settings" button there. The web app passes none
  of it and looks as before.

**The Settings screen.** On first launch (no provider yet) it opens by itself; later the gear
in the header opens it. The default is one box: paste the UCF Orion key, "Save and test" (the
address, UCF's gateway, is filled in under a fold). Each provider shows "Key saved" with Replace
and Remove key (a key is never shown or sent back), its address under a fold, Test connection
with the three stages in words, and Remove this provider. Below it, the grading model: Orion's
models grouped by `@group`, Azure's deployment names, or a typed name. The side box ("More
settings"): add an Azure OpenAI, OpenAI-compatible or second Orion provider; reasoning effort,
votes per item and parallel calls; where the data folder is.

**Decided while building.**
- A successful Test with no grading model chosen yet makes the tested model the grading model
  (gpt-5.4-mini on Orion, the first deployment on Azure), so the default path is: paste the key,
  Save and test, grade.
- Whether a model takes a reasoning effort: the last Test's finding, else the batch tool's guess
  from the name (gpt-5*, gpt-6*, o-series). Test tries with an effort when the guess says so and
  again without one if the provider refuses it.
- The Test's grading call uses the grader's real prompts on a made-up problem, item and answer
  (`providers.SAMPLE_*`), never student data.
- A request body the desktop server cannot read is answered with the field names only: FastAPI's
  own reply repeats what was sent, which may hold a key.
- Azure stage 2 lists the resource's models (`/openai/models`), which proves the key; Azure has no
  data-plane list of deployments, so the grader uses the names typed in.
- Keep awake: while a run grades, a thread of the launcher holds `SetThreadExecutionState`
  (system required; the screen may still turn off) and lets go when grading ends. Closing the
  window during a run asks first ("Grading is still running ... Close the grader anyway?"); in
  the browser, the page asks through `beforeunload`.
- `--memory-keys` (development and demos): keys in memory only, Credential Manager untouched. The
  `desktop` entry in `.claude/launch.json` uses it.
- The smoke test also checks that the Credential Manager backend loads in the built app (it
  writes nothing).

**Checked.**
- Backend tests: 167 passed, 4 skipped (25 new). The fake provider server (one request style per
  kind) checks paths, headers (`api-key` for Azure, Bearer otherwise, `x-portkey-debug: false`
  and the User-Agent), strict `json_schema` with exactly the verdict's fields, and
  `reasoning_effort` only where the model takes one. Covered: models listed and grouped, 401,
  403 "Public access is disabled", 404 (model and Azure deployment), 412, 429 (at the model list,
  and once at a grading call, which is retried), an address that does not answer, reasoning
  found out, a run on the chosen model with every vote served again from the cache, a run that
  hits the usage limit after 2 answers and stops with its sentence (starting again costs only the
  rest), runs stopped by a bad key, a private route and an unknown model. Every error the fake
  sends repeats the key; no file in the data folder, no log line and no API reply holds it.
  Frontend: 22 tests.
- In a browser with the made-up `chen_like` bank and the fake provider: Settings opens first;
  after saving, Test shows its three stages; the grading model is chosen; the Grade step runs
  12 grades through the fake provider and Results opens; the key is in no file of the data folder.
- Real, through UCF's gateway (off campus), on the made-up answer only: Test passed all three
  stages on `@aoai-general/gpt-5.4-mini` (reasoning effort found), `@aif-general/Llama-3.3-70B-Instruct`
  (no reasoning effort) and `@aif-general-anthropic/claude-haiku-4-5-20251001`; "Key accepted.
  87 models in 5 groups." A fake key there got 401 (Portkey code 03), shown in plain words.
  9 calls in all (5 of them free model lists).
- The build: a 46.9 MB folder, a 25.4 MB zip; the smoke test passes (the page reaches the API
  with its token, a request without it is refused, the key store loads). Credential Manager
  through the desktop's own environment: a throwaway entry was saved as "Rubric Grader:
  zz-selftest", read back, listed by `cmdkey /list`, and deleted.

**Not checked yet:** the keep-awake and close prompt inside the built window during a real run;
Azure and vLLM against real servers.

**The owner's gate (2026-11-30): passed.** The key was saved from the built window, Credential
Manager shows "Rubric Grader: orion", and Q7 graded through Orion (`@aoai-general/gpt-5.4-mini`,
163 calls, none failed, then cancelled); the key is in no file of the data folder. Q7 has 20
versions and the Grade step caps answers per version only, so a run of exactly 3 answers waits for
Phase 3's sample.

## 16. Phase 3 as built (2026-11-30)

**New files.**
- `backend/app/grader/sample.py` (shared): `spread` (moved from `batch.py`, which imports it, so
  `batch.spread` and the batch output are unchanged); `eligible` and `pick` (the answers of a
  round); `agreement` (a run against the human's grades, item by item, with
  `agreement.stats` and a sentence); `rubric_yaml` (the shared rubric as a rubric YAML file).
- `frontend/src/grader/Sample.tsx`: the Sample step.
- Tests: `backend/tests/test_desktop_sample.py` (9), one more in `frontend/src/grader/csv.test.ts`.

**Changes to shared code** (the web app and batch behave as before; their tests pass unchanged):
- Human grades. A responses file's `rubric_1` .. `rubric_N` columns (0 or 1) are read into
  `Response.human` as reference grades; `rubric_item` and the like are not grade columns. In the
  browser, `prepareExplanations` sends an explanations export's `rubric_N` columns with the
  answers (and says so); every other column still stays in the browser. `build_messages` never
  reads `human`, and a test checks that no grade column reaches a request.
- `RunConfig` gains `kind` ("full" or "sample"), `response_ids` and `seed`; `runner.select_pairs`
  narrows a run to its named answers. `runner.estimate` counts a run's calls and how many the
  cache already answers, for the model a run started now would use.
- `runner.SAMPLE_FIRST`: a host that sets it (the desktop) refuses a full run until the rubric as
  it is now (its hash) has had a finished sample round (decision 2). The web app sets nothing.
- New routes: `POST /grader/api/sample` (pick a round's answers), `POST /runs/estimate`,
  `POST /runs/{id}/cells` (several grades with every vote), `GET /runs/{id}/agreement`,
  `GET /assessments/{id}/rubric.yaml`. `/health` says `sample_first` and the sample sizes.
- UI: where `/health` says `sample_first`, the steps are Problem, Rubric, Responses, **Sample**,
  **Grade all**, Review & export; Grade all says why it waits and links to Sample. The Rubric
  step's side box gains "Save as rubric file (YAML)". `RunProblem` shows a stopped run's own
  sentence (Phase 2) instead of "an unexpected problem".

**The Sample step.** A slider from 5 to 30 answers (default 10, at most what is there), with the
number of calls. "Grade a sample of 10" picks answers spread across versions: from answers with
a human's grades when the file has them, never left out, unknown-version or no-answer ones. Each
round shows, per answer, its text with the quotes the winning votes relied on highlighted, and per
item the AI's grade, the votes, the human's grade with a match mark, and the AI's reason (every
vote on a click). With human grades, a summary in words: "AI and human: agree on 16 of 20 grades;
AI stricter on 2, more generous on 2", then per item. "Edit rubric" goes to the Rubric step;
"Same answers again" shows what it costs now ("30 new calls" after one item changed, "all from
the cache" when nothing did); "New sample of N" uses answers no earlier round used while there are
enough. The side box holds votes per item and the history of rounds (revision, answers, status,
time), each one opens. Grade all opens once the current rubric has had a finished round.

**Decided while building.**
- "Had a sample round" is judged by the rubric's hash, not its revision number: approving an
  unchanged rubric again needs no new round.
- A new sample prefers answers no earlier round of the bank used, then tops up from the rest, so
  repeated rounds widen what has been checked.
- The run of a round records its answers and seed, so "Same answers again" grades exactly them.
- A rubric file holds one rubric: a bank with a rubric per version is pointed to the Problem Info
  CSV instead; versions' own wording and weights are not in the file, and the screen says so.

**Checked.**
- Backend tests: 176 passed, 4 skipped (9 new): human grades read from `rubric_N` columns (not
  `rubric_item`); the prompt identical with and without them; the spread even and repeatable; the
  pick (human-graded first, left out / no answer never, new answers first, topped up); the YAML
  round-trip (quotes, colons, outlines with sub-points, units); a rubric per version refused; and
  through the desktop's API with the fake provider: a full run refused until a sample round, the
  estimate, a round grading exactly its answers, no grade column in any request, agreement equal to
  `agreement.stats` per item, every vote returned, the full run allowed, refused again after an
  edit, the same answers again calling only the changed item (4 of 8 calls; the requests carry the
  new wording), a new sample avoiding the first round's answers, the round history, and Save as
  YAML. Frontend: 23 tests.
- In a browser with a made-up bank (2 versions, 2 items, 12 answers with human grades) and the
  fake provider: the six steps, Grade all waiting with its sentence, a 10-answer round (60 calls)
  with agreement in words, highlighted quotes, match marks and every vote; after an item was
  reworded, "Same answers again (30 new calls)" and Grade all locked; the round then cost 30
  calls with 30 votes from the cache, and Grade all opened.
- The real Q7 export has `rubric_1` .. `rubric_5`, matching its rubric's 5 items, with grades on
  165 of 250 rows (counts only): a 10-answer round there is 150 calls, and after a one-item edit
  the same answers cost 30 (the plan's "about 180").
- The build: a 47 MB folder, a 25.4 MB zip; the smoke test passes.

**The owner's gate (2026-12-01): passed.** Two 10-answer Q7 rounds on `@aoai-general/gpt-5.4-mini`
with a rubric edit between them: round 1 (revision 1) 150 votes, 15 of them already cached from
Phase 2's gate run; round 2 (revision 2) 150 votes, 120 from the cache, so 30 new calls (the
changed item); none failed. The key is in no file of the data folder.

## 17. Phase 4 as built (2026-12-01)

**New files.**
- `backend/app/desktop/review.py`: the review rule (section 5): `compose` (the random part,
  spread across versions and shuffled, and the flagged part), `build` (a run's review, kept on
  the run with its seed), `more` (another sample of new answers), `estimate` (what the random part
  says about the unchecked grades) and `view`.
- `frontend/src/desktop/Review.tsx`: the Review screen with the Next step choices.
- Tests: `backend/tests/test_desktop_review.py` (14).

**Changes to shared code** (the web app and batch behave as before; their tests pass unchanged):
- A grade carries the instructor's `justification`, a `reviewed` mark and `previous` (their
  decision on an earlier run when the item's wording changed since), saved with the run like
  overrides. `POST /grader/api/runs/{id}/decide` sets an answer's grades (None: the AI's grade
  stands), justifications and checked mark in one call.
- `aggregate.model_final` (the model's grade before any decision) and `aggregate.flagged` (low
  confidence or a hard flag, whatever was decided since).
- `RunConfig.carry_over` (the desktop sends it for Grade all): a full run takes the decisions of
  the bank's last full run where the answer's text (its fingerprint) and the item's wording (the
  runs' rubric copies) are unchanged; for a changed item it keeps only `previous`, and the answer
  is flagged for review (decision 5). `Run.carried` counts both; `Run.review` holds the review.
- `POST /runs/estimate` adds the last sample round's measured seconds and tokens per call, and
  from them about how long and (for models with a price) how much grading everything takes.
- UI: where the server asks for a sample first, the steps are Problem, Rubric, Responses, Sample,
  Grade all, **Review**, Results & export; a finished full run opens Review. Grade all shows the
  estimate ("6 new model calls (60 come from the cache), about a second and under $0.01, measured
  on the last sample round").
- Desktop: `/desktop/api/review/{run}` (open: made once, then the same), `/review/{run}/more`,
  `PUT /desktop/api/settings/review`; Settings' side box gains the review numbers (threshold
  80%, 10%, 30, R = 30), stored in `settings.json`.

**The Review screen.** "64 answers: 30 picked at random, 34 with low confidence or a flag", a
progress bar and a dot per answer (amber ring: flagged; green: checked). One answer at a time: its
text with the AI's quotes highlighted; per item the statement, the AI's grade and votes, a
Credit / No credit switch, the AI's reason (every vote on a click), the earlier decision when the
item was reworded, and a box for the instructor's own words; "Checked, next", Back, Skip for now.
Once random answers are checked: "You changed 9 of 150 grades in the random part (6%), mostly
Item 1. About that share of the 1,200 unchecked grades may be wrong: about 72." Next step: Change
the rubric and grade again (decisions carry over), Review another sample (new answers, 10% or 30),
Export (the Results screen; student messages come with Phase 5).

**Decided while building.**
- Answers whose decision did not carry over (a reworded item) count as flagged: they are reviewed
  with the flagged answers.
- The estimate compares the AI's own grade with the instructor's only on checked random answers,
  and applies that share to the grades nobody checked (all random answers come from unflagged
  answers, as the unchecked ones do).
- A review keeps the numbers it was made with; changed settings apply to the next run's review.
- Carry-over needs the same answer text, not only the same one-time id (ids start again at S001
  with every upload).

**Checked.**
- Backend tests: 190 passed, 4 skipped (14 new): the size rule (many answers, few, all flagged,
  none flagged, more flagged than the target), the random part never empty when unflagged answers
  exist, spread and repeatable by seed, flags (low confidence, a hard flag, a reworded item; never
  no-answer); through the API with the fake provider: Grade all's estimate with the measured speed,
  a review that reopens with the same answers (also read back from disk), decisions with
  justifications and checked marks, the estimate's numbers and sentence, undo, no other sample
  once every answer is in, sample rounds not reviewable, another sample with only new answers,
  carry-over (kept for the unchanged item; only `previous` for the reworded one, whose answers go
  back to review; nothing without `carry_over`), and nothing kept when the answer text changed.
  Frontend: 23 tests.
- Offline replay of the rule on the batch tool's runs (counts only, 200 seeds each;
  `scratch/grading-runs/Graded_Written_Responses/review-replay.md`, git-ignored). On the 144
  human-graded Q7 answers, gpt-5-mini: 30 random + 89 flagged answers; the review shows about 197
  of the model's 235 errors (84%): 155 in the flagged part and about 42 (33-50) in the random part.
  The random part estimates 28% (25-31%) of the unchecked grades wrong; the true share is 31%.
  Across 18 runs on Q7 (some partial) and 12 on Q6, where grades were left unchecked, the
  estimate lands within 8 points of the true share, usually within 4 and more often a little low;
  the review shows 41% to 100% of the errors, depending on how many answers a model flags.
- Fidelity: Q7's 144 human-graded answers uploaded as the page does (its own `csv.ts`), graded
  through the desktop's API with an Azure `gpt-5-mini` provider at an address where nothing
  listens and a copy of the batch cache: all 2,160 calls from the cache, none failed, prompt
  `21999e7c82`; agreement 0.6736, kappa 0.3668, 181 too strict, 54 too generous over 720 grades,
  exactly the batch report's numbers.
- In a browser with the made-up bank and the fake provider: Grade all's estimate, the run, Review
  opening by itself (11 random answers), a changed grade with a note, Checked, the estimate
  sentence and the next answer.
- The build: a 47 MB folder, a 25.4 MB zip; the smoke test passes.

**The owner's gate (2026-12-01): partly done; committed at the owner's request for testing by
the advisor and others.** A fresh Q7 bank: a 5-answer sample round (75 calls), then Grade all on
`@aoai-general/gpt-5.4-mini`: 3,405 calls (373 from the cache), none failed. Its review: 30
random and 161 flagged answers of 227 (116 with a 2-to-1 split on some item, 45 only with a quote
not found word for word in the answer). The owner checked 21 answers (105 grades) and changed
none. **Not checked yet:** changed grades and the estimate they give, Review another sample, and
Change the rubric and grade again (carry-over) in the built app; the owner found the flagged
answers hard to judge as borderline, because the card does not say which item was flagged or
why (a follow-up).

**Follow-up (2026-12-01, branch `desktop-p4-flag-reasons`): why an answer is in the review.** The
Review card now says it: "Picked at random: nothing flagged it", or "Flagged because: Item 1: the
votes split 2 to 1, a quote the AI used is not in the answer; Item 2: ...". Each flagged item gets
an amber edge and its reasons in words (a split, a tie, a failed vote, a quote not found, credit
without a quote, an answer that speaks to the grader, a reworded item), with the quotes that are
not found in the answer listed. `frontend/src/desktop/flags.ts` (4 tests in `flags.test.ts`); the
fake provider gained two made-up models for it (one unsure, one that misquotes). Checked in a
browser with those models: 11 flagged answers, each with its reasons. Frontend 27 tests, backend
190 passed / 4 skipped; build and smoke test pass.

## 18. Phase 5 as built (2026-12-02)

**New files.**
- `backend/app/desktop/messages.py`: what each item's explanation is written from
  (`answers_of`), the message prompt (`build_messages`), one call per answer (`call_once`, strict
  JSON: one explanation per item number), the guard that keeps grades out of the model's words
  (`grade_free`), "needs your note" (`needs_note`), the instructor's own words (`edit`), the
  writing job (`start_job`, cached and stopped after repeated failures like a grading run), the
  screen's view and the details rows.
- `backend/app/desktop/prompts/message_system.txt` and `message_user.txt`: the message prompt.
  Its version (`messages.PROMPT_VERSION`, `a32fbdf8e8`) is its own; the grading prompt stays
  `21999e7c82`.
- `frontend/src/desktop/Messages.tsx`: the Messages & export screen.
- Tests: `backend/tests/test_desktop_messages.py` (14), `frontend/src/desktop/messages.test.ts`
  (1), one more in `frontend/src/grader/csv.test.ts`.

**Changes to shared code** (the web app and batch behave as before; their tests pass unchanged):
- `Run.messages`: a host's messages and the job that wrote them, kept with the run like
  `Run.review`, and left out of run summaries and headers (`GET /runs` and `GET /runs/{id}` do not
  carry them).
- `csv.ts` `gradedExport` takes an optional extra column (the messages, `feedback`) and returns
  each row's id as it is in the file, for the details file. Without the extra column it writes
  exactly what it wrote before.
- `GraderApp.tsx`: a host can add a Messages screen (`Shell.messages`); the desktop's steps are
  then Problem, Rubric, Responses, Sample, Grade all, Review, **Messages & export**, Results.
  Review's last choice became "Write messages and export".

**Desktop routes.** `PUT /desktop/api/settings/messages` (the message model); `GET
/desktop/api/messages/{run}`, `POST .../estimate`, `.../write` (the missing ones, or all again),
`.../cancel`, `PUT .../answer` (the instructor's words), `POST .../opened`, `GET .../details`;
`POST /desktop/api/export/choose` and `/export/save` (the window's own Open and Save dialogs).

**How a message is made.** One call per answer, for the items the model may write. Per item the
model is told the statement (not its specifications), "met" or "not met", why (the instructor's
words where they wrote some in Review, else the reason of the AI's winning vote), and the quotes
from the answer that are found in it word for word. It is never told the problem, the whole
answer, an id or a name; an answer's ids are taken out of any reason before it is sent. Code then
writes each line, `Item 1 (earned): <explanation>`, from the final grade; a sentence of the
model's that talks about earning, credit, points, a score or a grade is left out (the screen says
so). A no-answer row gets "No answer was submitted." from code, with no call.

**Needs your note** (an amber mark; the item's line then says only earned or not earned): a grade
the instructor changed without saying why (the model is not asked: the AI's reason argues for the
other grade); an item with no grade; an item the model wrote nothing for, or whose words were all
left out; and an item whose grade changed after its words were written (those words are set
aside: they would argue for the old grade). Words the instructor types are theirs and are never
written over.

**The Messages & export screen.** "Write 227 messages" with the estimate beside it (calls, how
many come from the cache, tokens in, the cost where the model has a price); progress and Cancel;
then the list: one row per answer with its grades (an asterisk on a changed one), the start of its
message, "needs your note" and "opened". A row opens to every item's statement, a Credit / No
credit switch, the explanation (editable), and the message as the student will read it; opening a
row counts it as opened. Filters: all, needs your note, not opened. Save graded export: choose your
export file (in the window, its own Open dialog, so the copy can go next to it), optionally a
details file, then a confirmation ("You opened 31 of 227 messages. 4 still need your note ...")
and the window's Save dialog, which starts in the export's folder with `<export>_ai.csv`. In the
browser, the file is chosen and saved as downloads. The side box: Write all again, the message
model, Results.

**Settings.** Settings' side box gains "Message model": the provider (default: the grading
model's), the model (default: the grading model), the effort (default: low).

**Export.** Every row and column of the file as it is; the grades in `rubric_1..N` (filled where
the export has them, as Q7's does, added where it does not); the messages in one new column,
`feedback`, one line per item. The file is written as UTF-8 with a byte-order mark, so Excel reads
accents and symbols. The details file (`<export>_ai_details.csv`, beside it) has one row per answer
and item: the id as in the file, ItemID, item, statement, grade, the AI's grade, who decided,
votes, confidence, flags, checked, your justification, the AI's reason, the message line, who
wrote it, and what still needs a note. The original ids are worked out again in the window from
the export, as in the web app; the export file is read for the page and the copy written where the
instructor chooses, and neither is kept by the grader. A file open in Excel cannot be written:
the screen says so in words.

**Decided while building.**
- Identical message prompts share one cached answer (two answers with the same grades, reasons
  and quotes get the same explanations).
- pywebview's WinForms file dialogs run on the calling thread, and a WinForms dialog needs the
  window's own thread: `launcher.WindowFiles` hands the call to it, so the dialog is modal to the
  window.
- The message model's effort applies only to models that take one (as grading).

**Checked.**
- Backend tests: 204 passed, 4 skipped (14 new): code writes every grade and each line matches the
  run's final grade; a model that states grades (and wrong ones) has those sentences left out; a
  model that skips an item leaves a note; a changed grade without words is marked and not sent,
  with the instructor's words sent instead where they exist; a grade changed after writing sets
  the old words aside; the instructor's words are never written over; no id, problem text or whole
  answer in any message request, and no specification, external id or unfound quote in a built
  prompt; the message prompt version is pinned and differs from the grading one (unchanged);
  writing stops after repeated usage-limit failures; messages wait for a full run; the export
  dialogs (open, cancel, save with a BOM, the details file beside it, a page's name used only as a
  suggestion, the file never kept, a locked file said in words, no dialogs without a window); the
  web app has no message routes and run lists carry no messages. Frontend: 29 tests (2 new: the
  export round-trip, where only `rubric_N` and `feedback` change, and a second export over the
  first changes nothing; the details file by original id).
- In a browser with a made-up bank and the fake provider: the eight steps, Write 11 messages (3
  from the cache), a row opened and counted, a grade changed (its old words set aside, "needs your
  note"), a note typed and saved (0 need a note), the message model in Settings.
- The window's Open and Save dialogs, from source in a window of its own (a throwaway data
  folder): each opened modal to the window through the API and closed again.
- Real, through UCF's gateway: 10 messages on made-up answers (one problem, two items) with
  `@aoai-general/gpt-5.4-mini` at low effort: 10 calls in 2.4 s, 5,559 tokens in and 1,037 out,
  none failed, no sentence left out for talking about a grade; the changed grade without words
  was marked.
- The real Q7 export through `gradedExport` with made-up grades and messages (counts only, in a
  test that was not kept): 250 of 250 rows line up, the five original columns unchanged, the
  existing `rubric_1..5` filled and only `feedback` added.
- The build: a 47 MB folder, a 25.5 MB zip, the message prompt inside it; the smoke test passes.

**The owner's gate:** export Q7 with messages and open it in Excel (GRADER.md, "Desktop grader").
