// The desktop grader's own routes (backend/app/desktop/server.py and routes.py), next to the grader's.
import { ApiError, authHeaders } from "../grader/api";

export type DesktopInfo = {
  app: string;
  version: string;
  mode: "window" | "browser" | "server";
  data_folder: string;
  /** Opened in the browser: there is no window to close, so the page offers "Quit". */
  can_quit: boolean;
  /** No model provider is set up yet: Settings opens first. */
  needs_setup: boolean;
};

export type Kind = "orion" | "azure" | "openai";

export type ProviderView = {
  id: string;
  kind: Kind;
  name: string;
  label: string;
  address: string;
  api_version: string;
  deployments: string[];
  models: string[];
  reasoning: Record<string, boolean>;
  tested: number | null;
  key_saved: boolean;
  needs_key: boolean;
  warnings: string[];
};

export type Grading = {
  provider_id: string;
  model: string;
  effort: string;
  votes: number;
  parallel: number;
  /** Whether the grading model takes a reasoning effort (found by Test, else guessed). */
  reasoning?: boolean | null;
};

export type ReviewSettings = { threshold: number; share: number; floor: number; least_random: number };

export type ReviewItem = { response_id: string; part: "random" | "flagged"; round: number; checked: boolean; changed_item: boolean };
export type ReviewView = {
  run_id: string;
  summary: string;
  items: ReviewItem[];
  checked: number;
  total: number;
  random_done: boolean;
  estimate: {
    random_answers: number;
    checked_random: number;
    graded: number;
    changed: number;
    by_item: Record<string, number>;
    share: number | null;
    unchecked_grades: number;
    likely_wrong: number | null;
    sentence: string;
  };
  settings: ReviewSettings & { seed: number };
  answers: number;
  carried: { kept: number; changed_item: number } | null;
};

/** The model that writes student messages: empty provider and model mean the grading model's. */
export type MessageSettings = { provider_id: string; model: string; effort: string };
export type MessageSettingsView = MessageSettings & {
  resolved_provider: string;
  resolved_model: string;
  reasoning: boolean | null;
  /** Why messages cannot be written now (no provider, no model, no key), or null. */
  blocked: string | null;
};

export type SettingsView = {
  providers: ProviderView[];
  grading: Grading;
  review: ReviewSettings;
  messages: MessageSettingsView;
  kinds: Record<Kind, { label: string; address: string; needs_key: boolean }>;
  efforts: string[];
  azure_api_version: string;
  orion_default_model: string;
};

export type ProviderInput = {
  id?: string;
  kind: Kind;
  name?: string;
  address: string;
  api_version?: string;
  deployments?: string[];
  /** Goes to Windows Credential Manager; never sent back. */
  key?: string;
};

export type Stage = { name: "reach" | "key" | "grade"; ok: boolean | null; message: string; detail: string };

export type TestResult = {
  ok: boolean;
  stages: Stage[];
  models: string[];
  groups: Record<string, number>;
  model: string;
  reasoning: boolean | null;
  verdict: string;
  settings: SettingsView;
};

export type MessageItem = {
  key: string;
  label: string;
  statement: string;
  grade: number | null;
  ai_grade: number | null;
  /** The instructor's grade differs from the AI's. */
  changed: boolean;
  text: string;
  /** Who wrote the explanation: the AI, you, the code (no answer), or nobody yet. */
  source: "ai" | "you" | "code" | "";
  /** Why this item needs your note, or "". */
  needs_note: string;
  /** Sentences of the AI's that were left out because they spoke about the grade. */
  dropped: number;
};
export type MessageAnswer = {
  response_id: string;
  problem_id: string;
  version: string;
  no_answer: boolean;
  items: MessageItem[];
  /** The whole message as exported: one line per item, the grade written by code. */
  message: string;
  opened: boolean;
  edited: boolean;
  needs_note: boolean;
};
export type MessageJob = {
  status: "running" | "done" | "cancelled" | "error";
  mode: "missing" | "all";
  model: string;
  provider: string;
  effort: string;
  prompt_version: string;
  calls: number;
  done: number;
  cached: number;
  failed: number;
  error: string | null;
  stop_kind: string | null;
  started: number;
  finished: number | null;
};
export type MessagesView = {
  run_id: string;
  answers: MessageAnswer[];
  total: number;
  opened: number;
  needs_note: number;
  written: number;
  job: MessageJob | null;
  writing: boolean;
  prompt_version: string;
  model: MessageSettingsView;
};
export type MessageEstimate = {
  answers: number;
  calls: number;
  cached: number;
  new: number;
  items: number;
  input_tokens: number;
  output_tokens: number;
  cost: number | null;
  model: string;
  effort: string;
  provider: string;
  blocked: string | null;
};
export type DetailRow = {
  response_id: string;
  problem_id: string;
  item: string;
  label: string;
  statement: string;
  grade: number | null;
  ai_grade: number | null;
  decided_by: string;
  votes: string;
  confidence: number | null;
  flags: string;
  checked: boolean;
  your_justification: string;
  ai_reason: string;
  message_line: string;
  written_by: string;
  needs_note: string;
};
export type ChosenExport = { cancelled: true } | { cancelled: false; name: string; folder: string; text: string };
export type SavedExport =
  | { cancelled: true }
  | { cancelled: false; path: string; name: string; folder: string; details: string | null };

