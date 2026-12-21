<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe } from './api';
  import { deviceByMac } from './devices';
  import { confirm, type FoundTv } from './discovery';
  import { nativeHttp } from './nativeHttp';
  import { isNative } from './platform';
  import { loadSettings, resolveToken, saveSettings } from './settings';
  import { tv } from './tv';

  let { onSaved }: { onSaved: () => void } = $props();

  const native = isNative();
  const initial = loadSettings();
  let baseUrl = $state(initial.baseUrl);
  let tokenInput = $state('');
  let hasToken = $state(Boolean(initial.token));
  let busy = $state(false);
  let status = $state<{ ok: boolean; text: string } | null>(null);

  const initialDevice = initial.tvMac ? deviceByMac(initial.tvMac) : undefined;
  let currentTv = $state<FoundTv | null>(
    initialDevice
      ? { ip: initialDevice.ip ?? '', name: initialDevice.name, model: initialDevice.model, mac: initialDevice.mac }
      : null,
  );
  let finding = $state(false);
  let found = $state<FoundTv[]>([]);
  let selectedIp = $state<string | null>(null);
  let tvNote = $state<string | null>(null);
  let manualIp = $state('');
  let manualBusy = $state(false);

  function pick(f: FoundTv) {
    tv.choose(f);
    currentTv = f;
    found = [];
    selectedIp = null;
    tvNote = `TV set to ${f.name} (${f.ip}).`;
    onSaved();
  }

  async function findTv() {
    if (finding) return;
    finding = true;
    tvNote = null;
    found = [];
    selectedIp = null;
    try {
      const results = await tv.find();
      if (results.length === 0) {
        tvNote = 'No TV found. Check that the TV is on and on the same Wi-Fi.';
      } else if (results.length === 1) {
        pick(results[0]);
      } else {
        found = results;
        selectedIp = results[0].ip;
      }
    } catch (e) {
      tvNote = describe(e);
    } finally {
      finding = false;
    }
  }

  function chooseSelected() {
    const f = found.find((t) => t.ip === selectedIp);
    if (f) pick(f);
  }

  async function saveManual(event: SubmitEvent) {
    event.preventDefault();
    const ip = manualIp.trim();
    if (!ip) return;
    manualBusy = true;
    tvNote = null;
    try {
      const f = await confirm(ip, nativeHttp);
      if (!f) {
        tvNote = `No TV answered at ${ip}.`;
        return;
      }
      pick(f);
      manualIp = '';
    } finally {
      manualBusy = false;
    }
  }

  onMount(() => {
    if (native && loadSettings().baseUrl && !loadSettings().tvMac) void findTv();
  });

  async function save(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    status = null;
    const saved = saveSettings({ baseUrl, token: resolveToken(tokenInput, loadSettings().token) });
    tokenInput = '';
    hasToken = Boolean(saved.token);
    try {
      await api.health();
      status = { ok: true, text: 'Connected' };
      if (native && !loadSettings().tvMac) await findTv();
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
    {#if hasToken}
      <span class="muted">Token saved. Leave blank to keep it, or enter a new one to replace it.</span>
    {/if}
    <input
      type="password"
      autocomplete="off"
      placeholder={hasToken ? 'Enter a new token to replace the saved one' : 'Enter app token'}
      bind:value={tokenInput}
    />
  </label>
  <button class="primary" type="submit" disabled={busy}>Save</button>
  {#if status}
    <p class={status.ok ? 'muted' : 'error'}>{status.text}</p>
  {/if}
</form>

{#if native}
  <div class="card tv">
    <span class="muted">TV</span>
    {#if currentTv}
      <p class="current">
        <strong>{currentTv.name}</strong>
        <span class="muted">{currentTv.ip}</span>
      </p>
    {:else}
      <p class="muted">No TV selected yet.</p>
    {/if}

    <div class="row">
      <button type="button" class="primary" onclick={findTv} disabled={finding}>
        {finding ? 'Searching…' : 'Find TV'}
      </button>
      {#if finding}<span class="spinner" aria-label="Searching for TVs"></span>{/if}
    </div>

    {#if found.length > 1}
      <div role="radiogroup" aria-label="Found TVs">
        {#each found as t (t.ip)}
          <label class="choice">
            <input type="radio" name="tv" value={t.ip} bind:group={selectedIp} />
            <span>{t.name}</span>
            <span class="muted">{t.ip}</span>
          </label>
        {/each}
      </div>
      <button type="button" onclick={chooseSelected} disabled={!selectedIp}>Use this TV</button>
    {/if}

    <form class="manual" onsubmit={saveManual}>
      <label>
        <span class="muted">Manual IP</span>
        <input placeholder="192.168.1.66" inputmode="decimal" bind:value={manualIp} disabled={manualBusy} />
      </label>
      <button type="submit" disabled={manualBusy || !manualIp.trim()}>Save IP</button>
    </form>

    {#if tvNote}<p class="muted">{tvNote}</p>{/if}
  </div>
{/if}

<style>
  label { display: grid; gap: 0.35rem; }
  p { margin: 0; }
  .tv { gap: 0.5rem; }
  .current { display: grid; gap: 0.15rem; }
  .choice { display: flex; align-items: center; gap: 0.5rem; }
  .choice input { width: auto; }
  .manual { display: flex; align-items: end; gap: 0.5rem; }
  .manual label { flex: 1; min-width: 0; }
  input:not([type='radio']) { width: 100%; }
  .spinner {
    width: 1.1rem;
    height: 1.1rem;
    border: 2px solid var(--muted, #888);
    border-top-color: transparent;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
