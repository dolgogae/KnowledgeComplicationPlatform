import type { ManifestEntry, ManifestSnapshot, StoredSyncState } from "./sync/types";

export interface GroupBrainPluginSettings {
  apiBaseUrl: string;
  apiToken: string;
  vaultId: string;
  vaultAlias: string;
}

export interface GroupBrainPluginData {
  settings: GroupBrainPluginSettings;
  syncStates: Record<string, StoredSyncState>;
}

const SHA256 = /^[a-f0-9]{64}$/;

export function defaultPluginData(vaultAlias: string): GroupBrainPluginData {
  return {
    settings: {
      apiBaseUrl: "http://localhost:8000",
      apiToken: "",
      vaultId: "",
      vaultAlias,
    },
    syncStates: {},
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stringValue(value: unknown, fallback: string): string {
  return typeof value === "string" ? value : fallback;
}

function isManifestEntry(value: unknown): value is ManifestEntry {
  return (
    isRecord(value) &&
    typeof value.path === "string" &&
    typeof value.sha256 === "string" &&
    SHA256.test(value.sha256) &&
    typeof value.size === "number" &&
    Number.isSafeInteger(value.size) &&
    value.size >= 0
  );
}

function isManifest(value: unknown): value is ManifestSnapshot {
  return (
    isRecord(value) &&
    value.version === 1 &&
    typeof value.sha256 === "string" &&
    SHA256.test(value.sha256) &&
    Array.isArray(value.files) &&
    value.files.every(isManifestEntry) &&
    typeof value.totalBytes === "number" &&
    Number.isSafeInteger(value.totalBytes) &&
    value.totalBytes >= 0
  );
}

function isStoredSyncState(value: unknown): value is StoredSyncState {
  return (
    isRecord(value) &&
    typeof value.revisionId === "string" &&
    value.revisionId.length > 0 &&
    typeof value.syncedAt === "string" &&
    isManifest(value.manifest)
  );
}

export function parsePluginData(raw: unknown, vaultAlias: string): GroupBrainPluginData {
  const defaults = defaultPluginData(vaultAlias);
  if (!isRecord(raw)) return defaults;

  const rawSettings = isRecord(raw.settings) ? raw.settings : {};
  const settings: GroupBrainPluginSettings = {
    apiBaseUrl: stringValue(rawSettings.apiBaseUrl, defaults.settings.apiBaseUrl),
    apiToken: stringValue(rawSettings.apiToken, ""),
    vaultId: stringValue(rawSettings.vaultId, ""),
    vaultAlias: stringValue(rawSettings.vaultAlias, defaults.settings.vaultAlias),
  };
  const syncStates: Record<string, StoredSyncState> = {};
  if (isRecord(raw.syncStates)) {
    for (const [vaultId, state] of Object.entries(raw.syncStates)) {
      if (isStoredSyncState(state)) syncStates[vaultId] = state;
    }
  }
  return { settings, syncStates };
}
