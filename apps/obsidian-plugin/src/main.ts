import { Notice, Plugin } from "obsidian";

export default class GroupBrainSyncPlugin extends Plugin {
  override async onload(): Promise<void> {
    this.addCommand({
      id: "sync-now",
      name: "Sync now",
      callback: () => new Notice("Group Brain sync is not configured yet."),
    });
  }
}
