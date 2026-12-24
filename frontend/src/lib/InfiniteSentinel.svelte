<script lang="ts">
  import { onMount } from 'svelte';
  let { onNearEnd, loading = false }: { onNearEnd: () => void; loading?: boolean } = $props();
  let el = $state<HTMLElement | null>(null);

  onMount(() => {
    const target = el;
    if (!target) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) onNearEnd();
      },
      { rootMargin: '300px' },
    );
    observer.observe(target);
    return () => observer.disconnect();
  });
</script>

<div bind:this={el} class="sentinel" role="status" aria-live="polite">
  {#if loading}<p class="muted">Loading…</p>{/if}
</div>
