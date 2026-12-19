<script lang="ts">
  import { api, describe } from './api';
  import { loadSettings, saveSettings } from './settings';

  let { onSaved }: { onSaved: () => void } = $props();

  const initial = loadSettings();
  let baseUrl = $state(initial.baseUrl);
  let token = $state(initial.token);
  let busy = $state(false);
  let status = $state<{ ok: boolean; text: string } | null>(null);

  async function save(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    status = null;
    saveSettings({ baseUrl, token });
    try {
      await api.health();
      status = { ok: true, text: 'Connected' };
      onSaved();
    } catch (e) {
      status = { ok: false, text: describe(e) };
    } finally {
      busy = false;
    }
  }
</script>

<form class="card" onsubmit={save}>
  <label>
    <span class="muted">Server URL</span>
    <input type="url" placeholder="https://tvhub-….run.app" bind:value={baseUrl} />
  </label>
  <label>
    <span class="muted">App token</span>
    <input type="password" autocomplete="off" bind:value={token} />
  </label>
  <button class="primary" type="submit" disabled={busy}>Save</button>
  {#if status}
    <p class={status.ok ? 'muted' : 'error'}>{status.text}</p>
  {/if}
</form>

<style>
  label { display: grid; gap: 0.35rem; }
  p { margin: 0; }
</style>
