// The desktop grader's Messages screen (DESKTOP_PLAN.md section 4, step 7; section 6, decisions
// 6 to 8). After Review: write one message per answer (code writes "earned" or "not earned" for
// each item, the AI only the explanation), a list per answer with its grades and message, both
// editable, the "needs your note" marks and how many messages were opened; then, after a
// confirmation, Save graded export: <export>_ai.csv next to the original, every row and column as
// in the file, the grades in rubric_1..N and the messages in one new column, "feedback".
import { useCallback, useEffect, useMemo, useState } from "react";

import { api, type Bank, type Run, type RunSummary } from "../grader/api";
import { download, gradedExport, readTextFile, toCsv, type TextFile } from "../grader/csv";
import { SideBox, StepLayout } from "../grader/parts";
import { displayId, errMsg, fmtInt } from "../grader/util";
import {
  cancelMessages,
  chooseExport,
  editMessage,
  estimateMessages,
  getMessages,
  markOpened,
  messageDetails,
  saveExport,
  writeMessages,
  type MessageAnswer,
  type MessageEstimate,
  type MessagesView,
} from "./desktop";

export type MessagesArgs = {
  bank: Bank;
  runs: RunSummary[];
  idMap: Record<string, string>;
  source: TextFile | null;
  onSource: (f: TextFile) => void;
  onGo: (step: "review" | "results" | "grade") => void;
  onError: (m: string) => void;
  onRunChange: (r: Run) => void;
  /** "window": the window's own Open and Save dialogs; otherwise the browser's. */
  mode: string;
};

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const status = (g: number | null) => (g === 1 ? "earned" : g === 0 ? "not earned" : "no grade yet");
const line = (label: string, g: number | null, text: string) => `${label} (${status(g)})${text ? `: ${text}` : "."}`;
const stem = (name: string) => name.replace(/\.[^.]+$/, "") || "export";

type Chosen = TextFile & { folder: string };
type Filter = "all" | "note" | "unopened";

/** The export with the grades and messages, and the details rows, built in this window. */
export function buildExport(view: MessagesView, text: string, details: Parameters<typeof detailsCsv>[0] | null) {
  const grades = new Map<string, number | null>();
  const versions = new Map<string, string>();
  const feedback = new Map<string, string>();
  const keys: string[] = [];
  for (const a of view.answers) {
    versions.set(a.response_id, a.problem_id);
    feedback.set(a.response_id, a.message);
    for (const it of a.items) {
      grades.set(`${a.response_id}#${it.key}`, it.grade);
      if (!keys.includes(it.key)) keys.push(it.key);
    }
  }
  const out = gradedExport(text, grades, keys, versions, { name: "feedback", values: feedback });
  return { ...out, details: details ? detailsCsv(details, out.original) : null };
}

export function detailsCsv(
  rows: { response_id: string; problem_id: string; item: string; label: string; statement: string; grade: number | null; ai_grade: number | null; decided_by: string; votes: string; confidence: number | null; flags: string; checked: boolean; your_justification: string; ai_reason: string; message_line: string; written_by: string; needs_note: string }[],
  original: Map<string, string>,
): string {
  return toCsv([
    ["ID", "ItemID", "item", "item_statement", "grade", "ai_grade", "decided_by", "votes", "confidence", "flags", "checked", "your_justification", "ai_reason", "message_line", "message_written_by", "needs_your_note"],
    ...rows
      .filter((r) => original.has(r.response_id))
      .map((r) => [
        original.get(r.response_id),
        r.problem_id,
        r.item,
        r.statement,
        r.grade,
        r.ai_grade,
        r.decided_by,
        r.votes,
        r.confidence,
        r.flags,
        r.checked ? 1 : 0,
        r.your_justification,
        r.ai_reason,
        r.message_line,
        r.written_by,
        r.needs_note,
      ]),
  ]);
}

