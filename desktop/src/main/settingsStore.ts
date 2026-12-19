/**
 * Load and save the settings file (JSON) in the app's user-data folder.
 * On a Mac: ~/Library/Application Support/SuJu/settings.json
 *
 * Saving is "atomic": write to a temporary file, then rename it over the old
 * one, so a crash mid-save can never leave a half-written file.
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { DEFAULT_SETTINGS, sanitizeSettings, type DesktopSettings } from '../shared/settings';

export class SettingsStore {
  private readonly file: string;
  private current: DesktopSettings;
  private saveTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(folder: string) {
    this.file = path.join(folder, 'settings.json');
    this.current = this.load();
  }

  get(): DesktopSettings {
    return this.current;
  }

  /** Replace the settings (already validated) and save them shortly. */
  set(next: DesktopSettings): void {
    this.current = next;
    this.scheduleSave();
  }

  /** Write now (used when quitting). */
  flush(): void {
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = null;
    try {
      mkdirSync(path.dirname(this.file), { recursive: true });
      const tmp = `${this.file}.tmp`;
      writeFileSync(tmp, `${JSON.stringify(this.current, null, 2)}\n`, 'utf8');
      renameSync(tmp, this.file);
    } catch (error) {
      console.warn('[settings] could not save:', error);
    }
  }

  private load(): DesktopSettings {
    try {
      return sanitizeSettings(JSON.parse(readFileSync(this.file, 'utf8')));
    } catch {
      return DEFAULT_SETTINGS; // first run, or a broken file: start fresh
    }
  }

  private scheduleSave(): void {
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.flush(), 400);
  }
}
