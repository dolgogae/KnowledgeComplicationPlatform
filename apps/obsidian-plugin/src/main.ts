import {
  Notice,
  Plugin,
  PluginSettingTab,
  Setting,
  requestUrl,
  type App,
  type RequestUrlParam,
} from "obsidian";

import {
  ApiError,
  GroupBrainApiClient,
  IdempotencyConflictError,
  RebaseRequiredError,
  type HttpRequest,
  type HttpResponse,
} from "./sync/api";
import { ManifestError, scanVault, type LocalMarkdownFile } from "./sync/manifest";
import { runSync } from "./sync/service";
import type { FileDelta, SyncProgress } from "./sync/types";
import {
  parsePluginData,
  type GroupBrainPluginData,
  type GroupBrainPluginSettings,
} from "./storage";

const STATUS_IDLE = "Group Brain: 준비됨";

function asRequestUrlParam(request: HttpRequest): RequestUrlParam {
  return {
    url: request.url,
    method: request.method,
    headers: request.headers,
    body: request.body,
    throw: false,
  };
}

async function obsidianTransport(request: HttpRequest): Promise<HttpResponse> {
  const response = await requestUrl(asRequestUrlParam(request));
  let json: unknown;
  if (response.text.length > 0) {
    try {
      json = JSON.parse(response.text);
    } catch {
      json = undefined;
    }
  }
  return { status: response.status, json, text: response.text };
}

function summarizeDelta(delta: readonly FileDelta[]): string {
  const counts = { add: 0, modify: 0, delete: 0, rename: 0 };
  for (const item of delta) counts[item.kind] += 1;
  return `추가 ${counts.add} · 변경 ${counts.modify} · 이동 ${counts.rename} · 삭제 ${counts.delete}`;
}

function userMessage(error: unknown): string {
  if (error instanceof RebaseRequiredError) {
    return "서버 HEAD가 바뀌어 중단했습니다. 로컬 파일은 수정하지 않았습니다. 최신 상태를 확인한 뒤 다시 동기화하세요.";
  }
  if (error instanceof IdempotencyConflictError) {
    return "동기화 요청 키가 다른 내용과 충돌했습니다. 재시도하지 않았으며 로컬 파일은 수정하지 않았습니다.";
  }
  if (error instanceof ManifestError) return error.message;
  if (error instanceof ApiError) {
    const request = error.requestId ? ` (요청 ${error.requestId})` : "";
    return `${error.message}${request}`;
  }
  return error instanceof Error ? error.message : "알 수 없는 오류가 발생했습니다.";
}

export default class GroupBrainSyncPlugin extends Plugin {
  data!: GroupBrainPluginData;
  private statusBar!: HTMLElement;
  private syncing = false;

  override async onload(): Promise<void> {
    this.data = parsePluginData(await this.loadData(), this.app.vault.getName());
    this.statusBar = this.addStatusBarItem();
    this.updateStatus(this.isConfigured() ? STATUS_IDLE : "Group Brain: 설정 필요");

    this.addRibbonIcon("refresh-cw", "Group Brain Sync now", () => void this.syncNow());
    this.addCommand({
      id: "sync-now",
      name: "Sync now",
      callback: () => void this.syncNow(),
    });
    this.addSettingTab(new GroupBrainSettingTab(this.app, this));
  }

  async updateSettings(changes: Partial<GroupBrainPluginSettings>): Promise<void> {
    this.data.settings = { ...this.data.settings, ...changes };
    await this.saveData(this.data);
    if (!this.syncing) this.updateStatus(this.isConfigured() ? STATUS_IDLE : "Group Brain: 설정 필요");
  }

  async createVault(): Promise<void> {
    if (this.syncing) {
      new Notice("동기화가 끝난 뒤 Vault를 생성하세요.");
      return;
    }
    const alias = this.data.settings.vaultAlias.trim() || this.app.vault.getName();
    try {
      const client = this.client();
      this.updateStatus("Group Brain: Vault 생성 중");
      const vault = await client.createVault(alias);
      await this.updateSettings({ vaultId: vault.id, vaultAlias: vault.alias });
      new Notice(`Personal Brain Vault '${vault.alias}'를 만들었습니다.`);
    } catch (error) {
      this.updateStatus("Group Brain: Vault 생성 실패");
      new Notice(`Vault 생성 실패: ${userMessage(error)}`, 8000);
    }
  }

  async syncNow(): Promise<void> {
    if (this.syncing) {
      new Notice("Group Brain 동기화가 이미 진행 중입니다.");
      return;
    }
    if (!this.isConfigured()) {
      new Notice("Group Brain 설정에서 API URL, Personal API Token, Vault ID를 입력하세요.", 7000);
      return;
    }

    this.syncing = true;
    new Notice("Group Brain 동기화를 시작합니다.");
    try {
      const localFiles: LocalMarkdownFile[] = this.app.vault.getFiles().map((file) => ({
        path: file.path,
        size: file.stat.size,
        read: async () => new Uint8Array(await this.app.vault.readBinary(file)),
      }));
      const scan = await scanVault(localFiles, (progress) => this.reportProgress(progress));
      const vaultId = this.data.settings.vaultId.trim();
      const result = await runSync({
        client: this.client(),
        vaultId,
        scan,
        previous: this.data.syncStates[vaultId],
        onProgress: (progress) => this.reportProgress(progress),
      });

      // The local baseline advances only after a successful commit or an exact server HEAD match.
      this.data.syncStates[vaultId] = {
        revisionId: result.revision.id,
        manifest: result.manifest,
        syncedAt: new Date().toISOString(),
      };
      await this.saveData(this.data);

      if (result.unchanged) {
        this.updateStatus("Group Brain: 최신 상태");
        new Notice("변경 사항이 없습니다. Personal Brain은 최신 상태입니다.");
      } else {
        this.updateStatus(`Group Brain: 동기화 완료 · ${result.revision.fileCount}개 노트`);
        const compile = result.compileQueued ? " Group Brain 컴파일이 예약되었습니다." : "";
        new Notice(`동기화 완료 — ${summarizeDelta(result.delta)}.${compile}`, 8000);
      }
    } catch (error) {
      this.updateStatus("Group Brain: 동기화 실패");
      new Notice(`동기화 실패: ${userMessage(error)}`, 10000);
    } finally {
      this.syncing = false;
    }
  }

