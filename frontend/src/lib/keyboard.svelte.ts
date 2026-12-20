// The on-screen keyboard has no web event; it shows up as the visual viewport losing a large share of its
// height. The baseline is the tallest viewport seen at the current width, so rotation starts a new one.
const OPEN_RATIO = 0.75;

export function isKeyboardOpen(height: number, baseline: number): boolean {
  return height < baseline * OPEN_RATIO;
}

export const keyboard = $state({ open: false });

// Keeps the focused field clear of the fixed top bar once the keyboard has shrunk the page.
function revealFocused(topInset: () => number) {
  const el = document.activeElement;
  if (!(el instanceof HTMLElement) || !el.matches('input, textarea, select, [contenteditable]')) return;
  const top = el.getBoundingClientRect().top;
  const clear = topInset() + 8;
  if (top < clear) window.scrollBy({ top: top - clear });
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
    if (open) requestAnimationFrame(() => revealFocused(topInset));
  };
  vv.addEventListener('resize', update);
  return () => vv.removeEventListener('resize', update);
}