const UNREACHABLE = "The grader could not be reached. Start Rubric Grader again.";

async function call<T>(path: string, method: "GET" | "POST" | "PUT" | "DELETE" = "GET", body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/desktop/api${path}`, {
      method,
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: method === "POST" || method === "PUT" ? JSON.stringify(body ?? {}) : undefined,
    });
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  if (!res.ok) {
    let message = UNREACHABLE;
    try {
      const detail = (await res.json())?.detail;
      if (detail && typeof detail.message === "string") message = detail.message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(message);
  }
  return (await res.json()) as T;
}

export const desktopInfo = () => call<DesktopInfo>("/info");
export const quitDesktop = () => call<{ quitting: boolean }>("/quit", "POST");
export const getSettings = () => call<SettingsView>("/settings");
export const saveGrading = (g: Grading) => call<SettingsView>("/settings/grading", "PUT", g);
export const saveProvider = (p: ProviderInput) => call<SettingsView & { id: string }>("/providers", "POST", p);
export const deleteProvider = (id: string) => call<SettingsView>(`/providers/${encodeURIComponent(id)}`, "DELETE");
export const deleteKey = (id: string) => call<SettingsView>(`/providers/${encodeURIComponent(id)}/key`, "DELETE");
export const saveReviewSettings = (r: ReviewSettings) => call<SettingsView>("/settings/review", "PUT", r);
export const openReview = (runId: string) => call<ReviewView>(`/review/${encodeURIComponent(runId)}`, "POST");
export const moreReview = (runId: string) => call<ReviewView>(`/review/${encodeURIComponent(runId)}/more`, "POST");
export const saveMessageSettings = (m: MessageSettings) => call<SettingsView>("/settings/messages", "PUT", m);
const msgs = (runId: string) => `/messages/${encodeURIComponent(runId)}`;
export const getMessages = (runId: string) => call<MessagesView>(msgs(runId));
export const estimateMessages = (runId: string, mode: "missing" | "all") =>
  call<MessageEstimate>(`${msgs(runId)}/estimate`, "POST", { mode });
export const writeMessages = (runId: string, mode: "missing" | "all") =>
  call<MessagesView>(`${msgs(runId)}/write`, "POST", { mode });
export const cancelMessages = (runId: string) => call<MessagesView>(`${msgs(runId)}/cancel`, "POST");
export const editMessage = (runId: string, responseId: string, texts: Record<string, string>) =>
  call<{ ok: boolean }>(`${msgs(runId)}/answer`, "PUT", { response_id: responseId, texts });
export const markOpened = (runId: string, responseId: string) =>
  call<{ ok: boolean }>(`${msgs(runId)}/opened`, "POST", { response_id: responseId });
export const messageDetails = (runId: string) => call<{ rows: DetailRow[] }>(`${msgs(runId)}/details`);
/** The window's own Open dialog: the export file, read for the page (nothing is kept). */
export const chooseExport = () => call<ChosenExport>("/export/choose", "POST");
/** The window's own Save dialog, starting in ``folder``; the details file goes next to the export. */
export const saveExport = (filename: string, folder: string, text: string, details: string | null) =>
  call<SavedExport>("/export/save", "POST", { filename, folder, text, details });
export const testProvider = (id: string, model = "") =>
  call<TestResult>(`/providers/${encodeURIComponent(id)}/test`, "POST", { model });

/** A provider's models grouped by Orion group ("@aoai-general/gpt-4.1" → "@aoai-general"). */
export function groupModels(models: string[]): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const m of models) {
    const at = m.startsWith("@") ? m.indexOf("/") : -1;
    const group = at > 0 ? m.slice(0, at) : "";
    groups.set(group, [...(groups.get(group) ?? []), m]);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
}