export default function Messages({ bank, runs, idMap, source, onSource, onGo, onError, onRunChange, mode }: MessagesArgs) {
  const latest = useMemo(() => runs.find((r) => r.config.kind !== "sample") ?? null, [runs]);
  const [view, setView] = useState<MessagesView | null>(null);
  const [est, setEst] = useState<MessageEstimate | null>(null);
  const [again, setAgain] = useState<MessageEstimate | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [openId, setOpenId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [chosen, setChosen] = useState<Chosen | null>(null);
  const [withDetails, setWithDetails] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const windowed = mode === "window";
  const responses = useMemo(() => new Map(bank.responses.map((r) => [r.id, r])), [bank.responses]);

  const refresh = useCallback(
    async (rid: string) => {
      const v = await getMessages(rid);
      setView(v);
      if (!v.writing) {
        const [m, a] = await Promise.all([estimateMessages(rid, "missing"), estimateMessages(rid, "all")]);
        setEst(m);
        setAgain(a);
      }
      return v;
    },
    [],
  );

  useEffect(() => {
    if (!latest || latest.status === "running") return;
    refresh(latest.id).catch((e) => onError(errMsg(e)));
    api.getRun(latest.id).then(onRunChange).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latest?.id, latest?.status]);

  // While messages are being written, follow the job.
  useEffect(() => {
    if (!view?.writing || !latest) return;
    const timer = setInterval(() => {
      refresh(latest.id).catch(() => undefined);
    }, 1000);
    return () => clearInterval(timer);
  }, [view?.writing, latest, refresh]);

  if (!latest)
    return (
      <section className="g-card">
        <h2>Messages & export</h2>
        <p className="g-muted">Grade everything first: messages are written for that run's answers.</p>
        <button className="g-primary" onClick={() => onGo("grade")}>
          Go to Grade all
        </button>
      </section>
    );
  if (latest.status === "running")
    return (
      <section className="g-card">
        <h2>Messages & export</h2>
        <p className="g-muted">Grading is still running. Messages can be written when it is done.</p>
      </section>
    );
  if (!view) return null;

  const job = view.job;
  const writing = view.writing;
  const write = async (m: "missing" | "all") => {
    setBusy(true);
    try {
      setView(await writeMessages(latest.id, m));
    } catch (e) {
      onError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  const open = (a: MessageAnswer) => {
    if (openId === a.response_id) return setOpenId(null);
    setOpenId(a.response_id);
    if (!a.opened)
      markOpened(latest.id, a.response_id)
        .then(() => setView((v) => v && { ...v, opened: v.opened + 1, answers: v.answers.map((x) => (x.response_id === a.response_id ? { ...x, opened: true } : x)) }))
        .catch(() => undefined);
  };
  const shown = view.answers.filter((a) => (filter === "note" ? a.needs_note : filter === "unopened" ? !a.opened : true));
  const noMessage = view.total - view.written;
  const file: TextFile | null = windowed ? chosen : (chosen ?? source);

  const take = (f: TextFile, folder = "") => {
    try {
      const out = buildExport(view, f.text, null);
      setChosen({ ...f, folder });
      onSource(f);
      setSaved(null);
      if (out.matched < view.total)
        onError(`${plural(view.total - out.matched, "answer")} of this run did not line up with a row of ${f.name}; their rows keep empty grades.`);
    } catch (e) {
      onError(errMsg(e));
    }
  };
  const chooseInWindow = async () => {
    try {
      const got = await chooseExport();
      if (!got.cancelled) take({ name: got.name, text: got.text, note: "" }, got.folder);
    } catch (e) {
      onError(errMsg(e));
    }
  };
  const chooseInBrowser = (input: HTMLInputElement) => {
    const f = input.files?.[0];
    input.value = "";
    if (f) readTextFile(f).then((t) => take(t), (e) => onError(errMsg(e)));
  };
  const save = async () => {
    if (!file) return;
    setBusy(true);
    try {
      const fresh = await getMessages(latest.id);
      setView(fresh);
      const rows = withDetails ? (await messageDetails(latest.id)).rows : null;
      const out = buildExport(fresh, file.text, rows);
      const name = `${stem(file.name)}_ai.csv`;
      if (windowed) {
        const res = await saveExport(name, chosen?.folder ?? "", out.csv, out.details);
        if (!res.cancelled)
          setSaved(`Saved ${res.path}${res.details ? `, and the details file ${res.details}` : ""}.`);
      } else {
        download(name, out.csv);
        if (out.details) download(`${stem(file.name)}_ai_details.csv`, out.details);
        setSaved(`Saved ${name}${out.details ? " and its details file" : ""} through the browser (usually to Downloads).`);
      }
      setConfirm(false);
    } catch (e) {
      onError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const side = (
    <>
      <SideBox title="Write again">
        <p className="g-muted small">
          Write every message again (your own words stay as they are)
          {again ? `: ${plural(again.calls, "model call")}, ${again.new ? `${again.new} new` : "all from the cache"}.` : "."}
        </p>
        <button className="g-ghost small" disabled={busy || writing || !again?.calls} onClick={() => write("all")}>
          Write all again
        </button>
      </SideBox>
      <SideBox title="Message model">
        <p className="g-muted small">
          {view.model.resolved_model
            ? `Messages are written by ${view.model.resolved_model}${view.model.resolved_provider ? ` (${view.model.resolved_provider})` : ""}${view.model.reasoning ? ` at ${view.model.effort} effort` : ""}.`
            : "No message model yet."}{" "}
          {view.model.provider_id || view.model.model ? "" : "That is the grading model; "}
          Choose another in Settings (the gear), under More settings.
        </p>
        <p className="g-hint">
          The model sees, per item, its statement, whether it was met, and the reason with its quotes (your words where you
          wrote some). Never the whole answer, the problem, an id or a name. Prompt {view.prompt_version}.
        </p>
      </SideBox>
      <SideBox title="Other exports">
        <p className="g-muted small">The Results step has the grades alone, a detail file and the benchmark format.</p>
        <button className="g-ghost small" onClick={() => onGo("results")}>
          Go to Results
        </button>
      </SideBox>
    </>
  );

  return (
    <StepLayout side={side} sideLabel="More">
      <section className="g-card">
        <div className="g-row between">
          <h2>Messages & export</h2>
          <span className="g-muted small">
            {view.written} of {view.total} written · {view.opened} opened · {view.needs_note} need your note
          </span>
        </div>
        <p className="g-muted">
          One message per answer, to the student. For each item the grader writes <em>earned</em> or <em>not earned</em>; the
          AI writes only a sentence or two on why, from the reason (yours where you wrote one in Review) and the quotes from
          the answer. You do not have to open every message: read the ones you want, then export.
        </p>
        {view.model.blocked && <p className="g-callout">{view.model.blocked}</p>}
        {writing && job ? (
          <>
            <p className="g-muted">
              Writing messages with {job.model}: {job.done} of {job.calls} answers
              {job.cached ? ` (${job.cached} from the cache)` : ""}
              {job.failed ? `, ${job.failed} failed` : ""}.
            </p>
            <div className="g-bar">
              <div style={{ width: `${job.calls ? Math.round((100 * job.done) / job.calls) : 0}%` }} />
            </div>
            <button className="g-ghost" onClick={() => cancelMessages(latest.id).then(setView, (e) => onError(errMsg(e)))}>
              Cancel
            </button>
          </>
        ) : (
          <>
            {job && job.status !== "running" && (
              <p className={job.status === "done" && !job.failed ? "g-ok" : "g-callout"}>
                {job.status === "done"
                  ? `Written by ${job.model}: ${plural(job.calls, "answer")}${job.cached ? `, ${job.cached} from the cache` : ""}${job.failed ? `, ${job.failed} failed` : ""}.`
                  : job.status === "cancelled"
                    ? `Cancelled after ${job.done} of ${job.calls} answers. Writing again does only the rest.`
                    : `Stopped: ${job.error ?? "an unexpected problem"}`}
                {job.status === "done" && job.failed && job.error ? ` The last problem: ${job.error}` : ""}
              </p>
            )}
            {est && est.calls > 0 ? (
              <div className="g-row">
                <button className="g-primary" disabled={busy || !!view.model.blocked} onClick={() => write("missing")}>
                  {job ? `Write the missing messages (${est.calls})` : `Write ${plural(est.calls, "message")}`}
                </button>
                <span className="g-muted small">
                  {plural(est.calls, "model call")} on {est.model}
                  {est.cached ? ` (${est.cached} from the cache)` : ""}, about {fmtInt(est.input_tokens)} tokens in
                  {est.cost !== null ? `, about $${est.cost.toFixed(2)}` : ""}.
                </span>
              </div>
            ) : (
              <p className="g-muted small">Every answer the AI can write for has its message.</p>
            )}
          </>
        )}
      </section>

      <section className="g-card">
        <div className="g-row between">
          <div className="g-switch" role="group" aria-label="Which messages">
            {(
              [
                ["all", `All (${view.total})`],
                ["note", `Needs your note (${view.needs_note})`],
                ["unopened", `Not opened (${view.total - view.opened})`],
              ] as [Filter, string][]
            ).map(([f, label]) => (
              <button key={f} className={filter === f ? "on credit" : ""} onClick={() => setFilter(f)}>
                {label}
              </button>
            ))}
          </div>
          <span className="g-muted small">Click an answer to read and edit its grades and message.</span>
        </div>
        <ul className="g-msg-list">
          {shown.map((a) => {
            const r = responses.get(a.response_id) ?? { id: a.response_id, external_id: "" };
            return (
              <li key={a.response_id} className={"g-msg" + (a.needs_note ? " note" : "") + (openId === a.response_id ? " open" : "")}>
                <button className="g-msg-head" onClick={() => open(a)} aria-expanded={openId === a.response_id}>
                  <span className="g-msg-id">{displayId(idMap, r)}</span>
                  <span className="g-muted small">v. {a.version}</span>
                  <span className="g-msg-grades">
                    {a.items.map((it) => (
                      <span key={it.key} className={`g-chip ${it.grade === 1 ? "credit" : it.grade === 0 ? "nocredit" : "err"}`} title={`${it.label}: ${status(it.grade)}${it.changed ? " (changed by you)" : ""}`}>
                        {it.key}
                        {it.changed ? "*" : ""}
                      </span>
                    ))}
                  </span>
                  <span className="g-msg-preview">{a.items.find((it) => it.text)?.text ?? (a.no_answer ? "No answer was submitted." : "No message yet")}</span>
                  {a.needs_note && <span className="g-tag warn">needs your note</span>}
                  {a.opened && <span className="g-tag">opened</span>}
                </button>
                {openId === a.response_id && (
                  <AnswerEditor
                    key={`${a.response_id}-${a.message}-${a.items.map((i) => i.grade).join("")}`}
                    answer={a}
                    busy={busy}
                    onSave={async (grades, texts) => {
                      setBusy(true);
                      try {
                        if (Object.keys(grades).length)
                          await api.decide(latest.id, { response_id: a.response_id, grades, justifications: {}, checked: null });
                        if (Object.keys(texts).length) await editMessage(latest.id, a.response_id, texts);
                        await refresh(latest.id);
                        if (Object.keys(grades).length) api.getRun(latest.id).then(onRunChange).catch(() => undefined);
                      } catch (e) {
                        onError(errMsg(e));
                      } finally {
                        setBusy(false);
                      }
                    }}
                  />
                )}
              </li>
            );
          })}
        </ul>
        {!shown.length && <p className="g-muted small">No answer here.</p>}
      </section>

      <section className="g-card">
        <h3>Save graded export</h3>
        <p className="g-muted">
          A copy of your export with every row and column as it is, the grades in <code>rubric_1</code>…, and the messages
          in one new column, <code>feedback</code>. It is saved as <code>{file ? `${stem(file.name)}_ai.csv` : "<export>_ai.csv"}</code>
          {windowed ? " next to the export" : ""}; the export itself is never changed.
        </p>
        <div className="g-row">
          {windowed ? (
            <button className={file ? "g-ghost" : "g-primary"} onClick={chooseInWindow}>
              {file ? "Choose another export file…" : "Choose your export file…"}
            </button>
          ) : (
            <label className="g-field">
              {file ? "Choose another export file" : "Choose your export file"}
              <input type="file" accept=".csv,text/csv" onChange={(e) => chooseInBrowser(e.target)} />
            </label>
          )}
          <span className="g-muted small">
            {file
              ? `${file.name}${chosen?.folder ? ` in ${chosen.folder}` : " (loaded earlier in this window)"}`
              : windowed
                ? "The export this bank was made from (for Q7, the explanations CSV). The graded copy goes next to it."
                : "The export this bank was made from."}
          </span>
        </div>
        <label className="g-check">
          <input type="checkbox" checked={withDetails} onChange={(e) => setWithDetails(e.target.checked)} /> Also save a details
          file (one row per answer and item: the AI's grade and reason, your changes and notes, the votes)
        </label>
        {!confirm ? (
          <button className="g-primary" disabled={!file || busy || writing} onClick={() => (setConfirm(true), setSaved(null))}>
            Save graded export…
          </button>
        ) : (
          <div className="g-callout">
            <p>
              You opened {view.opened} of {plural(view.total, "message")}.
              {view.needs_note > 0 &&
                ` ${plural(view.needs_note, "message")} still ${view.needs_note === 1 ? "needs" : "need"} your note: for those items the message says only earned or not earned.`}
              {noMessage > 0 && ` ${plural(noMessage, "answer has", "answers have")} no message yet: only earned or not earned for each item.`}{" "}
              Save the graded export with {plural(view.total, "answer")}?
            </p>
            <div className="g-row">
              <button className="g-primary" disabled={busy} onClick={save}>
                {windowed ? "Save…" : "Save"}
              </button>
              <button className="g-ghost" onClick={() => setConfirm(false)}>
                Back
              </button>
            </div>
          </div>
        )}
        {saved && <p className="g-ok">{saved}</p>}
        <p className="g-hint">
          The original student ids are worked out again from the export, in this window; they are never stored by the grader.
          Opened in Excel, each message shows as one cell with a line per item.
        </p>
      </section>
    </StepLayout>
  );
}

function AnswerEditor({
  answer,
  busy,
  onSave,
}: {
  answer: MessageAnswer;
  busy: boolean;
  onSave: (grades: Record<string, number | null>, texts: Record<string, string>) => void;
}) {
  const [grades, setGrades] = useState<Record<string, number | null>>(
    Object.fromEntries(answer.items.map((it) => [it.key, it.grade])),
  );
  const [texts, setTexts] = useState<Record<string, string>>(Object.fromEntries(answer.items.map((it) => [it.key, it.text])));
  const changedGrades: Record<string, number | null> = {};
  const changedTexts: Record<string, string> = {};
  for (const it of answer.items) {
    if (grades[it.key] !== it.grade) changedGrades[it.key] = grades[it.key] === it.ai_grade ? null : grades[it.key];
    if ((texts[it.key] ?? "") !== it.text) changedTexts[it.key] = texts[it.key] ?? "";
  }
  const dirty = Object.keys(changedGrades).length + Object.keys(changedTexts).length > 0;
  return (
    <div className="g-msg-body">
      {answer.items.map((it) => {
        const g = grades[it.key];
        return (
          <div className={"g-review-item" + (it.needs_note ? " flagged" : "")} key={it.key}>
            <div className="g-row">
              <strong title={it.statement}>
                {it.label}: <span className="g-muted">{it.statement.length > 140 ? `${it.statement.slice(0, 140)}…` : it.statement}</span>
              </strong>
            </div>
            <div className="g-row">
              <span className="g-muted small">AI: {it.ai_grade === 1 ? "Credit" : it.ai_grade === 0 ? "No credit" : "no grade"}</span>
              <div className="g-switch" role="group" aria-label={`Grade for ${it.label}`}>
                <button className={g === 1 ? "on credit" : ""} onClick={() => setGrades({ ...grades, [it.key]: 1 })}>
                  Credit
                </button>
                <button className={g === 0 ? "on nocredit" : ""} onClick={() => setGrades({ ...grades, [it.key]: 0 })}>
                  No credit
                </button>
              </div>
              {g !== it.ai_grade && g !== null && <span className="g-tag warn">changed by you</span>}
              {it.source === "you" && <span className="g-tag">your words</span>}
            </div>
            {it.needs_note && <p className="g-why flagged">{it.needs_note}</p>}
            {it.dropped > 0 && it.text && (
              <p className="g-hint">
                {plural(it.dropped, "sentence")} of the AI's {it.dropped === 1 ? "was" : "were"} left out because{" "}
                {it.dropped === 1 ? "it" : "they"} spoke about the grade.
              </p>
            )}
            <textarea
              className="g-justify"
              rows={2}
              placeholder={g !== it.ai_grade ? "Why the grade is what it is, to the student (\"you\")" : "One or two sentences to the student"}
              value={texts[it.key] ?? ""}
              disabled={answer.no_answer && it.source === "code" && g === 0}
              onChange={(e) => setTexts({ ...texts, [it.key]: e.target.value })}
            />
          </div>
        );
      })}
      <p className="g-muted small">The student will read:</p>
      <pre className="g-msg-text">{answer.items.map((it) => line(it.label, grades[it.key] ?? null, (texts[it.key] ?? "").split(/\s+/).join(" ").trim())).join("\n")}</pre>
      <div className="g-row">
        <button className="g-primary" disabled={busy || !dirty} onClick={() => onSave(changedGrades, changedTexts)}>
          Save
        </button>
        {dirty && Object.keys(changedGrades).length > 0 && (
          <span className="g-muted small">A changed grade needs a note: write it above, or the message says only earned or not earned.</span>
        )}
      </div>
    </div>
  );
}
