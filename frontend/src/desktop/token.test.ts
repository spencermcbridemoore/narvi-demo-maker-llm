// The launch token (src/desktop/token.ts): taken from the address, removed from it, and
// kept for this window only.
import { describe, expect, it, vi } from "vitest";

import { takeToken } from "./token";

function memory(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    data,
  };
}

describe("takeToken", () => {
  it("takes the token from the address, keeps it, and removes it from the address", () => {
    const store = memory();
    const history = { replaceState: vi.fn() };
    const token = takeToken({ hash: "#token=Ab3_x-9Z", pathname: "/", search: "" }, history, store);
    expect(token).toBe("Ab3_x-9Z");
    expect(store.data.get("grader.token")).toBe("Ab3_x-9Z");
    expect(history.replaceState).toHaveBeenCalledWith(null, "", "/");
  });

  it("after a reload, takes the token kept for this window", () => {
    const history = { replaceState: vi.fn() };
    const token = takeToken({ hash: "", pathname: "/", search: "" }, history, memory({ "grader.token": "kept" }));
    expect(token).toBe("kept");
    expect(history.replaceState).not.toHaveBeenCalled();
  });

  it("has none when the page was not opened by the grader", () => {
    const history = { replaceState: vi.fn() };
    expect(takeToken({ hash: "#section", pathname: "/", search: "" }, history, memory())).toBeNull();
    expect(takeToken({ hash: "#token=", pathname: "/", search: "" }, history, memory())).toBeNull();
    expect(history.replaceState).not.toHaveBeenCalled();
  });

  it("still works when the window has no storage", () => {
    const broken = {
      getItem: () => {
        throw new Error("no storage");
      },
      setItem: () => {
        throw new Error("no storage");
      },
    };
    const history = { replaceState: vi.fn() };
    expect(takeToken({ hash: "#token=abc", pathname: "/", search: "" }, history, broken)).toBe("abc");
    expect(takeToken({ hash: "", pathname: "/", search: "" }, history, broken)).toBeNull();
  });
});
