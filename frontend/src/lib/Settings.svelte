<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type ServiceInfo } from './api';
  import { confirm, type FoundTv } from './discovery';
  import { deviceByMac, groupByLocation, loadDevices, updateDevice, upsertDevice, type Device } from './devices';
  import { pushDevice, pushForget, syncDevices } from './devices-sync';
  import { nativeHttp } from './nativeHttp';
  import { isNative } from './platform';
  import { loadSettings, resolveToken, saveSettings } from './settings';
  import { tv } from './tv';
  import { ruleForApp, servicesSaveBody, type InstalledApp } from './services';

  let { onSaved }: { onSaved: () => void } = $props();

  const native = isNative();
  const initial = loadSettings();
  let baseUrl = $state(initial.baseUrl);
  let tokenInput = $state('');
  let hasToken = $state(Boolean(initial.token));
  let busy = $state(false);
  let status = $state<{ ok: boolean; text: string } | null>(null);

  let currentTv = $state<Device | null>(null);
  let known = $state<Device[]>([]);
  let statuses = $state<Record<string, 'online' | 'standby' | 'unreachable'>>({});
  let finding = $state(false);
  let found = $state<FoundTv[]>([]);
  let selectedIp = $state<string | null>(null);
  let newMacs = $state<Set<string>>(new Set());
  let tvNote = $state<string | null>(null);
  let manualIp = $state('');
  let manualBusy = $state(false);
  let prompting = $state<FoundTv | null>(null);
  let locationInput = $state('');
  let editing = $state<Device | null>(null);
  let editName = $state('');
  let editLocation = $state('');

  let services = $state<ServiceInfo[]>([]);
  let installedApps = $state<InstalledApp[]>([]);
  let serviceOrder = $state<string[]>([]);
  let servicesNote = $state<string | null>(null);
  let servicesBusy = $state(false);

  async function loadServices() {
    servicesNote = null;
    try {
      services = await api.services();
      serviceOrder = services
        .filter((s) => s.subscribed)
        .sort((a, b) => a.priority - b.priority)
        .map((s) => s.id);
    } catch (e) {
      servicesNote = describe(e);
    }
    if (currentTv?.ip) {
      try {
        installedApps = await tv.installedApps();
      } catch {
        installedApps = [];
        servicesNote = 'TV unreachable; showing saved services.';
      }
    } else {
      installedApps = [];
    }
  }

  async function saveServices() {
    if (servicesBusy) return;
    servicesBusy = true;
    servicesNote = null;
    try {
      services = await api.setServices(servicesSaveBody(serviceOrder, services, installedApps).services);
      servicesNote = 'Saved.';
    } catch (e) {
      servicesNote = describe(e);
    } finally {
      servicesBusy = false;
    }
  }

  function toggleService(id: string) {
    serviceOrder = serviceOrder.includes(id) ? serviceOrder.filter((s) => s !== id) : [...serviceOrder, id];
  }

  function moveService(id: string, dir: -1 | 1) {
    const i = serviceOrder.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= serviceOrder.length) return;
    const next = [...serviceOrder];
    [next[i], next[j]] = [next[j], next[i]];
    serviceOrder = next;
  }

  function refresh() {
    known = loadDevices();
    const mac = loadSettings().tvMac;
    currentTv = mac ? deviceByMac(mac) ?? null : null;
    void probeStatuses();
  }

  function pick(f: FoundTv) {
    if (!f.mac) {
      tvNote = 'TV did not report a MAC; cannot remember this device.';
      found = [];
      selectedIp = null;
      return;
    }
    const isNew = newMacs.has(f.mac) || !deviceByMac(f.mac);
    tv.choose(f);
    pushDevice(f.mac);
    found = [];
    selectedIp = null;
    refresh();
    void loadServices();
    if (isNew) {
      prompting = f;
      locationInput = '';
    } else {
      tvNote = `TV set to ${f.name} (${f.ip}).`;
      onSaved();
    }
  }

  async function findTv() {
    if (finding) return;
    finding = true;
    tvNote = null;
    found = [];
    selectedIp = null;
    newMacs = new Set();
    try {
      const results = await tv.find();
      if (results.length === 0) {
        tvNote = 'No TV found. Check that the TV is on and on the same Wi-Fi.';
      } else {
        for (const t of results) {
          if (t.mac) {
            if (!deviceByMac(t.mac)) newMacs.add(t.mac);
            upsertDevice({ mac: t.mac, ip: t.ip, name: t.name, model: t.model });
            pushDevice(t.mac);
          }
        }
        refresh();
        if (results.length === 1) {
          pick(results[0]);
        } else {
          found = results;
          selectedIp = results[0].ip;
        }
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

  function saveLocation(event: SubmitEvent) {
    event.preventDefault();
    if (prompting?.mac) {
      updateDevice(prompting.mac, { location: locationInput.trim() });
      pushDevice(prompting.mac);
    }
    prompting = null;
    locationInput = '';
    refresh();
    tvNote = 'TV set.';
    onSaved();
  }

  function use(d: Device) {
    tv.select(d.mac);
    refresh();
    void loadServices();
    tvNote = `TV set to ${d.name}.`;
    onSaved();
  }

  function startEdit(d: Device) {
    editing = d;
    editName = d.name;
    editLocation = d.location;
  }

  function saveEdit(event: SubmitEvent) {
    event.preventDefault();
    if (editing) {
      updateDevice(editing.mac, { name: editName.trim(), location: editLocation.trim() });
      pushDevice(editing.mac);
    }
    editing = null;
    refresh();
  }

  function forget(d: Device) {
    tv.forget(d.mac);
    pushForget(d.mac);
    refresh();
  }

  async function probeStatuses() {
    const results = await Promise.all(known.map(async (d) => [d.mac, await tv.statusOf(d)] as const));
    statuses = Object.fromEntries(results);
  }

  onMount(() => {
    refresh();
    void syncDevices();
    void loadServices();
    if (native && loadSettings().baseUrl) {
      if (!loadSettings().tvMac) void findTv();
    }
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
        {#if currentTv.location}
          <span class="muted">{currentTv.location}</span>
        {/if}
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

    {#if prompting}
      <form class="locate" onsubmit={saveLocation}>
        <span class="muted">Which network is this?</span>
        <input bind:value={locationInput} placeholder="e.g. Home, Mom's Home" />
        <div class="chips">
          {#each [...new Set(known.map((d) => d.location).filter(Boolean))] as loc (loc)}
            <button type="button" class="chip" onclick={() => (locationInput = loc)}>{loc}</button>
          {/each}
        </div>
        <div class="row">
          <button type="submit">Save</button>
          <button type="button" onclick={() => (prompting = null)}>Skip</button>
        </div>
      </form>
    {/if}

    {#if editing}
      <form class="locate" onsubmit={saveEdit}>
        <span class="muted">Edit device</span>
        <label>
          <span class="muted">Name</span>
          <input bind:value={editName} />
        </label>
        <label>
          <span class="muted">Location</span>
          <input bind:value={editLocation} />
        </label>
        <div class="row">
          <button type="submit">Save</button>
          <button type="button" onclick={() => (editing = null)}>Cancel</button>
        </div>
      </form>
    {/if}

    {#if known.length > 0}
      {#each groupByLocation(known) as group (group.location)}
        <p class="group">{group.location}</p>
        {#each group.devices as d (d.mac)}
          <div class="device">
            <div class="device-head">
              <span class="dot {statuses[d.mac] ?? ''}"></span>
              <span class="name">{d.name}</span>
              <span class="ip muted">{d.ip ?? 'no IP'}</span>
            </div>
            <div class="device-actions">
              <button type="button" onclick={() => use(d)}>Use</button>
              <button type="button" onclick={() => startEdit(d)}>Edit</button>
              <button type="button" onclick={() => forget(d)}>Forget</button>
            </div>
          </div>
        {/each}
      {/each}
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

  <div class="card services">
    <span class="muted">Streaming services</span>
    <p class="muted">Apps on this TV, refreshed on every connection. Pick and order what tvhub uses.</p>
    <button type="button" onclick={() => void loadServices()} disabled={servicesBusy}>Refresh apps</button>
    {#if installedApps.length > 0}
      <ul class="apps">
        {#each installedApps as app (app.id)}
          {@const rule = ruleForApp(app.name, services)}
          <li>
            <span>{app.name}</span>
            <span class="muted">{rule ? (rule.deep_linkable ? 'plays directly' : 'opens the app') : "tvhub can't launch films here"}</span>
            {#if rule}
              <label><input type="checkbox" checked={serviceOrder.includes(rule.id)} onchange={() => toggleService(rule.id)}> use</label>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="muted">No apps read yet. Connect to the TV and refresh.</p>
    {/if}
    {#if serviceOrder.length > 0}
      <ol class="order">
        {#each serviceOrder as id (id)}
          <li>
            <span>{services.find((s) => s.id === id)?.name ?? id}</span>
            <button type="button" onclick={() => moveService(id, -1)}>↑</button>
            <button type="button" onclick={() => moveService(id, 1)}>↓</button>
            <button type="button" onclick={() => toggleService(id)}>×</button>
          </li>
        {/each}
      </ol>
    {/if}
    <button class="primary" type="button" onclick={() => void saveServices()} disabled={servicesBusy}>Save services</button>
    {#if servicesNote}<p class="muted">{servicesNote}</p>{/if}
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
  .group { margin: 0.5rem 0 0; font-weight: 600; }
  .device { display: grid; gap: 0.5rem; padding: 0.6rem 0; border-top: 1px solid var(--border); }
  .device-head { display: flex; align-items: center; gap: 0.5rem; min-width: 0; }
  .device-head .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
  .device-head .ip { flex-shrink: 0; font-size: 0.85rem; }
  .device-actions { display: flex; gap: 0.5rem; }
  .device-actions button { flex: 1; min-height: 36px; padding: 0.4rem 0.5rem; font-size: 0.9rem; }
  .dot.online { background: var(--ok); }
  .dot.standby { background: var(--accent); }
  .dot.unreachable { background: var(--bad); }
  .chips { display: flex; flex-wrap: wrap; gap: 0.35rem; }
  .chip { padding: 0.2rem 0.55rem; }
  .locate { display: grid; gap: 0.5rem; }
  .locate .row { justify-content: flex-start; }
  .services { gap: 0.5rem; }
  .apps, .order { display: grid; gap: 0.35rem; margin: 0; padding: 0; list-style: none; }
  .apps li, .order li { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .apps li > span:first-child, .order li > span:first-child { flex: 1; min-width: 0; }
  .apps label { display: flex; align-items: center; gap: 0.35rem; }
  .apps input[type='checkbox'] { width: auto; }
  .order button { min-height: 32px; padding: 0.25rem 0.55rem; }
</style>
