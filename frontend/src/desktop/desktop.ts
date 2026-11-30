// The desktop grader's own routes (backend/app/desktop/server.py), next to the grader's.
import { ApiError, authHeaders } from "../grader/api";

export type DesktopInfo = {
  app: string;
  version: string;
  mode: "window" | "browser" | "server";
  data_folder: string;
  /** Opened in the browser: there is no window to close, so the page offers "Quit". */
  can_quit: boolean;
};

const UNREACHABLE = "The grader could not be reached. Start Rubric Grader again.";

async function call<T>(path: string, method: "GET" | "POST" = "GET"): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/desktop/api${path}`, {
      method,
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: method === "POST" ? "{}" : undefined,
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
