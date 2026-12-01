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

export type SettingsView = {
  providers: ProviderView[];
  grading: Grading;
  review: ReviewSettings;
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