  private client(): GroupBrainApiClient {
    const { apiBaseUrl, apiToken } = this.data.settings;
    if (!apiBaseUrl.trim()) throw new Error("API Base URL이 비어 있습니다.");
    if (!apiToken.trim()) throw new Error("Personal API Token이 비어 있습니다.");
    return new GroupBrainApiClient(apiBaseUrl, apiToken, obsidianTransport, {
      maxAttempts: 4,
      baseDelayMs: 300,
    });
  }

  private isConfigured(): boolean {
    const { apiBaseUrl, apiToken, vaultId } = this.data.settings;
    return Boolean(apiBaseUrl.trim() && apiToken.trim() && vaultId.trim());
  }

  private reportProgress(progress: SyncProgress): void {
    const count = progress.total > 0 ? ` · ${progress.completed}/${progress.total}` : "";
    this.updateStatus(`Group Brain: ${progress.message}${count}`);
  }

  private updateStatus(text: string): void {
    this.statusBar.setText(text);
    this.statusBar.setAttribute("aria-label", text);
  }
}

class GroupBrainSettingTab extends PluginSettingTab {
  constructor(app: App, private readonly plugin: GroupBrainSyncPlugin) {
    super(app, plugin);
  }

  override display(): void {
    const { containerEl } = this;
    const settings = this.plugin.data.settings;
    containerEl.empty();
    containerEl.createEl("h2", { text: "Group Brain Sync" });
    containerEl.createEl("p", {
      text: "Markdown만 Personal Brain으로 증분 동기화합니다. 플러그인은 Vault에 파일을 쓰지 않습니다.",
      cls: "setting-item-description",
    });

    new Setting(containerEl)
      .setName("API Base URL")
      .setDesc("Group Brain 서버 주소입니다. /v1은 생략할 수 있습니다.")
      .addText((text) =>
        text
          .setPlaceholder("http://localhost:8000")
          .setValue(settings.apiBaseUrl)
          .onChange(async (value) => this.plugin.updateSettings({ apiBaseUrl: value.trim() })),
      );

    new Setting(containerEl)
      .setName("Personal API Token")
      .setDesc("웹에서 발급한 토큰입니다. Obsidian 플러그인 데이터에 로컬 저장됩니다.")
      .addText((text) => {
        text.inputEl.type = "password";
        text.inputEl.autocomplete = "off";
        text.inputEl.spellcheck = false;
        text
          .setPlaceholder("gbp_…")
          .setValue(settings.apiToken)
          .onChange(async (value) => this.plugin.updateSettings({ apiToken: value.trim() }));
      });

    new Setting(containerEl)
      .setName("Vault alias")
      .setDesc("Group에서 출처로 표시할 별칭입니다.")
      .addText((text) =>
        text
          .setPlaceholder(this.app.vault.getName())
          .setValue(settings.vaultAlias)
          .onChange(async (value) => this.plugin.updateSettings({ vaultAlias: value })),
      );

    new Setting(containerEl)
      .setName("Vault ID")
      .setDesc("서버에서 만든 Personal Brain Vault의 ID입니다.")
      .addText((text) =>
        text
          .setPlaceholder("Vault UUID")
          .setValue(settings.vaultId)
          .onChange(async (value) => this.plugin.updateSettings({ vaultId: value.trim() })),
      );

    new Setting(containerEl)
      .setName("Personal Brain Vault 만들기")
      .setDesc(
        settings.vaultId
          ? "이미 Vault ID가 있습니다. 새 Vault를 만들려면 ID를 먼저 비우세요."
          : "현재 별칭으로 서버에 빈 Vault를 만듭니다.",
      )
      .addButton((button) =>
        button
          .setButtonText("Vault 만들기")
          .setCta()
          .setDisabled(Boolean(settings.vaultId))
          .onClick(async () => {
            await this.plugin.createVault();
            this.display();
          }),
      );

    const vaultState = settings.vaultId ? this.plugin.data.syncStates[settings.vaultId] : undefined;
    new Setting(containerEl)
      .setName("Sync now")
      .setDesc(
        vaultState
          ? `마지막 성공: ${new Date(vaultState.syncedAt).toLocaleString()} · ${vaultState.manifest.files.length}개 노트`
          : "최초 실행은 전체 Markdown manifest를 검사합니다. 이후에는 서버가 요청한 변경 blob만 업로드합니다.",
      )
      .addButton((button) =>
        button.setButtonText("지금 동기화").onClick(async () => {
          await this.plugin.syncNow();
          this.display();
        }),
      );
  }
}
