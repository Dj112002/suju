/**
 * The speech bubble above SuJu's head. Drawn by the app (HTML), not by Rive,
 * so the text can be translated later (Architecture §4.7).
 * The bubble never catches the mouse: clicks go straight through it.
 */
import type { Point, Size } from '../shared/brain/types';
import { placeNearPet } from '../shared/layout';

export class Bubble {
  private hideTimer: ReturnType<typeof setTimeout> | null = null;
  private shownUntil = 0;

  constructor(private readonly el: HTMLElement) {}

  /** Show `text` for `durationMs`. textContent (not innerHTML), so text can never become code. */
  show(text: string, durationMs: number): void {
    this.el.textContent = text;
    this.el.classList.add('visible');
    this.shownUntil = Date.now() + durationMs;
    if (this.hideTimer) clearTimeout(this.hideTimer);
    this.hideTimer = setTimeout(() => this.hide(), durationMs);
  }

  hide(): void {
    this.el.classList.remove('visible');
    this.shownUntil = 0;
  }

  get isVisible(): boolean {
    return Date.now() < this.shownUntil;
  }

  /** What it shows and until when (null when hidden), to hand it over to the panel. */
  current(): { text: string; until: number } | null {
    return this.isVisible ? { text: this.el.textContent ?? '', until: this.shownUntil } : null;
  }

  /** Follow SuJu (called every frame). */
  follow(box: Point, petSize: number, stage: Size): void {
    if (!this.isVisible) return;
    const size = { width: this.el.offsetWidth, height: this.el.offsetHeight };
    const p = placeNearPet(box, petSize, size, stage);
    this.el.style.transform = `translate(${Math.round(p.x)}px, ${Math.round(p.y)}px)`;
  }
}
