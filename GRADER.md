# Rubric Grader (MVP)

A second tool that lives inside DemoBuilder for now, sharing its Azure access,
config and deployment. It grades free-text student responses against **binary**
rubric items (credit 1 / no credit 0). Each item is graded *k* times. The
majority vote is the grade, and how strongly the votes agree is the confidence.
A teacher reviews the uncertain or flagged items, and everything exports as CSV.

It works on **one problem bank at a time**: one problem, in one or more isomorphic
versions. By default the versions **share one rubric**, and a version can word an
item its own way where it needs to; a bank whose versions came with different items
keeps a rubric per version. A rubric can be written by hand, read from a rubric file,
or drafted by AI; an AI draft is a proposal, and nothing in it is used until you
accept it. The
plan for the round that follows the MVP is in [GRADER_PLAN.md](GRADER_PLAN.md);
this file describes what is built.

- UI: `/grader` (same SPA as DemoBuilder, lazy-loaded)
- API: `/grader/api/*` (`backend/app/grader/api.py`)
- Code: `backend/app/grader/` (self-contained; only imports `app.config` and `app.llm`,
  so it can move to its own repo by copying the package)

## Run locally

```
python run.py                 # DemoBuilder + grader, same as always
# open http://localhost:5173/grader
```

To use the worked example, unzip the handoff kit so this path exists (it stays out
of git and out of Docker images):

```
grader_kit/rubric_grader_handoff/data/instances.csv
```

## Desktop grader (in progress)

The same grader as a Windows app that runs entirely on the instructor's PC: its own
window, a local server that only that window can use, and the data in
`%LOCALAPPDATA%\RubricGrader`. The plan and its phases are in
[DESKTOP_PLAN.md](DESKTOP_PLAN.md). Built so far: the shell (Phase 1: loading the files
and the rubric step work as in the web app) and model providers (Phase 2: Settings, keys in
Windows Credential Manager, Test connection, grading with the chosen model). AI drafting
is off. Phase 3 adds sample rounds, Phase 4 the review, Phase 5 the messages to students and
the graded export.

**Sample** (the step before "Grade all"): grade a few answers first, spread across the
versions (5 to 30, default 10; from the answers with a human's grades when the export has
`rubric_1..N` columns). Each answer shows its text with the quotes the AI relied on
highlighted, each item's grade, votes and reasons, and the human's grade with a match mark;
a summary says how far the AI and the human agree, item by item. Edit the rubric, then
"Same answers again" (only changed items cost anything; the button says how many calls)
or "New sample". Grade all opens once the rubric as it is now has had a sample round. The
Rubric step's side box can save the rubric as a rubric file (YAML).

**Review** (after "Grade all"): every answer with a low-confidence item or a flag, plus
random unflagged answers (at least 30; together at least 10% of the answers or 30), the
random ones first, because most of the AI's mistakes are unanimous and only a random look
finds them. One answer at a time, with why it is there (picked at random, or which items
flagged it and why: a split vote, a quote not found in the answer, ...): switch a grade,
say why in your own words, Checked. After
the random part the screen says what share of grades you changed and so about how many of
the unchecked grades may be wrong. Then: change the rubric and grade again (your decisions
carry over where the item and the answer are unchanged), review another sample of new
answers, or export. The review numbers are in Settings' side box.

**Messages & export** (after Review): one message per answer, to the student, a line per
item. The grader writes "earned" or "not earned" from the final grade; the AI writes only a
sentence or two on why, from the reason (your own words where you wrote some in Review) and
the quotes found in the answer. It never sees the whole answer, the problem, an id or a name,
and a sentence of its that talks about a grade is left out. "Write 227 messages" shows the
calls and tokens first. Open any answer to change a grade or the words; "needs your note"
marks an item whose grade you changed without saying why, or whose grade changed after its
words were written. The screen counts how many messages you opened (you need not open them
all). **Save graded export**: choose your export file (the window's own Open dialog), then,
after a confirmation, the Save dialog offers `<export>_ai.csv` next to it: every row and
column as in your file, the grades in `rubric_1..N`, the messages in one new column,
`feedback`, and optionally a details file beside it (`<export>_ai_details.csv`, one row per
answer and item). Your export is never changed, and the original ids are worked out again
from it in the window, never stored. The message model is in Settings' side box (default:
the grading model at low effort).

