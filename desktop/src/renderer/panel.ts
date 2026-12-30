/**
 * The small cost panel that pops up when you hover over SuJu (Architecture §3.7, §4.5).
 *
 *   SuJu                           happy
 *   💬 that one was $0.84 😮          (her message, only while she talks)
 *   $23.10 left               of $35.00
 *   ██████████████░░░░░░░░
 *   Today      $1.05 · 508k tokens
 *   Burn rate  $0.42/h · about 55 h left
 *   anthropic  $15.80 left · today $0.85
 *   openai     $7.30 left · today $0.20
 *   [📌 Pin here]                demo data
 *
 * If the backend can't be reached it says "can't reach tracker" and shows no
 * numbers at all (the last ones could be stale). Demo data is labelled as such.
 *
 * Built with createElement + textContent only (never innerHTML), so no data
 * can ever be turned into code.
 */
import type { Mood, Point, Rect, Size } from '../shared/brain/types';
import type { PetMode } from '../shared/settings';
import { formatRunway, formatTokens, formatUsd } from '../shared/format';
import { placeNearPet } from '../shared/layout';
import { CANT_REACH, firstToRunOut, unpricedNote, leftRatio, providerName, shownSummary, type SpendState } from '../shared/spend';

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className: string, text = ''): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  if (text) node.textContent = text;
  return node;
}

export class Panel {
  private readonly moodChip = el('span', 'chip');
  private readonly speech = el('div', 'speech');
  private speechTimer: ReturnType<typeof setTimeout> | null = null;
  private speechUntil = 0;
  private readonly left = el('div', 'big');
  private readonly of = el('div', 'muted');
  private readonly barFill = el('div', 'bar-fill');
  private readonly today = el('div', 'value');
  private readonly pace = el('div', 'value');
  /** "3 calls today with no price…" (hidden when every call was priced) */
  private readonly unpriced = el('div', 'row unpriced');
  private readonly providers = el('div', 'providers');
  private readonly pinButton = el('button', 'pin');
  private readonly source = el('span', 'source');
  /** Normal mode: today's date instead of money */
  private readonly companion = el('div', 'companion');
  /** the money parts, hidden in Normal mode */
  private readonly costParts: HTMLElement[];
  private open = false;

  constructor(
    private readonly root: HTMLElement,
    onTogglePin: () => void,
  ) {
    const header = el('div', 'row header');
    header.append(el('span', 'title', 'SuJu'), this.moodChip);

    const money = el('div', 'row money');
    money.append(this.left, this.of);

    const bar = el('div', 'bar');
    bar.append(this.barFill);

    const todayRow = el('div', 'row');
    todayRow.append(el('div', 'label', 'Today'), this.today);
    const paceRow = el('div', 'row');
    paceRow.append(el('div', 'label', 'Burn rate'), this.pace);

    const footer = el('div', 'row footer');
    this.pinButton.type = 'button';
    this.pinButton.addEventListener('click', onTogglePin);
    footer.append(this.pinButton, this.source);

    this.speech.setAttribute('role', 'status');
    this.costParts = [money, bar, todayRow, this.unpriced, paceRow, this.providers];
    root.append(header, this.speech, this.companion, ...this.costParts, footer);
  }

