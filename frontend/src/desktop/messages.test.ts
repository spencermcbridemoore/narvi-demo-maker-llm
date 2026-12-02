// The Messages screen's export (Phase 5): the grades and messages shown go into the export the
// bank was made from, and the details file names each row by the id in that file. Made-up data.
import { describe, expect, it } from "vitest";

import explanations from "../../../backend/tests/fixtures/chen_like/explanations.csv?raw";
import { parseTable } from "../grader/csv";
import type { MessageAnswer, MessagesView } from "./desktop";
import { buildExport } from "./Messages";

const item = (key: string, grade: number | null, text: string) => ({
  key,
  label: `Item ${key}`,
  statement: `Statement ${key}`,
  grade,
  ai_grade: grade,
  changed: false,
  text,
  source: (text ? "ai" : "") as "ai" | "",
  needs_note: "",
  dropped: 0,
});
const answer = (id: string, version: string, items: ReturnType<typeof item>[]): MessageAnswer => ({
  response_id: id,
  problem_id: version,
  version,
  no_answer: false,
  items,
  message: items.map((it) => `${it.label} (${it.grade === 1 ? "earned" : "not earned"})${it.text ? `: ${it.text}` : "."}`).join("\n"),
  opened: false,
  edited: false,
  needs_note: false,
});
const view: MessagesView = {
  run_id: "r1",
  answers: [
    answer("S001", "900101", [item("1", 1, "You use Newton's second law."), item("2", 0, "")]),
    answer("S003", "900102", [item("1", 0, 'Your "a" is negative, so check the signs.'), item("2", 1, "Good.")]),
  ],
  total: 2,
  opened: 0,
  needs_note: 0,
  written: 2,
  job: null,
  writing: false,
  prompt_version: "x",
  model: { provider_id: "", model: "", effort: "low", resolved_provider: "", resolved_model: "", reasoning: null, blocked: null },
};

describe("buildExport", () => {
  it("writes each answer's grades and message into its own row, and a details file by original id", () => {
    const details = view.answers.flatMap((a) =>
      a.items.map((it) => ({
        response_id: a.response_id,
        problem_id: a.problem_id,
        item: it.key,
        label: it.label,
        statement: it.statement,
        grade: it.grade,
        ai_grade: it.ai_grade,
        decided_by: "AI",
        votes: "3/3",
        confidence: 1,
        flags: "",
        checked: false,
        your_justification: "",
        ai_reason: "Made-up reason.",
        message_line: `${it.label}: ${it.text}`,
        written_by: it.source,
        needs_note: "",
      })),
    );
    const out = buildExport(view, explanations, details);
    const rows = parseTable(out.csv).rows;
    const head = rows[0];
    expect(head.slice(-3)).toEqual(["rubric_1", "rubric_2", "feedback"]);
    const byId = Object.fromEntries(rows.slice(1).map((r) => [r[0], r.slice(-3)]));
    expect(byId["x7Kp2Q"]).toEqual(["1", "0", view.answers[0].message]);
    expect(byId["Qe5Rt1"]).toEqual(["0", "1", view.answers[1].message]);
    expect(byId["b3Nw9L"]).toEqual(["", "", ""]); // not in this made-up run
    const d = parseTable(out.details!).rows;
    expect(d[0].slice(0, 5)).toEqual(["ID", "ItemID", "item", "item_statement", "grade"]);
    expect(d.slice(1).map((r) => [r[0], r[2], r[4]])).toEqual([
      ["x7Kp2Q", "1", "1"],
      ["x7Kp2Q", "2", "0"],
      ["Qe5Rt1", "1", "0"],
      ["Qe5Rt1", "2", "1"],
    ]);
    expect(out.details).not.toContain("S001"); // the one-time ids stay out of the files
    expect(out.csv).not.toContain("S001");
  });
});
