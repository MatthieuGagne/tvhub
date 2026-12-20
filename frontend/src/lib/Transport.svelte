<script lang="ts">
  // The playback row shared by Now Playing and Remote, so both screens lay it out the same way.
  let {
    onpress,
    disabled = false,
    mute = false,
    muteDisabled = false,
  }: {
    onpress: (key: string) => void;
    /** Playback keys need an open app. */
    disabled?: boolean;
    /** Show Mute, which works whenever the TV answers, home screen included. */
    mute?: boolean;
    muteDisabled?: boolean;
  } = $props();

  const KEYS = [
    { key: 'InstantReplay', label: '↺', title: 'Instant replay' },
    { key: 'Rev', label: '⏪', title: 'Rewind' },
    { key: 'Play', label: '⏯', title: 'Play / pause' },
    { key: 'Fwd', label: '⏩', title: 'Fast forward' },
  ];
</script>

<div class="row transport">
  {#each KEYS as b (b.key)}
    <button type="button" title={b.title} aria-label={b.title} {disabled} onclick={() => onpress(b.key)}>{b.label}</button>
  {/each}
  {#if mute}
    <button type="button" title="Mute" aria-label="Mute" disabled={muteDisabled} onclick={() => onpress('VolumeMute')}>🔇</button>
  {/if}
</div>

<style>
  .transport { flex-wrap: nowrap; justify-content: center; gap: 0.5rem; }
  .transport button { font-size: 1.2rem; min-width: 3rem; }
</style>
