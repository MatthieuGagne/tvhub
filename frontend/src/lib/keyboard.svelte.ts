// The on-screen keyboard has no web event; it shows up as the visual viewport losing a large share of its
// height. The baseline is the tallest viewport seen at the current width, so rotation starts a new one.
const OPEN_RATIO = 0.75;

export function isKeyboardOpen(height: number, baseline: number): boolean {
  return height < baseline * OPEN_RATIO;
}

export const keyboard = $state({ open: false });

// Keeps the focused field between the fixed top bar and the keyboard once the keyboard has shrunk the page;
// if it can't fit, its top edge wins.
function revealFocused(topInset: () => number, vv: VisualViewport) {
  const el = document.activeElement;
  if (!(el instanceof HTMLElement) || !el.matches('input, textarea, select, [contenteditable]')) return;
  const { top, bottom } = el.getBoundingClientRect();
  const clearTop = topInset() + 8;
  const clearBottom = vv.offsetTop + vv.height - 8;
  let delta = bottom > clearBottom ? bottom - clearBottom : 0;
  if (top - delta < clearTop) delta = top - clearTop;
  if (delta !== 0) window.scrollBy({ top: delta });
}

export function watchKeyboard(topInset: () => number): () => void {
  const vv = window.visualViewport;
  if (!vv) return () => {};
  let width = vv.width;
  let baseline = vv.height;
  const update = () => {
    if (vv.width !== width) {
      width = vv.width;
      baseline = vv.height;
    }
    baseline = Math.max(baseline, vv.height);
    const open = isKeyboardOpen(vv.height, baseline);
    keyboard.open = open;
    if (open) requestAnimationFrame(() => revealFocused(topInset, vv));
  };
  vv.addEventListener('resize', update);
  return () => vv.removeEventListener('resize', update);
}
