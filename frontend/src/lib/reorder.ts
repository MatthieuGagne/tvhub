/**
 * Drag-to-reorder geometry for a vertical list. Indexes are into the loaded items; the playlist's own
 * order is the items' absolute `position`, so paged lists reorder correctly.
 */

/** Slot the dragged card (at index `from`) lands in when its centre is at `y`. */
export function dropIndex(centres: number[], from: number, y: number): number {
  let to = 0;
  centres.forEach((c, i) => {
    if (i !== from && c < y) to++;
  });
  return to;
}

/** How far card `i` slides to make room while card `from` hovers over slot `to`; `h` is one slot's height. */
export function shiftFor(i: number, from: number, to: number, h: number): number {
  if (from < to && i > from && i <= to) return -h;
  if (to < from && i >= to && i < from) return h;
  return 0;
}

/** Playlist position to move the dragged item to, or null when it was dropped where it started. */
export function targetPosition(items: { position: number }[], from: number, to: number): number | null {
  return from === to ? null : items[to].position;
}
