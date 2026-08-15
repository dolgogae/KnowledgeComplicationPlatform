import { describe, expect, it } from "vitest";

import { parsePluginData } from "./storage";

describe("plugin data", () => {
  it("recovers defaults and discards corrupted manifest state", () => {
    const data = parsePluginData(
      {
        settings: { apiBaseUrl: "https://brain.test", apiToken: 123, vaultId: "vault-1" },
        syncStates: {
          "vault-1": { revisionId: "revision-1", syncedAt: "today", manifest: { version: 99 } },
        },
      },
      "My Vault",
    );

    expect(data.settings).toEqual({
      apiBaseUrl: "https://brain.test",
      apiToken: "",
      vaultId: "vault-1",
      vaultAlias: "My Vault",
    });
    expect(data.syncStates).toEqual({});
  });
});
