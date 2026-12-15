<script>
  import { onMount } from 'svelte';
  import { api } from './lib/api.js';
  import HostTab from './lib/tabs/HostTab.svelte';
  import ClientTab from './lib/tabs/ClientTab.svelte';
  import ViewerTab from './lib/tabs/ViewerTab.svelte';
  import TestsTab from './lib/tabs/TestsTab.svelte';
  import MasterTab from './lib/tabs/MasterTab.svelte';
  import MapTab from './lib/tabs/MapTab.svelte';
  import SettingsTab from './lib/tabs/SettingsTab.svelte';

  const tabs = [
    { id: 'host', label: 'Host', component: HostTab },
    { id: 'client', label: 'Client', component: ClientTab },
    { id: 'viewer', label: 'Viewer', component: ViewerTab },
    { id: 'tests', label: 'Тесты', component: TestsTab },
    { id: 'master', label: 'New Universe Master', component: MasterTab },
    { id: 'map', label: 'Map Generator', component: MapTab },
    { id: 'settings', label: 'Settings', component: SettingsTab },
  ];

  const stored = typeof localStorage !== 'undefined' ? localStorage.getItem('vgap-tab') : null;
  let active = tabs.some((tab) => tab.id === stored) ? stored : 'host';

  // Версия приложения: fallback до ответа /api/health (или при ошибке).
  let appVersion = '0.1';

  onMount(async () => {
    try {
      const health = await api.health();
      if (health && health.version) appVersion = String(health.version);
    } catch {
      /* версия необязательна: остаёмся на fallback */
    }
  });

  function select(id) {
    active = id;
    try {
      localStorage.setItem('vgap-tab', id);
    } catch {
      /* storage may be unavailable */
    }
  }
</script>

<div class="shell">
  <header class="topbar">
    <div class="brand">
      <span class="logo">✦</span>
      <div>
        <strong>VGA Planets</strong>
        <span class="muted">Host control</span>
        <span class="muted">ver.{appVersion}</span>
      </div>
    </div>

    <nav class="tabs" aria-label="Разделы">
      {#each tabs as tab (tab.id)}
        <button
          class="tab"
          class:active={active === tab.id}
          on:click={() => select(tab.id)}
        >
          {tab.label}
        </button>
      {/each}
    </nav>
  </header>

  <main class="main wide">
    {#if active === 'host'}
      <HostTab />
    {:else if active === 'client'}
      <ClientTab />
    {:else if active === 'viewer'}
      <ViewerTab />
    {:else if active === 'tests'}
      <TestsTab />
    {:else if active === 'master'}
      <MasterTab />
    {:else if active === 'map'}
      <MapTab />
    {:else}
      <SettingsTab />
    {/if}
  </main>
</div>
