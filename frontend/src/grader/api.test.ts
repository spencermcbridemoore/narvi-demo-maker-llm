// The grader's API client: the launch token the desktop grader needs (src/desktop), and
// nothing extra in the web app.
import { afterEach, describe, expect, it, vi } from "vitest";

import { api, authHeaders, saveServedFile, setLaunchToken } from "./api";

const ok = (body: unknown, headers: Record<string, string> = {}) =>
  new Response(typeof body === "string" ? body : JSON.stringify(body), { status: 200, headers });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the launch token", () => {
  it("is sent with every request once it is set, and not before", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => ok({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });

    await api.health();
    const before = fetchMock.mock.calls[0][1]?.headers as Record<string, string>;
    expect(before["X-Grader-Token"]).toBeUndefined();
    expect(before["Content-Type"]).toBe("application/json");
    // In the web app a served file is a plain link: no fetch, no token.
    await saveServedFile("/grader/api/assessments/b1/problem-info.csv", "problem_info.csv");
    expect(assign).toHaveBeenCalledWith("/grader/api/assessments/b1/problem-info.csv");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    setLaunchToken("t0k3n");
    expect(authHeaders()).toEqual({ "X-Grader-Token": "t0k3n" });
    await api.getBank("b1");
    const after = fetchMock.mock.calls[1][1]?.headers as Record<string, string>;
    expect(after["X-Grader-Token"]).toBe("t0k3n");
    expect(fetchMock.mock.calls[1][0]).toBe("http://localhost:8000/grader/api/assessments/b1");
  });

  it("makes the desktop fetch a served file with the token, and save it under the server's name", async () => {
    setLaunchToken("t0k3n");
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      ok("problem_id,problem_text\n", { "Content-Disposition": 'attachment; filename="Falling ball.csv"' }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const saved: string[] = [];
    vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:x", revokeObjectURL: () => undefined });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });

    await saveServedFile("/grader/api/assessments/b1/problem-info.csv", "problem_info.csv");
    expect((fetchMock.mock.calls[0][1]?.headers as Record<string, string>)["X-Grader-Token"]).toBe("t0k3n");
    expect(saved).toEqual(["Falling ball.csv"]);
    click.mockRestore();
  });
});
