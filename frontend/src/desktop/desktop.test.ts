// The desktop's model list (src/desktop/desktop.ts): Orion's models grouped by "@group".
import { describe, expect, it } from "vitest";

import { groupModels } from "./desktop";

describe("groupModels", () => {
  it("groups Orion models by their @group, and keeps plain names in a group of their own", () => {
    expect(groupModels(["@aoai-general/gpt-4.1", "@aif-general/Llama", "@aoai-general/gpt-5.4-mini", "my-llama"])).toEqual([
      ["", ["my-llama"]],
      ["@aif-general", ["@aif-general/Llama"]],
      ["@aoai-general", ["@aoai-general/gpt-4.1", "@aoai-general/gpt-5.4-mini"]],
    ]);
  });
  it("handles an empty list", () => {
    expect(groupModels([])).toEqual([]);
  });
});
