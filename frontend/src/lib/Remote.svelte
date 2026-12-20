<script lang="ts">
  import { describe, type RemoteApp } from './api';
  import { tv } from './tv';

  let {
    tvDown = false,
    standby = false,
    onwoke,
  }: { tvDown?: boolean; standby?: boolean; onwoke?: () => Promise<void> | void } = $props();

  let waking = $state(false);

  async function wake() {
    if (waking) return;
    waking = true;
    error = null;
    try {
      await tv.wake();
    } catch (e) {
      error = describe(e);
    } finally {
      try { await onwoke?.(); } catch (e) { error = describe(e); } finally { waking = false; }
    }
  }

  type Button = { key: string; label: string; title: string };

  // The button set is data so it can later be filtered and reordered (#27).
  const GROUPS: Button[][] = [
    [
      { key: 'Power', label: '', title: 'Power' },
      { key: 'Back', label: '←', title: 'Back' },
      { key: 'Home', label: '⌂', title: 'Home' },
      { key: 'Info', label: '✱', title: 'Options' },
    ],
    [
      { key: 'Rev', label: '⏪', title: 'Rewind' },
      { key: 'Play', label: '⏯', title: 'Play / pause' },
      { key: 'Fwd', label: '⏩', title: 'Fast forward' },
      { key: 'InstantReplay', label: '↺', title: 'Instant replay' },
    ],
    [
      { key: 'VolumeDown', label: '🔉', title: 'Volume down' },
      { key: 'VolumeMute', label: '🔇', title: 'Mute' },
      { key: 'VolumeUp', label: '🔊', title: 'Volume up' },
    ],
  ];

  // Desktop shortcuts while the Remote screen is open.
  const SHORTCUTS: Record<string, string> = {
    ArrowUp: 'Up',
    ArrowDown: 'Down',
    ArrowLeft: 'Left',
    ArrowRight: 'Right',
    Enter: 'Select',
    Backspace: 'Back',
    ' ': 'Play',
  };

  let apps = $state<RemoteApp[]>([]);
  let error = $state<string | null>(null);
  // Keys are sent one at a time, in order, so typed text arrives intact.
  let queue: Promise<void> = Promise.resolve();

  function press(key: string) {
    if (tvDown) return;
    queue = queue.then(async () => {
      try {
        await tv.press(key);
        error = null;
      } catch (e) {
        error = describe(e);
      }
    });
  }

  async function launch(app: RemoteApp) {
    if (tvDown) return;
    try {
      await tv.launchApp(app.id);
      error = null;
    } catch (e) {
      error = describe(e);
    }
  }

  function onkeydown(e: KeyboardEvent) {
    const target = e.target as HTMLElement;
    if (e.ctrlKey || e.metaKey || e.altKey || target.matches('input, textarea, select')) return;
    const key = SHORTCUTS[e.key];
    if (!key) return;
    e.preventDefault();
    press(key);
  }

  // The field always holds one invisible character: phone keyboards send no delete
  // event for an empty field, so Backspace would never reach the TV.
  const SENTINEL = '\u200B';

  function keepSentinel(e: Event) {
    const input = e.currentTarget as HTMLInputElement;
    if (input.value !== SENTINEL) input.value = SENTINEL;
    input.setSelectionRange(1, 1);
  }

  // beforeinput works with phone keyboards, which often report keydown as "Unidentified".
  function onbeforeinput(e: InputEvent) {
    e.preventDefault();
    if (e.inputType === 'deleteContentBackward') press('Backspace');
    else if (e.inputType === 'insertLineBreak' || e.inputType === 'insertParagraph') press('Enter');
    else if (e.data) for (const ch of e.data) press(`Lit_${ch}`);
  }

  function onfieldkeydown(e: KeyboardEvent) {
    // Enter in a single-line input fires no beforeinput.
    if (e.key === 'Enter') {
      e.preventDefault();
      press('Enter');
    }
  }

  async function loadApps() {
    try {
      apps = await tv.apps();
    } catch (e) {
      error = describe(e);
    }
  }

  // Standby skips the fetch; once the TV is up (on mount or after waking), load the shelf once.
  let appsLoaded = false;
  $effect(() => {
    if (tvDown) {
      appsLoaded = false;
      return;
    }
    if (!appsLoaded && apps.length === 0) {
      appsLoaded = true;
      void loadApps();
    }
  });
</script>

<svelte:window {onkeydown} />

{#if error}<div class="card error">{error}</div>{/if}

<div class="card remote">
  <div class="dpad">
    <button class="up" title="Up" disabled={tvDown} onclick={() => press('Up')}>▲</button>
    <button class="left" title="Left" disabled={tvDown} onclick={() => press('Left')}>◀</button>
    <button class="ok primary" title="OK" disabled={tvDown} onclick={() => press('Select')}>OK</button>
    <button class="right" title="Right" disabled={tvDown} onclick={() => press('Right')}>▶</button>
    <button class="down" title="Down" disabled={tvDown} onclick={() => press('Down')}>▼</button>
  </div>
  {#each GROUPS as group, i (i)}
    <div class="keys">
      {#each group as b (b.key)}
        <button
          title={b.key === 'Power' && waking ? 'Turning on…' : b.title}
          aria-label={b.title}
          disabled={b.key === 'Power' && standby ? waking : tvDown}
          onclick={() => (b.key === 'Power' && standby ? wake() : press(b.key))}
        >
          {#if b.key === 'Power'}
            <svg class="power" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 3v9" />
              <path d="M6.3 6.3a8 8 0 1 0 11.4 0" />
            </svg>
          {:else}{b.label}{/if}
        </button>
      {/each}
    </div>
  {/each}
  <span class="muted">Type on the TV</span>
  <input
    aria-label="Type on the TV"
    autocomplete="off"
    autocapitalize="off"
    spellcheck="false"
    value={SENTINEL}
    disabled={tvDown}
    {onbeforeinput}
    onkeydown={onfieldkeydown}
    oninput={keepSentinel}
    onfocus={keepSentinel}
    onclick={keepSentinel}
  />
</div>

{#if apps.length}
  <div class="card">
    <div class="apps">
      {#each apps as app (app.id)}
        <button class="app" class:subscribed={app.subscribed} title={app.name} disabled={tvDown} onclick={() => launch(app)}>
          {#await tv.iconUrl(app.id) then src}<img {src} alt={app.name} loading="lazy" />{:catch}{/await}
        </button>
      {/each}
    </div>
  </div>
{/if}

<style>
  .remote { justify-items: center; }
  .dpad {
    display: grid;
    grid-template-columns: repeat(3, 72px);
    grid-template-rows: repeat(3, 72px);
    gap: 0.4rem;
  }
  .dpad button { font-size: 1.4rem; }
  .up { grid-area: 1 / 2; }
  .left { grid-area: 2 / 1; }
  .ok { grid-area: 2 / 2; border-radius: 50%; }
  .right { grid-area: 2 / 3; }
  .down { grid-area: 3 / 2; }
  .keys { display: flex; gap: 0.5rem; }
  .keys button { min-width: 64px; font-size: 1.2rem; }
  .remote input { width: 100%; box-sizing: border-box; }
  .power { width: 1.2rem; height: 1.2rem; fill: none; stroke: var(--bad); stroke-width: 2.4; stroke-linecap: round; vertical-align: middle; }
  .apps { display: grid; grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: 0.5rem; }
  .app { padding: 0.25rem; }
  .app.subscribed { border-color: var(--ok); }
  .app img { width: 100%; display: block; border-radius: 4px; }
</style>
