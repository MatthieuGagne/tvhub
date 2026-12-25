import type { Attachment } from 'svelte/attachments';

export const LONG_PRESS_MS = 500;
/** Finger travel that turns a press into a scroll and cancels it. */
const MOVE_TOLERANCE_PX = 10;

/**
 * Calls `onlong` when the element is held for `LONG_PRESS_MS` without moving, and swallows the click that
 * the release would otherwise fire. Also suppresses the native context menu (Android long-press on images).
 */
export function longPress(onlong: () => void): Attachment<HTMLElement> {
  return (node) => {
    let timer: number | undefined;
    let startX = 0;
    let startY = 0;
    let fired = false;

    const cancel = () => {
      window.clearTimeout(timer);
      timer = undefined;
    };
    const handlers: [string, (e: never) => void, boolean?][] = [
      ['pointerdown', (e: PointerEvent) => {
        if (e.button !== 0) return;
        cancel();
        fired = false;
        startX = e.clientX;
        startY = e.clientY;
        timer = window.setTimeout(() => {
          timer = undefined;
          fired = true;
          onlong();
        }, LONG_PRESS_MS);
      }],
      ['pointermove', (e: PointerEvent) => {
        if (timer === undefined) return;
        const dx = e.clientX - startX;
        const dy = e.clientY - startY;
        if (dx * dx + dy * dy > MOVE_TOLERANCE_PX ** 2) cancel();
      }],
      ['pointerup', cancel],
      ['pointercancel', cancel],
      ['pointerleave', cancel],
      ['click', (e: MouseEvent) => {
        if (!fired) return;
        fired = false;
        e.preventDefault();
        e.stopImmediatePropagation();
      }, true],
      ['contextmenu', (e: Event) => e.preventDefault()],
    ];

    for (const [type, fn, capture] of handlers) node.addEventListener(type, fn as EventListener, capture);
    return () => {
      cancel();
      for (const [type, fn, capture] of handlers) node.removeEventListener(type, fn as EventListener, capture);
    };
  };
}

/** Pull distance (px) that triggers a refresh. */
export const PULL_THRESHOLD_PX = 64;
export const PULL_MAX_PX = 96;
/** Indicator height while the refresh runs. */
export const PULL_REST_PX = 44;

/** How far the indicator follows a finger dragged `dy` px down: damped, capped, never negative. */
export function pullOffset(dy: number): number {
  return Math.min(Math.max(dy, 0) * 0.5, PULL_MAX_PX);
}
