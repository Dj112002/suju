/**
 * "Is the user at the keyboard?" reports for the backend (POST /api/pet/activity).
 *
 * The pet already knows how long the keyboard and mouse have been idle. While they are in
 * use, it tells the backend at most once a minute, so the dashboard's mood rule sees the same
 * activity as the pet's (backend/app/budget/mood.py: sleepy after 20 min without activity).
 */

/** count as "active" when the last key press / mouse move was less than this long ago */
export const ACTIVE_IF_IDLE_UNDER_MS = 60_000;
/** report at most this often (the sleepy rule works in 20-minute steps, so once a minute is plenty) */
export const REPORT_EVERY_MS = 60_000;

export function createActivityReporter(report: () => void) {
  let lastReportAt = 0;
  return {
    /** call on every idle-time reading; returns true when it reported */
    tick(userIdleMs: number, now: number): boolean {
      if (userIdleMs >= ACTIVE_IF_IDLE_UNDER_MS) return false;
      if (lastReportAt !== 0 && now - lastReportAt < REPORT_EVERY_MS) return false;
      lastReportAt = now;
      report();
      return true;
    },
  };
}
