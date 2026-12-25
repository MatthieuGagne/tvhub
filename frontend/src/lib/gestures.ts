import type { Attachment } from 'svelte/attachments';

export const LONG_PRESS_MS = 500;
/** Finger travel that turns a press into a scroll and cancels it. */
const MOVE_TOLERANCE_PX = 10;

/**
 * Calls `onlong` when the element is held for `LONG_PRESS_MS` without moving, and swallows the click that
 * the release would otherwise fire. Also suppresses the native context menu (Android long-press on images).
 */
export function longPress(onlong: () => void, ms = LONG_PRESS_MS): Attachment<HTMLElement> {
  return (node) => {
    let timer: number | undefined;
    let startX = 0;
    let startY = 0;
    let fired = false;

    const cancel = () => {
      window.clearTimeout(timer);
      timer = undefined;
    };
    const down = (e: PointerEvent) => {
      if (e.button !== 0) return;
      cancel();
      fired = false;
      startX = e.clientX;
      startY = e.clientY;
      timer = window.setTimeout(() => {
        timer = undefined;
        fired = true;
        onlong();
      }, ms);
    };
    const move = (e: PointerEvent) => {
      if (timer !== undefined && Math.hypot(e.clientX - startX, e.clientY - startY) > MOVE_TOLERANCE_PX) cancel();
    };
    const click = (e: MouseEvent) => {
      if (!fired) return;
      fired = false;
      e.preventDefault();
      e.stopImmediatePropagation();
    };
    const contextmenu = (e: Event) => e.preventDefault();

    node.addEventListener('pointerdown', down);
    node.addEventListener('pointermove', move);
    node.addEventListener('pointerup', cancel);
    node.addEventListener('pointercancel', cancel);
    node.addEventListener('pointerleave', cancel);
    node.addEventListener('click', click, true);
    node.addEventListener('contextmenu', contextmenu);
    return () => {
      cancel();
      node.removeEventListener('pointerdown', down);
      node.removeEventListener('pointermove', move);
      node.removeEventListener('pointerup', cancel);
      node.removeEventListener('pointercancel', cancel);
      node.removeEventListener('pointerleave', cancel);
      node.removeEventListener('click', click, true);
      node.removeEventListener('contextmenu', contextmenu);
    };
  };
}

/** Pull distance (px) that triggers a refresh. */
export const PULL_THRESHOLD_PX = 64;
const PULL_MAX_PX = 96;

/** How far the indicator follows a finger dragged `dy` px down: damped, capped, never negative. */
export function pullOffset(dy: number): number {
  return Math.min(Math.max(dy, 0) * 0.5, PULL_MAX_PX);
}
