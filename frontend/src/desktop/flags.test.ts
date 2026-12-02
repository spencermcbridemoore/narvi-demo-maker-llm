// Why a grade was flagged (src/desktop/flags.ts), in the words the Review card shows.
import { describe, expect, it } from "vitest";

import type { Cell, Sample } from "../grader/api";
import { flagReasons } from "./flags";

const vote = (verdict: number | null, evidence: string[] = ["a quote"], quotes_found: boolean | null = true): Sample => ({
  verdict,
  comparison: "",
  evidence,
  quotes_found,
  error: verdict === null ? "failed" : null,
  cached: false,
});
const cell = (over: Partial<Cell>): Cell => ({
  instance_id: "S01#1",
  response_id: "S01",
  criterion_id: "*#1",
  final: 1,
  confidence: 1,
  votes: "3/3",
  flags: [],
  resolved_by: "majority",
  override: null,
  samples: [vote(1), vote(1), vote(1)],
  ...over,
});

describe("flagReasons", () => {
  it("says nothing for a confident, unflagged grade or for no answer", () => {
    expect(flagReasons(cell({}), 0.8)).toEqual([]);
    expect(flagReasons(cell({ flags: ["no_answer"], confidence: 0.5 }), 0.8)).toEqual([]);
    expect(flagReasons(undefined, 0.8)).toEqual([]);
  });

  it("names a 2-to-1 split, and follows the threshold", () => {
    const split = cell({ confidence: 0.6667, votes: "2/3", flags: ["split"] });
    expect(flagReasons(split, 0.8).map((r) => r.text)).toEqual(["The votes split 2 to 1: the model was unsure."]);
    expect(flagReasons(split, 0.6)).toEqual([]);
  });

  it("shows the quote that is not in the answer", () => {
    const missing = cell({
      flags: ["quote_missing"],
      samples: [vote(1, ["sum of forces is zero"], false), vote(1, ["a = 0"], true), vote(0, ["other"], false)],
    });
    const [reason] = flagReasons(missing, 0.8);
    expect(reason.code).toBe("quote_missing");
    expect(reason.quotes).toEqual(["sum of forces is zero"]);   // only the winning votes' missing quotes
  });

  it("names a tie, a failed vote, credit without a quote, a reworded item", () => {
    const codes = flagReasons(
      cell({
        flags: ["error", "tie", "no_evidence", "addresses_grader"],
        votes: "1/2",
        confidence: 0.5,
        previous: { final: 0, justification: "x" },
      }),
      0.8,
    ).map((r) => r.code);
    expect(codes).toEqual(["reworded", "error", "tie", "no_evidence", "addresses_grader"]);
  });
});
