// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LONG_PRESS_MS, PULL_MAX_PX, PULL_THRESHOLD_PX, longPress, pullOffset } from './gestures';

function pointer(type: string, x = 0, y = 0) {
  return new PointerEvent(type, { clientX: x, clientY: y, button: 0, bubbles: true });
}

describe('longPress', () => {
  let node: HTMLButtonElement;
  let onlong: () => void;
  let onclick: () => void;
  let detach: () => void;

  beforeEach(() => {
    vi.useFakeTimers();
    node = document.createElement('button');
    onclick = vi.fn();
    node.addEventListener('click', onclick);
    onlong = vi.fn();
    detach = longPress(onlong)(node) as () => void;
  });
  afterEach(() => {
    detach();
    vi.useRealTimers();
  });

  it('fires after the hold and swallows the release click', () => {
    node.dispatchEvent(pointer('pointerdown'));
    vi.advanceTimersByTime(LONG_PRESS_MS);
    node.dispatchEvent(pointer('pointerup'));
    node.click();
    expect(onlong).toHaveBeenCalledOnce();
    expect(onclick).not.toHaveBeenCalled();
    node.click();
    expect(onclick).toHaveBeenCalledOnce();
  });

  it('a short tap is a normal click', () => {
    node.dispatchEvent(pointer('pointerdown'));
    vi.advanceTimersByTime(LONG_PRESS_MS - 100);
    node.dispatchEvent(pointer('pointerup'));
    vi.advanceTimersByTime(1000);
    node.click();
    expect(onlong).not.toHaveBeenCalled();
    expect(onclick).toHaveBeenCalledOnce();
  });

  it('moving the finger (scrolling) cancels it', () => {
    node.dispatchEvent(pointer('pointerdown', 0, 0));
    node.dispatchEvent(pointer('pointermove', 0, 30));
    vi.advanceTimersByTime(LONG_PRESS_MS * 2);
    expect(onlong).not.toHaveBeenCalled();
  });
});

describe('pullOffset', () => {
  it('ignores upward drags, damps and caps the pull', () => {
    expect(pullOffset(-50)).toBe(0);
    expect(pullOffset(2 * PULL_THRESHOLD_PX)).toBe(PULL_THRESHOLD_PX);
    expect(pullOffset(10_000)).toBe(PULL_MAX_PX);
  });
});