  /** Refresh the numbers. */
  update(spend: SpendState | null, mood: Mood, pinned: boolean, mode: PetMode = 'developer'): void {
    const normal = mode === 'normal';
    this.companion.hidden = !normal;
    for (const part of this.costParts) part.hidden = normal;
    this.companion.textContent = normal
      ? new Date().toLocaleString(undefined, { weekday: 'long', day: 'numeric', month: 'long', hour: 'numeric', minute: '2-digit' })
      : '';
    const summary = shownSummary(spend);
    const offline = spend?.kind === 'http' && spend.status === 'offline';
    this.moodChip.textContent = mood;
    this.moodChip.dataset.mood = mood;

    if (summary && summary.leftUsd !== null) {
      this.left.textContent = `${formatUsd(summary.leftUsd)} left`;
      this.of.textContent = summary.creditsUsd !== null ? `of ${formatUsd(summary.creditsUsd)}` : '';
    } else {
      this.left.textContent = offline ? CANT_REACH : summary ? 'No credits entered' : 'connecting…';
      this.of.textContent = '';
    }
    const ratio = leftRatio(summary);
    this.barFill.style.width = `${Math.round((ratio ?? 0) * 100)}%`;
    this.barFill.dataset.level = ratio === null ? 'none' : ratio < 0.1 ? 'low' : ratio <= 0.4 ? 'mid' : 'ok';

    this.today.textContent = summary
      ? `${formatUsd(summary.spentTodayUsd)} · ${formatTokens(summary.tokensToday)} tokens`
      : '--';
    // The runway is the provider that runs out first; name it (money can't move between providers).
    const soonest = firstToRunOut(summary);
    const runwayText =
      summary?.runwayHours == null
        ? 'no recent spend'
        : soonest && summary.providers.length > 1
          ? `${providerName(soonest.provider)} runs out in ${formatRunway(summary.runwayHours)}`
          : `${formatRunway(summary.runwayHours)} left`;
    this.pace.textContent = summary ? `${formatUsd(summary.burnRatePerHourUsd)}/h · ${runwayText}` : '--';

    this.providers.replaceChildren(
      ...(summary?.providers ?? []).map((p) => {
        const row = el('div', 'row');
        const parts = [p.leftUsd === null ? 'no credits' : `${formatUsd(p.leftUsd)} left`];
        if (p.spentTodayUsd !== null) parts.push(`today ${formatUsd(p.spentTodayUsd)}`);
        // Each provider's own runway; the one that runs out first is marked.
        if (p.daysLeft !== null) parts.push(`lasts ${formatRunway(p.daysLeft * 24)}`);
        const first = p === soonest && summary!.providers.length > 1;
        if (first) {
          row.classList.add('runs-out-first');
          parts.push('runs out first');
        }
        row.append(el('div', 'label provider', providerName(p.provider)), el('div', 'value', parts.join(' · ')));
        return row;
      }),
    );

    // Usage the backend couldn't price is left out of every $ number; say so instead of hiding it.
    const note = normal ? null : unpricedNote(summary);
    this.unpriced.textContent = note ? `⚠️ ${note}` : '';
    this.unpriced.hidden = note === null;

    this.pinButton.textContent = pinned ? '📌 Unpin' : '📌 Pin here';
    const status = spend?.status ?? 'connecting';
    this.source.textContent = normal
      ? 'companion mode'
      : spend?.kind === 'mock' ? 'demo data' : status === 'live' ? 'live' : status === 'offline' ? 'offline' : 'connecting…';
    this.source.dataset.status = normal ? 'demo' : spend?.kind === 'mock' ? 'demo' : status;
  }

  /** Show SuJu's message inside the panel (instead of the speech bubble) for `durationMs`. */
  say(text: string, durationMs: number): void {
    this.speech.textContent = `💬 ${text}`;
    this.speech.classList.add('visible');
    this.speechUntil = Date.now() + durationMs;
    if (this.speechTimer) clearTimeout(this.speechTimer);
    this.speechTimer = setTimeout(() => this.clearSpeech(), durationMs);
  }

  /** Is she "talking" in the panel right now? */
  get isTalking(): boolean {
    return this.open && Date.now() < this.speechUntil;
  }

  private clearSpeech(): void {
    this.speech.classList.remove('visible');
    this.speech.textContent = '';
    this.speechUntil = 0;
  }

  show(): void {
    this.open = true;
    this.root.classList.add('visible');
  }

  hide(): void {
    this.open = false;
    this.clearSpeech();
    this.root.classList.remove('visible');
  }

  get isOpen(): boolean {
    return this.open;
  }

  /** Where the panel is, for mouse hit-testing (null when closed). */
  rect(): Rect | null {
    if (!this.open) return null;
    const r = this.root.getBoundingClientRect();
    return { x: r.left, y: r.top, width: r.width, height: r.height };
  }

  /** Stay next to SuJu (called every frame while open). */
  follow(box: Point, petSize: number, stage: Size): void {
    if (!this.open) return;
    const size = { width: this.root.offsetWidth, height: this.root.offsetHeight };
    const p = placeNearPet(box, petSize, size, stage);
    this.root.style.transform = `translate(${Math.round(p.x)}px, ${Math.round(p.y)}px)`;
  }
}
