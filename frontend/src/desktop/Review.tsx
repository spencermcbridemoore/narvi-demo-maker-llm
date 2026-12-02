// The desktop grader's Review screen (DESKTOP_PLAN.md section 4, steps 5 and 6; section 5 is
// the rule). After grading everything: the random answers first, then the flagged ones, one
// answer at a time with all its items: a grade switch, the instructor's own words, Checked. After
// the random part, what it says about the unchecked grades; then the three next steps (the last:
// Messages & export).
import { useCallback, useEffect, useMemo, useState } from "react";

import { api, type Bank, type Cell, type Run, type RunSummary } from "../grader/api";
import { highlight } from "../grader/Results";
import { displayId, errMsg } from "../grader/util";
import { moreReview, openReview, type ReviewView } from "./desktop";
import { flagReasons } from "./flags";

export type ReviewArgs = {
  bank: Bank;
  runs: RunSummary[];
  idMap: Record<string, string>;
  onGo: (step: "rubric" | "results" | "grade" | "messages") => void;
  onError: (m: string) => void;
  onRunChange: (r: Run) => void;
};

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** The model's own grade, before any decision (backend aggregate.model_final). */
function modelFinal(c: Cell | undefined): number | null {
  if (!c) return null;
  if (c.flags.includes("no_answer")) return 0;
  const votes = c.samples.map((s) => s.verdict).filter((v): v is number => v !== null);
  if (!votes.length) return null;
  const ones = votes.reduce((a, b) => a + b, 0);
  return ones * 2 === votes.length ? 0 : ones * 2 > votes.length ? 1 : 0;
}

