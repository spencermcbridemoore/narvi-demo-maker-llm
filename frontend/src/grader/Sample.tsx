// The Sample step (DESKTOP_PLAN.md section 4, step 3; shown where the server asks for a sample
// round before grading everything: the desktop grader). A few answers spread across versions,
// each with its text (the quotes the AI relied on highlighted), every item's grade, votes and
// reasons, and, where the file has them, the human's grades and how far the two agree. Edit the
// rubric, then grade the same answers again (only changed items cost anything) or a new sample.
// "Grade all" opens once the rubric as it is now has had a sample round.
import { useEffect, useMemo, useState } from "react";

import {
  api,
  itemsFor,
  type Agreement,
  type Bank,
  type Cell,
  type Estimate,
  type Health,
  type Run,
  type RunSummary,
} from "./api";
import { SideBox, StepLayout, RunProblem } from "./parts";
import { highlight } from "./Results";
import { displayId, errMsg } from "./util";

type Defaults = { k: number; effort: string; concurrency: number };

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
// No answer (empty or NA): never sampled (backend aggregate.is_no_answer).
const isNoAnswer = (text: string) => ["", "na"].includes(text.trim().toLowerCase());

export function SampleStep({
  bank,
  health,
  runs,
  run,
  idMap,
  defaults,
  onStarted,
  onRunUpdate,
  onError,
  onGo,
}: {
  bank: Bank;
  health: Health | null;
  runs: RunSummary[];
  run: Run | null;
  idMap: Record<string, string>;
  defaults?: Defaults;
  onStarted: (r: Run) => void;
  onRunUpdate: (r: Run) => void;
  onError: (m: string) => void;
  onGo: (s: "rubric" | "responses" | "grade") => void;
}) {
  const sizes = health?.sample_sizes ?? { min: 5, max: 30, default: 10 };
  const rounds = useMemo(() => runs.filter((r) => r.config.kind === "sample"), [runs]);
  const latest = rounds[0] ?? null;
  const [n, setN] = useState(sizes.default);
  const [k, setK] = useState(defaults?.k ?? 3);
  const [busy, setBusy] = useState(false);
  const [shownId, setShownId] = useState<string | null>(null);
  const [again, setAgain] = useState<Estimate | null>(null);
  const blockers = bank.check.grade_blockers;
  const current = rounds.some((r) => r.status === "done" && r.rubric_hash === bank.rubric_hash);
  const running = run?.status === "running";
  const usable = bank.responses.filter((r) => !r.excluded && r.problem_id && !isNoAnswer(r.text));
  const answered = usable.length;
  const withHuman = usable.filter((r) => r.human && Object.keys(r.human).length).length;
  const pool = withHuman || answered;
  const size = Math.max(1, Math.min(n, pool));
  const itemsPer = bank.problems.length ? Math.round(bank.problems.reduce((t, p) => t + itemsFor(bank, p.id).length, 0) / bank.problems.length) : 0;

  // What grading the latest round's answers again would cost now (unchanged items come from the cache).
  useEffect(() => {
    setAgain(null);
    if (!latest?.config.response_ids?.length || blockers.length) return;
    api
      .estimate({ ...config(latest.config.response_ids, latest.config.seed ?? null), assessment_id: bank.id })
      .then(setAgain)
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latest?.id, bank.rubric_hash, k, blockers.length, running]);

  const config = (response_ids: string[], seed: number | null) => ({
    k,
    effort: defaults?.effort ?? "minimal",
    concurrency: defaults?.concurrency ?? 6,
    problem_ids: null,
    max_responses: null,
    kind: "sample" as const,
    response_ids,
    seed,
  });
  const start = async (same: boolean) => {
    setBusy(true);
    try {
      let ids: string[];
      let seed: number | null;
      if (same && latest?.config.response_ids) {
        ids = latest.config.response_ids;
        seed = latest.config.seed ?? null;
      } else {
        const picked = await api.pickSample(bank.id, size);
        ids = picked.response_ids;
        seed = picked.seed;
      }
      const r = await api.startRun({ assessment_id: bank.id, ...config(ids, seed) });
      setShownId(r.id);
      onStarted(r);
    } catch (e) {
      onError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const shown = shownId ?? latest?.id ?? null;
  const roundNo = (id: string) => rounds.length - rounds.findIndex((r) => r.id === id);

  const side = (
    <>
      <SideBox title="Sample settings">
        <label className="g-field">
          Votes per item
          <select value={k} onChange={(e) => setK(Number(e.target.value))}>
            <option value={1}>1: fastest, no confidence signal</option>
            <option value={3}>3</option>
            <option value={5}>5</option>
          </select>
        </label>
        <p className="g-hint">
          The model, its reasoning effort and parallel calls are set in Settings. A sample comes from answers with a
          human's grades when the file has them; a new sample uses answers no earlier round used, while there are enough.
        </p>
      </SideBox>
      {rounds.length > 0 && (
        <SideBox title="Rounds">
          <ul className="g-rounds">
            {rounds.map((r) => (
              <li key={r.id}>
                <button className={"g-link-button" + (r.id === shown ? " active" : "")} onClick={() => setShownId(r.id)}>
                  Round {roundNo(r.id)}
                </button>{" "}
                <span className="g-muted small">
                  rubric revision {r.rubric_revision ?? "?"}
                  {r.rubric_hash === bank.rubric_hash ? " (this rubric)" : ""} · {plural(r.config.response_ids?.length ?? 0, "answer")} ·{" "}
                  {STATUS[r.status] ?? r.status} · {new Date(r.started * 1000).toLocaleString()}
                </span>
              </li>
            ))}
          </ul>
        </SideBox>
      )}
    </>
  );

  return (
    <StepLayout side={side} sideLabel="Sample settings">
      <section className="g-card">
        <h2>Sample</h2>
        {health?.grading_off ? (
          <p className="g-callout">{health.grading_off}</p>
        ) : blockers.length > 0 ? (
          <>
            <p className="g-callout">A sample cannot be graded yet.</p>
            <ul className="g-reasons">
              {blockers.map((b, i) => (
                <li key={i}>
                  <button className="g-link-button" onClick={() => onGo(b.step)}>
                    {b.message} →
                  </button>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <>
            <p className="g-muted">
              Grade a few answers first and read the AI's reasons. If a grade is wrong, sharpen the rubric item and grade
              the same answers again: only the items you changed cost anything.
              {withHuman > 0 && ` ${plural(withHuman, "answer has", "answers have")} a human's grades; the sample comes from those, and shows where the AI and the human agree.`}
            </p>
            {pool > 0 ? (
              <label className="g-field g-slider">
                Answers in the sample: <strong>{size}</strong>
                <input
                  type="range"
                  min={Math.min(sizes.min, pool)}
                  max={Math.min(sizes.max, pool)}
                  value={size}
                  onChange={(e) => setN(Number(e.target.value))}
                />
                <span className="g-hint">
                  Spread across the {plural(bank.problems.length, "version")}. About {size * itemsPer * k} model calls
                  ({size} answers × {plural(itemsPer, "item")} × {plural(k, "vote")}).
                </span>
              </label>
            ) : null}
            <div className="g-row">
              {latest && (
                <button className={current ? "g-ghost" : "g-primary"} disabled={busy || running} onClick={() => start(true)}>
                  Same answers again
                  {again ? ` (${again.new ? `${plural(again.new, "new call")}` : "all from the cache"})` : ""}
                </button>
              )}
              <button className={latest ? "g-ghost" : "g-primary"} disabled={busy || running || pool === 0} onClick={() => start(false)}>
                {latest ? `New sample of ${size}` : `Grade a sample of ${size}`}
              </button>
              <button className="g-ghost" onClick={() => onGo("rubric")}>
                Edit rubric
              </button>
              <button className={current ? "g-primary" : "g-ghost"} disabled={!current} onClick={() => onGo("grade")}>
                Grade all →
              </button>
            </div>
            {!current && latest && (
              <p className="g-hint">
                The rubric has changed since the last round: grade a sample with it (the same answers cost only the changed
                items) before grading everything.
              </p>
            )}
            {!latest && <p className="g-hint">Grade all opens after the first sample round.</p>}
          </>
        )}
      </section>
      {shown && <Round key={shown} id={shown} no={roundNo(shown)} bank={bank} live={run} idMap={idMap} onRunUpdate={onRunUpdate} onError={onError} />}
    </StepLayout>
  );
}

const STATUS: Record<string, string> = { running: "grading", done: "finished", cancelled: "stopped", error: "stopped by a problem" };

function Round({
  id,
  no,
  bank,
  live,
  idMap,
  onRunUpdate,
  onError,
}: {
  id: string;
  no: number;
  bank: Bank;
  live: Run | null;
  idMap: Record<string, string>;
  onRunUpdate: (r: Run) => void;
  onError: (m: string) => void;
}) {
  const [run, setRun] = useState<Run | null>(live && live.id === id ? live : null);
  const [cells, setCells] = useState<Record<string, Cell>>({});
  const [agreement, setAgreement] = useState<Agreement | null>(null);
  const following = live && live.id === id ? live : null;

  useEffect(() => {
    if (following) setRun(following);
  }, [following]);
  useEffect(() => {
    if (!following) api.getRun(id).then(setRun).catch((e) => onError(errMsg(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  const status = run?.status;
  const done = run?.done_calls;
  useEffect(() => {
    if (!run) return;
    const ids = run.cells.map((c) => c.instance_id);
    if (!ids.length) return;
    api
      .getCells(run.id, ids)
      .then((all) => setCells(Object.fromEntries(all.map((c) => [c.instance_id, c]))))
      .catch(() => undefined);
    if (status !== "running") api.agreement(run.id).then(setAgreement).catch(() => setAgreement(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run?.id, status, done]);

  if (!run) return null;
  const responses = (run.config.response_ids ?? []).map((rid) => bank.responses.find((r) => r.id === rid)).filter(Boolean);
  const items = run.rubric_copy?.versions ?? [];
  const pct = run.total_calls ? Math.round((100 * run.done_calls) / run.total_calls) : 0;
  const cancel = () =>
    api
      .cancel(run.id)
      .then(() => api.getRun(run.id))
      .then(onRunUpdate)
      .catch((e) => onError(errMsg(e)));

  return (
    <section className="g-card">
      <div className="g-row between">
        <h3>
          Round {no} · rubric revision {run.rubric_revision ?? "?"} · {plural(responses.length, "answer")} · {run.model} ·{" "}
          {STATUS[run.status] ?? run.status}
        </h3>
        {run.status === "running" && (
          <button className="g-ghost" onClick={cancel}>
            Cancel
          </button>
        )}
      </div>
      {run.status === "running" && (
        <>
          <div className="g-bar">
            <div style={{ width: `${pct}%` }} />
          </div>
          <p className="g-muted">
            {run.done_calls}/{run.total_calls} calls · {run.cached_calls} from the cache · {run.failed_calls} failed
          </p>
        </>
      )}
      {run.status !== "running" && (
        <p className="g-muted small">
          {run.total_calls - run.cached_calls > 0 ? `${plural(run.total_calls - run.cached_calls, "model call")}` : "No model calls"}
          {run.cached_calls ? `; ${plural(run.cached_calls, "vote")} came from the cache.` : "."}
        </p>
      )}
      <RunProblem run={run} />
      {agreement?.overall && (
        <div className="g-agreement">
          <p>
            <strong>AI and human:</strong> {agreement.overall.sentence}.
          </p>
          <ul>
            {agreement.items.map((it) => (
              <li key={it.key}>
                {it.label}: {it.sentence}.
              </li>
            ))}
          </ul>
        </div>
      )}
      {responses.map((r) => {
        const version = items.find((v) => v.id === r!.problem_id);
        const rowItems = version?.items ?? itemsFor(bank, r!.problem_id);
        const quotes = rowItems.flatMap((it) => {
          const c = cells[`${r!.id}#${it.key}`];
          return (c?.samples ?? []).filter((s) => s.verdict === c?.final && s.quotes_found !== false).flatMap((s) => s.evidence);
        });
        return (
          <div className="g-sample-answer" key={r!.id}>
            <h4>
              {displayId(idMap, r!)} <span className="g-muted small">· version {r!.problem_id}</span>
            </h4>
            <div className="g-response">{highlight(r!.text, quotes)}</div>
            <table className="g-sample-table">
              <thead>
                <tr>
                  <th>Item</th>
                  <th>AI</th>
                  <th>Votes</th>
                  {r!.human && Object.keys(r!.human).length > 0 && <th>Human</th>}
                  <th>Why</th>
                </tr>
              </thead>
              <tbody>
                {rowItems.map((it) => {
                  const c = cells[`${r!.id}#${it.key}`];
                  const human = r!.human?.[it.key];
                  const winning = (c?.samples ?? []).find((s) => s.verdict === c?.final) ?? c?.samples[0];
                  return (
                    <tr key={it.key}>
                      <td title={it.text}>{it.label}</td>
                      <td>
                        <span className={`g-chip ${c?.final === 1 ? "credit" : c?.final === 0 ? "nocredit" : ""}`}>
                          {c?.final === 1 ? "Credit" : c?.final === 0 ? "No credit" : "…"}
                        </span>
                      </td>
                      <td>{c?.votes || "–"}</td>
                      {r!.human && Object.keys(r!.human).length > 0 && (
                        <td>
                          {human === undefined ? (
                            "–"
                          ) : (
                            <>
                              {human === 1 ? "Credit" : "No credit"}{" "}
                              {c?.final !== null && c?.final !== undefined && (
                                <span className={human === c.final ? "g-match" : "g-mismatch"}>{human === c.final ? "✓" : "✗"}</span>
                              )}
                            </>
                          )}
                        </td>
                      )}
                      <td>
                        {winning ? (
                          <details>
                            <summary>{winning.comparison || (winning.error ? "The call failed." : "…")}</summary>
                            {(c?.samples ?? []).map((s, i) => (
                              <div className="g-sample" key={i}>
                                <span className={`g-chip ${s.verdict === 1 ? "credit" : s.verdict === 0 ? "nocredit" : "err"}`}>
                                  vote {i + 1}: {s.verdict === 1 ? "credit" : s.verdict === 0 ? "no credit" : "failed"}
                                </span>
                                {s.cached && <span className="g-tag">cached</span>}
                                {s.quotes_found === false && <span className="g-tag warn">quote not found in the answer</span>}
                                <p>{s.comparison || s.error}</p>
                                {s.evidence.length > 0 && (
                                  <ul>
                                    {s.evidence.map((q, j) => (
                                      <li key={j}>“{q}”</li>
                                    ))}
                                  </ul>
                                )}
                              </div>
                            ))}
                          </details>
                        ) : (
                          "…"
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        );
      })}
    </section>
  );
}
