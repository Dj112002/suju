/**
 * Small pure helpers that turn numbers into short, friendly text.
 * Used by the speech bubbles, the cost panel and the tray menu.
 */

/** 6.4 → "$6.40"; 0.004 → "$0.004" (tiny amounts keep a significant digit); null → "--" */
export function formatUsd(usd: number | null | undefined): string {
  if (usd === null || usd === undefined || !Number.isFinite(usd)) return '--';
  const sign = usd < 0 ? '-' : '';
  const abs = Math.abs(usd);
  if (abs > 0 && abs < 0.01) return `${sign}$${abs.toFixed(3)}`;
  if (abs >= 1000) return `${sign}$${Math.round(abs).toLocaleString('en-US')}`;
  return `${sign}$${abs.toFixed(2)}`;
}

/** 950 → "950"; 12_300 → "12.3k"; 2_500_000 → "2.5M" */
export function formatTokens(tokens: number | null | undefined): string {
  if (tokens === null || tokens === undefined || !Number.isFinite(tokens) || tokens < 0) return '--';
  if (tokens < 1000) return String(Math.round(tokens));
  if (tokens < 1_000_000) return `${trimZero((tokens / 1000).toFixed(1))}k`;
  return `${trimZero((tokens / 1_000_000).toFixed(1))}M`;
}

/** 0.384 → "38" (no % sign, so it can go into "{pct}%") */
export function formatPercentNumber(ratio: number): string {
  return String(Math.round(Math.max(0, Math.min(1, ratio)) * 100));
}

/** Hours of runway → "about 40 min" / "about 9 h" / "about 3 days"; null → "--" */
export function formatRunway(hours: number | null | undefined): string {
  if (hours === null || hours === undefined || !Number.isFinite(hours) || hours < 0) return '--';
  if (hours < 1) return `about ${Math.max(1, Math.round(hours * 60))} min`;
  if (hours < 48) return `about ${Math.round(hours)} h`;
  return `about ${Math.round(hours / 24)} days`;
}

/** "12.0" → "12" */
function trimZero(text: string): string {
  return text.endsWith('.0') ? text.slice(0, -2) : text;
}