**Settings** opens by itself on the first start, and later from "⚙ Settings" in the
header. Paste the UCF Orion key and choose **Save and test**: the key goes to Windows
Credential Manager (an entry named `Rubric Grader: orion`), never to a file, and is never
shown again. The test runs three stages and says each result in words: the address answers
(UCF's gateway, `https://api-gateway.it.ucf.edu/portkey/v1`); the key is accepted (the free
model list, "87 models in 5 groups"); one tiny grading call on a made-up answer, which also
finds out whether the model takes a reasoning effort. The tested model becomes the grading
model (`@aoai-general/gpt-5.4-mini` on Orion) unless one was chosen; the Grading model box
lists the others by group. "More settings" adds an Azure OpenAI resource (endpoint, API
version, deployment names) or any OpenAI-compatible server such as vLLM (a warning when the
address is plain http), and holds the reasoning effort, votes per item and parallel calls
the Grade step starts with. Settings are kept in `settings.json` in the data folder.

A run stops after three failures of one kind that would repeat on every call (a key that is
not accepted, a used-up key, a model the provider does not know, a model group that is not
on that address) and says so in one sentence; answers already graded stay cached, so
starting again costs only the rest. While grading runs, the PC does not go to sleep, and
closing the window asks first. To see the saved key's entry (Windows PowerShell):

```powershell
cmdkey /list | Select-String "Rubric Grader"
```

It prints `Target: LegacyGeneric:target=Rubric Grader: orion` once the key is saved (not
the key itself).

Build it (Windows PowerShell 5.1, in the repository folder; it needs Python 3.12 through
the `py` launcher, and Node 22):

```powershell
powershell -ExecutionPolicy Bypass -File ".\desktop\build.ps1"
```

It ends with `Smoke test passed.`, then `Built:` with the path of
`desktop\dist\RubricGrader\RubricGrader.exe`, and `Zip:` with the zip to hand on. Start
the built app (the same terminal):

```powershell
& ".\desktop\dist\RubricGrader\RubricGrader.exe"
```

Its window opens; closing it stops the grader, and starting it again while it runs
brings the running window forward. From the source tree, after one build (the
`.venv-desktop` environment and the built screens are then in place):

```powershell
& ".\.venv-desktop\Scripts\python.exe" ".\desktop\run.py"
```

`--browser` opens the default browser instead of the window, and `--data-dir` another
data folder. For development, the `desktop` entry in `.claude/launch.json` serves it on
port 8766 for a browser you open yourself, with its data in `scratch\desktop-dev` and
`--memory-keys` (keys kept in memory only; Credential Manager is left alone).

## Flow

Each step shows one default action. Everything else is in its side box: an options
panel that stays hidden until the tab on the right edge opens it (Esc or Close shuts it),
so the step has the full width. The Rubric step also has a navigation column on the left
(status, the shared items, every version, with a find box when there are many); the
section on screen stays highlighted, a dot marks a version with something needed and a
ring one with its own wording. On a narrow screen it is a "Jump to" menu. A version
without wording of its own shows one folded line, "Word an item differently for this
version", instead of the controls.

1. **Problem**: choose one or more files: a Problem Info CSV or an explanations
   export (the problem, in one or more versions), a rubric file, and with a Problem
   Info CSV a responses file (held until the rubric is approved). Each file is
   recognised before anything is loaded, and the screen says in a plain sentence
   what each one is and what uploading will do; a file that does not fit is named
   with the reason, and nothing is loaded from it. Side box: the Chen & Wan example
   (one problem at a time, pick the rubric wording), pasting the CSV text, pasting
   unstructured material for the AI to draft a bank from, and the saved problem
   banks (open, delete).
