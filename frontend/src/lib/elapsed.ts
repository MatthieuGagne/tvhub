/** How long ago `since` was, as a compact label: "12s", "1m 05s"; empty without a valid start. */
export function elapsedLabel(since: string | number | null | undefined, now = Date.now()): string {
  if (since == null) return '';
  const start = typeof since === 'number' ? since : Date.parse(since);
  if (!Number.isFinite(start)) return '';
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, '0')}s`;
}
