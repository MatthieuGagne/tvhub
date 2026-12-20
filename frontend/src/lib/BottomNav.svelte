<script lang="ts">
  import { TABS, type Tab, type TabId } from './navTabs';

  let { active, onselect }: { active: TabId | null; onselect: (tab: Tab) => void } = $props();
</script>

<nav class="bottom-nav" aria-label="Main">
  {#each TABS as tab (tab.id)}
    <button
      type="button"
      class:active={tab.id === active}
      aria-current={tab.id === active ? 'page' : undefined}
      onclick={() => onselect(tab)}
    >
      {tab.label}
    </button>
  {/each}
</nav>

<style>
  .bottom-nav {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 0.15rem;
  }
  .bottom-nav button {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 48px;
    min-width: 0;
    padding: 0.4rem 0.15rem;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
    font-size: 0.78rem;
    line-height: 1.1;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .bottom-nav button.active {
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 15%, transparent);
    font-weight: 600;
  }
  .bottom-nav button.active::before {
    content: '';
    position: absolute;
    top: 0;
    left: 22%;
    right: 22%;
    height: 2px;
    background: var(--accent);
    border-radius: 0 0 2px 2px;
  }
</style>