2. **Rubric**: made of boxes. On top, the rubric every version shares: each item,
   its weight and its optional **specifications** (what counts, what also counts and
   what does not count, one line each). Below it, each version's problem text and,
   only where it needs one, the version's own wording of a shared item, which keeps
   the shared item's weight. A bank whose versions came with different items shows
   one rubric per version instead. An upload is never rejected for what it lacks.
   Boxes that plain code could fill (a missing problem id, item number or weight)
   are filled and marked "filled in for you"; empty boxes that are needed are
   highlighted. **Approve & lock** stays off until nothing needed is empty and no AI
   draft is waiting. A locked rubric is read-only; "Edit rubric" unlocks it as a
   draft of the next revision. Side box: a rubric file (it becomes the shared
   rubric; replacing a rubric asks first), "Use these items for every version" and
   copying a rubric (banks with a rubric per version), adding or removing a version,
   downloading the rubric as a Problem Info CSV, the AI drafting tools (see below),
   and the file details.
3. **Responses**: locked until the rubric is approved. Names you list are replaced
   with `[STUDENT]` **in the browser**, student ids are swapped for one-time ids
   (S001…), and only the id, version and response columns are uploaded. The id key
   never leaves the tab. Exports map ids back locally, and a reload loses the key.
   A response whose version matches none of the bank's (exactly, ignoring case and
   spaces) is held with a version box to fill, or can be left out of grading.
4. **Grade**: starts only with an approved rubric, responses, and a version for
   every response that is not left out. Side box: votes per item (k), reasoning
   effort, parallel calls, max responses. Identical calls are cached, so re-runs
   are free and an interrupted run resumes. A response with no answer (empty, or
   the export's `NA`) gets 0 on every item without a model call (flag `no_answer`,
   decided by `no_answer`; a teacher can still override it).
5. **Review & export**: a students × items grid per version. Amber outline = needs
   review (vote agreement below the slider, or a hard flag). Click a cell for every
   vote, its reasoning and quotes, and the item with its specifications as the run
   used it, and press 1 / 0 to decide. Each run keeps a copy
   of the rubric it used and says so when the rubric has been revised since. If the
   responses are replaced later, a run's grades are shown and exported only for
   responses that still have the same id and the same text. A response is listed
   under the version it answered (with a shared rubric, its own version). **Export
   into <the export>** writes the grades into the explanations export's own
   `rubric_1..N` columns (added when missing), every row as in the file, with the
   original ids: the file is read again in the browser (or chosen again after a
   reload) and never uploaded. Side
   box: the comparison with the human graders (example data only; red dashes = both
   humans disagree with the final grade), the detail and `predictions.csv` exports,
   and deleting the bank's data.

