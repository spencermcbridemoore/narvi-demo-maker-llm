// Why the review rule flagged a grade (backend review.py and aggregate.flagged), in plain words,
// so the instructor knows what to look at on the Review card.
import type { Cell } from "../grader/api";

export type FlagReason = { code: string; text: string; quotes?: string[] };

/** The reasons one grade was flagged, in order of how much they matter; [] when it was not. */
export function flagReasons(cell: Cell | undefined, threshold: number): FlagReason[] {
  if (!cell || cell.flags.includes("no_answer")) return [];
  const out: FlagReason[] = [];
  if (cell.previous) out.push({ code: "reworded", text: "The item was reworded since your earlier decision, so it did not carry over." });
  if (cell.flags.includes("error")) out.push({ code: "error", text: "A vote failed: the model gave no answer for it." });
  if (cell.flags.includes("tie"))
    out.push({ code: "tie", text: `The votes tied (${cell.votes}): it stays at no credit until you decide.` });
  else if (cell.confidence !== null && cell.confidence < threshold) {
    const [agree, n] = cell.votes.split("/").map(Number);
    out.push({
      code: "split",
      text: Number.isFinite(agree) && Number.isFinite(n) ? `The votes split ${agree} to ${n - agree}: the model was unsure.` : "The votes split: the model was unsure.",
    });
  }
  if (cell.flags.includes("quote_missing")) {
    const missing = cell.samples
      .filter((s) => s.verdict === cell.final && s.quotes_found === false)
      .flatMap((s) => s.evidence);
    out.push({
      code: "quote_missing",
      text: "A quote the AI relied on is not in the answer word for word: check that the answer really says it.",
      quotes: [...new Set(missing)],
    });
  }
  if (cell.flags.includes("no_evidence")) out.push({ code: "no_evidence", text: "Credit was given without quoting anything from the answer." });
  if (cell.flags.includes("addresses_grader")) out.push({ code: "addresses_grader", text: "The answer seems to speak to the grader." });
  return out;
}