export default function Review({ bank, runs, idMap, onGo, onError, onRunChange }: ReviewArgs) {
  const latest = useMemo(() => runs.find((r) => r.config.kind !== "sample") ?? null, [runs]);
  const [view, setView] = useState<ReviewView | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [at, setAt] = useState(0);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(
    async (rid: string, jump: boolean) => {
      const [v, r] = await Promise.all([openReview(rid), api.getRun(rid)]);
      setView(v);
      setRun(r);
      onRunChange(r);
      if (jump) {
        const next = v.items.findIndex((it) => !it.checked);
        setAt(next >= 0 ? next : 0);
      }
    },
    [onRunChange],
  );

  useEffect(() => {
    if (!latest || latest.status === "running") return;
    refresh(latest.id, true).catch((e) => onError(errMsg(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latest?.id, latest?.status]);

  if (!latest)
    return (
      <section className="g-card">
        <h2>Review</h2>
        <p className="g-muted">Grade everything first: the review picks its answers from that run.</p>
        <button className="g-primary" onClick={() => onGo("grade")}>
          Go to Grade all
        </button>
      </section>
    );
  if (latest.status === "running")
    return (
      <section className="g-card">
        <h2>Review</h2>
        <p className="g-muted">Grading is still running. The review opens when it is done.</p>
      </section>
    );
  if (!view || !run) return null;

  const item = view.items[at];
  const randomItems = view.items.filter((i) => i.part === "random");
  const more = async () => {
    setBusy(true);
    try {
      setView(await moreReview(run.id));
      const next = (await openReview(run.id)).items.findIndex((it) => !it.checked);
      if (next >= 0) setAt(next);
    } catch (e) {
      onError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <section className="g-card">
        <div className="g-row between">
          <h2>Review</h2>
          <span className="g-muted small">
            {view.checked} of {view.total} checked
          </span>
        </div>
        <p className="g-muted">
          {view.summary} The random answers come first: most of the AI's mistakes are unanimous, so only a random look
          finds them. Check each answer, change a grade where the AI is wrong, and say why in your own words.
          {view.carried && view.carried.kept > 0 && ` ${plural(view.carried.kept, "decision")} from the last run carried over.`}
          {view.carried && view.carried.changed_item > 0 &&
            ` ${plural(view.carried.changed_item, "decision")} did not carry over because the item's wording changed; those answers are in the review.`}
        </p>
        <div className="g-bar">
          <div style={{ width: `${view.total ? Math.round((100 * view.checked) / view.total) : 0}%` }} />
        </div>
        {view.estimate.sentence && <p className="g-callout g-estimate">{view.estimate.sentence}</p>}
        <div className="g-review-jump">
          {view.items.map((it, i) => (
            <button
              key={`${it.round}-${it.response_id}`}
              className={`g-dot ${it.part} ${it.checked ? "checked" : ""} ${i === at ? "current" : ""}`}
              title={`${it.part === "random" ? "Random" : "Flagged"} · ${displayId(idMap, bank.responses.find((r) => r.id === it.response_id) ?? { id: it.response_id, external_id: "" })}${it.checked ? " · checked" : ""}`}
              onClick={() => setAt(i)}
            />
          ))}
        </div>
      </section>
      {item && (
        <AnswerCard
          key={`${item.round}-${item.response_id}-${at}`}
          bank={bank}
          run={run}
          idMap={idMap}
          responseId={item.response_id}
          label={
            item.part === "random"
              ? `Random answer ${randomItems.indexOf(item) + 1} of ${randomItems.length}`
              : `Flagged answer ${view.items.filter((i) => i.part === "flagged").indexOf(item) + 1} of ${view.items.filter((i) => i.part === "flagged").length}`
          }
          checked={item.checked}
          part={item.part}
          threshold={view.settings.threshold}
          busy={busy}
          onBack={at > 0 ? () => setAt(at - 1) : undefined}
          onSkip={at < view.items.length - 1 ? () => setAt(at + 1) : undefined}
          onSave={async (grades, justifications, checked) => {
            setBusy(true);
            try {
              await api.decide(run.id, { response_id: item.response_id, grades, justifications, checked });
              await refresh(run.id, false);
              if (checked && at < view.items.length - 1) setAt(at + 1);
            } catch (e) {
              onError(errMsg(e));
            } finally {
              setBusy(false);
            }
          }}
        />
      )}
      <section className="g-card">
        <h3>Next step</h3>
        <p className="g-muted">
          {view.random_done
            ? "The random part is checked."
            : `Check the ${plural(randomItems.length - randomItems.filter((i) => i.checked).length, "random answer")} still open first: the estimate above comes from them.`}
        </p>
        <div className="g-row">
          <button className="g-ghost" onClick={() => onGo("rubric")}>
            Change the rubric and grade again
          </button>
          <button className="g-ghost" disabled={busy} onClick={more}>
            Review another sample
          </button>
          <button className={view.random_done ? "g-primary" : "g-ghost"} onClick={() => onGo("messages")}>
            Write messages and export →
          </button>
        </div>
        <p className="g-hint">
          Grading again after a rubric change keeps your decisions where the item and the answer are unchanged; for a
          changed item the old decision is shown and the answer comes back to the review. Another sample adds new random
          answers (10% or 30, the larger). Messages to the students are written next, and go into the export with the
          grades.
        </p>
      </section>
    </>
  );
}

/** Why this answer is in the review: picked at random, or which items flagged it and why. */
function WhyHere({
  part,
  items,
  cells,
  threshold,
}: {
  part: "random" | "flagged";
  items: { key: string; label: string }[];
  cells: Record<string, Cell>;
  threshold: number;
}) {
  const flagged = items
    .map((it) => ({ label: it.label, reasons: flagReasons(cells[it.key], threshold) }))
    .filter((x) => x.reasons.length);
  if (part === "random")
    return (
      <p className="g-why">
        <strong>Picked at random:</strong> nothing flagged it. Check every item: a random answer is how the AI's confident
        mistakes show up.
      </p>
    );
  if (!flagged.length)
    return (
      <p className="g-why">
        <strong>Flagged when the review was made;</strong> nothing flags it now.
      </p>
    );
  return (
    <p className="g-why flagged">
      <strong>Flagged because:</strong>{" "}
      {flagged.map((x, i) => (
        <span key={x.label}>
          {i > 0 && "; "}
          {x.label}: {x.reasons.map((r) => (r.code === "split" ? r.text.replace(": the model was unsure.", "").replace(/^The /, "the ") : (SHORT[r.code] ?? r.text))).join(", ")}
        </span>
      ))}
      . Look at {flagged.length === 1 ? "that item" : "those items"} first (marked below).
    </p>
  );
}

const SHORT: Record<string, string> = {
  reworded: "the item was reworded since your decision",
  error: "a vote failed",
  tie: "the votes tied",
  quote_missing: "a quote the AI used is not in the answer",
  no_evidence: "credit without a quote",
  addresses_grader: "the answer speaks to the grader",
};

function AnswerCard({
  bank,
  run,
  idMap,
  responseId,
  label,
  checked,
  part,
  threshold,
  busy,
  onBack,
  onSkip,
  onSave,
}: {
  bank: Bank;
  run: Run;
  idMap: Record<string, string>;
  responseId: string;
  label: string;
  checked: boolean;
  part: "random" | "flagged";
  threshold: number;
  busy: boolean;
  onBack?: () => void;
  onSkip?: () => void;
  onSave: (grades: Record<string, number | null>, justifications: Record<string, string>, checked: boolean) => void;
}) {
  const response = bank.responses.find((r) => r.id === responseId);
  const version = run.rubric_copy?.versions.find((v) => v.id === response?.problem_id);
  const items = version?.items ?? [];
  const [cells, setCells] = useState<Record<string, Cell>>({});
  const [grades, setGrades] = useState<Record<string, number | null>>({});
  const [words, setWords] = useState<Record<string, string>>({});

  useEffect(() => {
    const ids = items.map((it) => `${responseId}#${it.key}`);
    api
      .getCells(run.id, ids)
      .then((all) => {
        const by = Object.fromEntries(all.map((c) => [c.instance_id.split("#").pop()!, c]));
        setCells(by);
        setGrades(Object.fromEntries(all.map((c) => [c.instance_id.split("#").pop()!, c.final])));
        setWords(Object.fromEntries(all.map((c) => [c.instance_id.split("#").pop()!, c.justification ?? ""])));
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.id, responseId]);

  if (!response) return null;
  const quotes = items.flatMap((it) => {
    const c = cells[it.key];
    return (c?.samples ?? []).filter((s) => s.verdict === modelFinal(c) && s.quotes_found !== false).flatMap((s) => s.evidence);
  });
  const save = (asChecked: boolean) => {
    const out: Record<string, number | null> = {};
    for (const it of items) {
      const ai = modelFinal(cells[it.key]);
      const mine = grades[it.key];
      out[it.key] = mine === undefined || mine === null || mine === ai ? null : mine;
    }
    onSave(out, words, asChecked);
  };

  return (
    <section className="g-card">
      <div className="g-row between">
        <h3>
          {label} · {displayId(idMap, response)} <span className="g-muted small">· version {response.problem_id}</span>
        </h3>
        {checked && <span className="g-ok">Checked</span>}
      </div>
      {Object.keys(cells).length > 0 && <WhyHere part={part} items={items} cells={cells} threshold={threshold} />}
      <div className="g-response">{highlight(response.text, quotes)}</div>
      {items.map((it) => {
        const c = cells[it.key];
        const ai = modelFinal(c);
        const mine = grades[it.key] ?? ai;
        const winning = (c?.samples ?? []).find((s) => s.verdict === ai);
        const reasons = flagReasons(c, threshold);
        return (
          <div className={"g-review-item" + (reasons.length ? " flagged" : "")} key={it.key}>
            <div className="g-row between">
              <strong title={it.text}>
                {it.label}: <span className="g-muted">{it.text.length > 140 ? `${it.text.slice(0, 140)}…` : it.text}</span>
              </strong>
            </div>
            <div className="g-row">
              <span className="g-muted small">
                AI: {ai === 1 ? "Credit" : ai === 0 ? "No credit" : "no grade"} {c?.votes ? `(${c.votes} votes agree)` : ""}
              </span>
              <div className="g-switch" role="group" aria-label={`Grade for ${it.label}`}>
                <button className={mine === 1 ? "on credit" : ""} onClick={() => setGrades({ ...grades, [it.key]: 1 })}>
                  Credit
                </button>
                <button className={mine === 0 ? "on nocredit" : ""} onClick={() => setGrades({ ...grades, [it.key]: 0 })}>
                  No credit
                </button>
              </div>
              {mine !== ai && <span className="g-tag warn">changed by you</span>}
            </div>
            {reasons.length > 0 && (
              <ul className="g-flag-reasons">
                {reasons.map((r) => (
                  <li key={r.code}>
                    {r.text}
                    {r.quotes && r.quotes.length > 0 && (
                      <ul>
                        {r.quotes.map((q) => (
                          <li key={q}>
                            “{q}” <span className="g-muted">is not found in the answer</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {c?.previous && (
              <p className="g-hint">
                Before the item was reworded you decided {c.previous.final === 1 ? "Credit" : "No credit"}
                {c.previous.justification ? `: “${c.previous.justification}”` : "."}
              </p>
            )}
            {winning && (
              <details>
                <summary className="g-muted small">AI's reason: {winning.comparison}</summary>
                {(c?.samples ?? []).map((s, i) => (
                  <div className="g-sample" key={i}>
                    <span className={`g-chip ${s.verdict === 1 ? "credit" : s.verdict === 0 ? "nocredit" : "err"}`}>
                      vote {i + 1}: {s.verdict === 1 ? "credit" : s.verdict === 0 ? "no credit" : "failed"}
                    </span>
                    <p>{s.comparison || s.error}</p>
                  </div>
                ))}
              </details>
            )}
            <textarea
              className="g-justify"
              rows={2}
              placeholder={mine !== ai ? "Why you changed it (the student may see this later)" : "Your note (optional)"}
              value={words[it.key] ?? ""}
              onChange={(e) => setWords({ ...words, [it.key]: e.target.value })}
            />
          </div>
        );
      })}
      <div className="g-row">
        <button className="g-primary" disabled={busy || !Object.keys(cells).length} onClick={() => save(true)}>
          {checked ? "Save, next" : "Checked, next"}
        </button>
        {onBack && (
          <button className="g-ghost" onClick={onBack}>
            ← Back
          </button>
        )}
        {onSkip && (
          <button className="g-ghost" onClick={onSkip}>
            Skip for now
          </button>
        )}
      </div>
    </section>
  );
}