Hard flags always go to review: `error`, `tie`, `quote_missing` (a quote the model
gave isn't in the response), `no_evidence` (credit without a quote),
`addresses_grader` ("note to the grader…").

The hard stops are enforced by the API, not only by the screen: no approval while
a needed box is empty or an AI draft is undecided, no responses before approval,
no grading without both, and no grading of a response whose version is unknown.

A version is graded with the shared items, its own wording in place of a shared
item where it has one, so an item worded its own way is still one item: counts and
the grid show it once. The grading prompt gets each item's statement followed by
its specifications ("Specifications:" and one line each); an item without
specifications is sent exactly as before, so its cached grades stay valid.

### Dr. Chen's files

- **Explanations export** (`ID, ItemID, ProblemBody, EarnedPoints, Explanation`):
  split **in the browser**. Each ItemID is a version, with its ProblemBody as the
  problem text. Each answer is cleaned first: Canvas HTML becomes plain text
  (equation images become their LaTeX in `\( \)`, subscripts and superscripts become
  `_{}` and `^{}`, paragraphs, line breaks and list items become line breaks, and
  entities such as `&nbsp;` become characters). Text without real HTML is left
  exactly as it is, so an answer such as "f < mg sin(theta)" is never damaged. Then
  names are stripped and ids swapped as for any responses file. Only the id, the
  ItemID and the cleaned answer are uploaded, and the answers are held until the
  rubric is approved. EarnedPoints and any other column never leave the browser.
- **Rubric file** (YAML: `judgment`, then `rubrics` with `id`, `item` and
  `specifications`): becomes the rubric every version shares. It has no weights,
  so each item is worth 1, marked "filled in for you". It can be chosen with the
  problems on the Problem step or added on the Rubric step.
- **Problem bank in YAML** (`bank_info`, `questions`): recognised and named, not
  loaded yet. Reading it comes in the next update.

A rubric or bank file uploaded as the problems is refused with a sentence saying
what it is, instead of being read as a table.

### Rubric drafting by AI

Four ways in, all on the Rubric step (pasted material also from the Problem step's
side box). Each one produces a **draft**: it shows where it would go, dashed and marked
"AI draft", and is not part of the rubric until you accept it. The check, the rubric
hash, runs and the CSV download never see a draft.

- **Elaborate.** The AI suggests specifications for the items: other ways a
  response can satisfy them, and near misses that do not count. For a shared rubric
  it sees every version's problem text. It does not change your statements.
- **A version's own wording.** Only for a version you name: the AI adapts the
  shared items to that version's problem. Items it gives back word for word are
  left out, and the version keeps the shared wording of them.
- **From pasted material.** Paste a problem with its solution, grading notes or a
  point scheme. The AI drafts the rubric every version shares (or, in a bank with a
  rubric per version, the rubric of a version without one) and, for a version
  without a problem text, finds the problem text. Each item shows the words of your
  material behind it.
- **From an example version** (banks with a rubric per version). When some versions
  have no rubric and one has, the screen asks whether the AI should draft them from
  that one. Item numbers, weights and the number of items are copied by code; the
  AI only adapts the wording. For a version that already has its own items, the AI
  only carries the example's specifications over, and keeps your statements.

What is **inferred** is decided by code, not by the AI: an item counts as backed
only when the words it quotes are found in what you pasted. Everything "elaborate"
suggests, and everything drafted from a problem text alone, is inferred. Inferred
items are accepted or discarded one by one; the rest can be accepted together.
Accepted AI text keeps an "AI draft" mark until you change it.

"Let the AI fill gaps" (side box, off by default): off, the AI drafts only when you
press a button. Switching it on drafts an empty rubric: in a bank with a rubric per
version, every version without one from a version that has one; otherwise the
shared rubric from the problem texts alone.

The drafting model is sent problem texts and rubric items only, never a student
response. Pasted text is treated as data, not as instructions. It is kept on the
server until the rubric is approved, then deleted. Do not paste student work.
Drafting uses the `rubric` role in `backend/app/llm/models.yaml` (the strong tier)
and has prompts of its own (`backend/app/grader/prompts/draft_*.txt`); the grading
prompts and the sample cache are not affected.

### CSV formats

Column names are matched loosely (case, spaces, dashes). Tab-separated text pasted
from a spreadsheet works too. The only upload error is a file with nothing to load.

Problem Info, long shape (one row per binary rubric item; here `v2` has no rubric yet):

```
problem_id,problem_text,rubric_item,weight
v1,"A ball of mass m...","Uses energy conservation",1
v1,,"Includes both PE terms",1
v2,"A ball is launched...",,
```

Problem Info, wide shape (one row per version):

```
problem_id,problem_text,rubric_item_1,weight_1,rubric_item_2,weight_2
```

`weight` may also be called `rubric_score`, `score` or `points`; `instructions` is
optional. An optional `specifications` column carries an item's specifications,
one per line in the cell (`specifications_1` and so on in the wide shape). The
download writes it only when an item has any. The two columns written before it,
`acceptable_forms` and `does_not_count`, are still read, as specification lines
starting "Also counts:" and "Does not count:". The MVP's rubric CSV (`problem_id,
problem_text, item, criterion_text, points`) is still read. All versions in one
file are versions of the same problem.

Which rubric an upload makes: items given for one version only, or the same items
for every version, become the rubric every version shares, and the Rubric step says
so in a sentence. Versions whose items differ keep a rubric each. The download
writes, for every version, the items it is graded with.

Responses (text only):

```
student_id,problem_id,response_text
jdoe,v1,"Energy is conserved, so mgh = 1/2 k x^2."
```

`problem_id` is the version the student answered. It may be omitted when the bank
has one version. Templates download from the Problem and Responses steps.

Banks saved by the MVP (which held several problems each) still open: they can be
viewed and exported, not edited or graded, and their runs show "rubric not
recorded". Banks saved with the two lists (acceptable forms, does not count) load
with them as specifications, and an unchanged rubric keeps its hash.

## Benchmark from the terminal

Same runner, cache and scorer as the UI:

```
cd backend
../.venv/Scripts/python -m app.grader.cli --rubric simple --k 5
../.venv/Scripts/python -m app.grader.cli --rubric detailed_latest --problem Q2 --max-responses 5
```

`--problem Q2` grades one problem as its own bank, the way the app loads the
example; without it the whole kit is graded. The kit's rubric is approved in code
first, so the CLI goes through the same lifecycle as the app.

It prints agreement with both human graders, next to the human-vs-human ceiling,
using the kit's own `tools/evaluate.py`. It writes `predictions.csv` under
`backend/app/data/grader/cli/`. `tests/test_grader.py` includes the kit's
milestone-0 check: re-scoring Chen's predictions through our pipeline reproduces
`baselines.json` exactly.

## Grade export folders from the terminal

For written-response exports in the Canvas format (one folder per question: an
explanations CSV with `ID, ItemID, ProblemBody, Explanation`, optionally
`Problem_figure`, `EarnedPoints` and human grades `rubric_1..N`; a rubric YAML; optional
figures). Point it at a question folder or a whole package:

```
cd backend
../.venv/Scripts/python -m app.grader.batch "<package or question folder>" --estimate
../.venv/Scripts/python -m app.grader.batch "<question folder>" --rows graded --sample 20
../.venv/Scripts/python -m app.grader.batch "<package folder>"
```

- Files are found by content (the CSV's columns, the YAML's `rubrics:`), never by name.
  Any number of items; figures and human grades are optional.
- Answers are prepared by the web app's own code
  (`frontend/scripts/prepare_explanations.mjs`, Node 22.6+): HTML to text, equation
  images to their LaTeX. An Explanation of `NA` gets 0 on every item with no model call.
- Same runner, sample cache and vote counting as the app; the rubric is graded as written.
  A specification written as an outline (sub-points indented under a line) keeps its
  sub-points on their own lines.
- Figures are told to the grader as written descriptions: a `.txt` next to the image, or
  an approved entry in the run folder's `figure_descriptions.yaml`. `--describe-figures`
  drafts them with the strong model for you to approve; `--figures text` grades without.
- Output (git-ignored) under `scratch/grading-runs/<package>/<question>/`: the export
  with AI grades in `rubric_1..N`, a details CSV (confidence, votes, flags, human grade;
  no answer text), a reasons CSV (the model's reasons and quotes), and `report.md` /
  `report.json` with agreement and kappa per item, which way it disagrees, tokens, cost
  and time. The grader's runs and cache go to `scratch/grading-runs/.grader`.
- `--model <deployment>` grades with another deployment of the same Azure resource, to
  compare models; its outputs go to a subfolder named after it. `--reasoning auto|yes|no`
  says whether it takes a reasoning effort (auto: gpt-5*, gpt-6*, o-series do; gpt-4.1,
  gpt-4o and open models do not). o4-mini and gpt-6 reject `minimal`: use `--effort low`.
  Checked on made-up data (2026-11-15): the OpenAI models, Llama, DeepSeek and gpt-oss work;
  Phi-4 and Mistral lack strict JSON output, and Claude needs Anthropic's own API.
- `--profile orion --model @<group>/<model>` grades through UCF's Orion gateway
  (`https://api-gateway.it.ucf.edu/portkey/v1`, Portkey; `ORION_API_KEY` in `.env`; the
  `orion` profile in `backend/app/llm/models.yaml`). Every group answers there (checked
  2026-11-30, off campus too): `@aoai-general` (Azure OpenAI, e.g. `gpt-5.4-mini`),
  `@aif-general` (Llama, Mistral, Phi), `@aif-general-anthropic` (Claude), `@orion-gpu-cluster`
  (Gemma) and `@vertex-general` (Gemini). Portkey's public address reaches only
  `@vertex-general`. Keys can have a usage limit: a run that hits it fails fast ("Usage Limit
  Exceeded"), and its successful answers stay cached.

## Deploy (alongside DemoBuilder, same instance)

The grader ships with the normal DemoBuilder deploy. It is **closed by default**:
until you enable it, `/grader/api/*` isn't proxied.

```
cd /opt/app
git fetch && git checkout grader-mvp && git pull
mkdir -p grader_kit && unzip ~/rubric_grader_handoff_1.zip -d grader_kit   # optional example data
docker compose -f deploy/docker-compose.yml up -d --build
bash deploy/enable-grader.sh teacher      # asks for a password, adds the login, reloads Caddy
```

Then open the address the script prints (`https://<SITE_ADDRESS>/grader`).
DemoBuilder stays open and unchanged. If Caddy rejects the generated route, the
script removes it again, so a bad route cannot stop Caddy at the next restart.

Cost control: grading shares DemoBuilder's Azure deployments and TPM quota.
Keep "parallel calls" modest, or give the grader its own deployment later.

## Privacy status (read before real student work)

The grader is for the consented, de-identified Chen data and for testing. Before
real, identifiable student work:

- Jetstream2's AUP bars FERPA-protected data without university authorization.
  Browser-side name stripping helps, but a student's own story can still identify
  them.
- Azure may keep flagged prompts for abuse review unless you're approved for
  modified abuse monitoring.
- The instance has a 4 GB swapfile and Docker logs aren't rotated.
- Rubric drafting sends problem texts, rubric items and whatever you paste as
  material to the drafting model, and never a student response. The pasted material
  is stored with its bank until the rubric is approved or the bank is deleted. It is
  not checked for names, so do not paste student work.
- An explanations export is split and cleaned in the browser; only ids (swapped),
  versions and cleaned answers are uploaded. EarnedPoints is not uploaded and not
  used until Dr. Chen says what it is for. His real files are never committed (the
  repository is public); the test fixtures in `backend/tests/fixtures/chen_like/`
  are made-up files with the same columns and markup.
- Problem banks (problem text, rubric, responses), runs and cached model answers
  persist in `backend/app/data/grader/` until deleted. Nothing is purged
  automatically. What each delete call removes:
  - `DELETE /grader/api/runs/{id}` removes that one run (its grades and votes)
    and nothing else. The bank, its responses and the cached model answers stay.
  - `DELETE /grader/api/assessments/{id}` (in the UI: "Delete" on a saved problem
    bank) removes the bank with its responses, every run of it, and the cached
    model answers that were first stored for it.
  - `DELETE /grader/api/cache` ("Clear all cached model answers") removes every
    cached model answer, for every bank.
  - Two limits. A cached answer is tagged with the bank it was first stored for,
    so answers a bank reused from an identical earlier bank stay until that bank
    or the whole cache is deleted. Answers cached before this tagging existed are
    untagged and go only with `DELETE /grader/api/cache`.

## Not built yet

Next (the second Phase 2b PR): reading Dr. Chen's bank YAML, and a Rubric step that
stays usable with 20 to 36 versions. Later: the settings panel (votes, test
fraction, a model per task) and feedback generation: see the phases in
[GRADER_PLAN.md](GRADER_PLAN.md). Also not built: drafting from the terminal,
whole-exam grading on top of problem banks, splitting criteria into AND/OR/NOT
checks, automatic purge, per-teacher accounts, a separate Azure deployment, and
file formats other than text CSV and the YAML files above.
