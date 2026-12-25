<script lang="ts" module>
  /** How many sheets are open; gestures on the page underneath (pull-to-refresh) stay off while any is.
   *  Plain (not $state): read only in event handlers, and the mount effect both reads and writes it. */
  export const sheets = { open: 0 };
</script>

<script lang="ts">
  import type { Snippet } from 'svelte';
  import { backCloses } from './backCloses.svelte';

  // A bottom sheet over the screen: shown while mounted. X, the backdrop, Cancel (via `close`) and Android Back
  // all close it; with unsaved edits (`dirty`) they ask first.
  let {
    title,
    dirty = false,
    onclose,
    children,
  }: {
    title: string;
    dirty?: boolean;
    onclose: () => void;
    children: Snippet<[close: () => void]>;
  } = $props();

  function close() {
    if (dirty && !confirm('Discard your changes?')) return;
    onclose();
  }

  backCloses(() => true, close);

  $effect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    sheets.open += 1;
    return () => {
      sheets.open -= 1;
      document.body.style.overflow = prev;
    };
  });
</script>

<div class="sheet-backdrop" onclick={close} aria-hidden="true"></div>
<div class="sheet" role="dialog" aria-modal="true" aria-label={title}>
  <div class="sheet-head">
    <strong>{title}</strong>
    <button type="button" class="sheet-x" aria-label="Close" onclick={close}>✕</button>
  </div>
  <div class="sheet-body">{@render children(close)}</div>
</div>

<style>
  .sheet-backdrop { position: fixed; inset: 0; z-index: 200; background: rgb(0 0 0 / 0.6); }
  .sheet {
    position: fixed; left: 0; right: 0; bottom: 0; z-index: 201;
    max-width: 672px; max-height: 85vh; margin: 0 auto; overflow-y: auto;
    background: var(--surface); border: 1px solid var(--border); border-bottom: 0; border-radius: 16px 16px 0 0;
    padding: 0.5rem calc(1rem + env(safe-area-inset-right)) calc(1rem + env(safe-area-inset-bottom)) calc(1rem + env(safe-area-inset-left));
  }
  .sheet-head { display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; min-width: 0; }
  .sheet-head strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .sheet-x { border: 0; background: none; min-width: 44px; flex-shrink: 0; font-size: 1.1rem; }
  .sheet-body { display: grid; gap: 0.75rem; min-width: 0; }
</style>
