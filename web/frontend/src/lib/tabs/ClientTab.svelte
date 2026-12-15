<script>
  import { onMount } from 'svelte';
  import { api } from '../api.js';

  let workspace = null;
  let clients = [];
  let selected = null;
  let detail = null;
  let loading = false;
  let busy = false;
  let message = '';
  let messageKind = 'info';
  let deleteTarget = null;

  // VPA launch env variables: only enabled controls are sent.
  // Restore the last values applied from the Host tab so a page reload does
  // not silently fall back to defaults.
  function loadSavedEnv() {
    try {
      return JSON.parse(localStorage.getItem('vgap-launch-env') || '{}');
    } catch {
      return {};
    }
  }
  const savedEnv = loadSavedEnv();
  const savedScale = String(savedEnv.VPA_SCALE ?? '').trim();
  let vpaScaleEnabled = savedScale === '' || /^\d+$/.test(savedScale);
  let vpaScale = /^\d+$/.test(savedScale) ? Number(savedScale) : 2;
  let vpaGraphBackendEnabled = Boolean(savedEnv.VPA_GRAPH_BACKEND);
  let vpaGraphBackend = savedEnv.VPA_GRAPH_BACKEND || 'auto';
  let vpaGraphDebug = Boolean(savedEnv.VPA_GRAPH_DEBUG);
  let vpaGraphPluginDirEnabled = Boolean(savedEnv.VPA_GRAPH_PLUGIN_DIR);
  let vpaGraphPluginDir = savedEnv.VPA_GRAPH_PLUGIN_DIR || '';
  let vpaGraphDumpEnabled = Boolean(savedEnv.VPA_GRAPH_DUMP);
  let vpaGraphDump = savedEnv.VPA_GRAPH_DUMP || '';

  function launchOptions() {
    const env = {};
    const scale = String(vpaScale ?? '').trim();
    if (vpaScaleEnabled && scale !== '') env.VPA_SCALE = scale;
    if (vpaGraphBackendEnabled && vpaGraphBackend && vpaGraphBackend !== 'auto') {
      env.VPA_GRAPH_BACKEND = vpaGraphBackend;
    }
    if (vpaGraphDebug) env.VPA_GRAPH_DEBUG = '1';
    const pluginDir = vpaGraphPluginDir.trim();
    if (vpaGraphPluginDirEnabled && pluginDir) {
      env.VPA_GRAPH_PLUGIN_DIR = pluginDir;
    }
    const dump = vpaGraphDump.trim();
    if (vpaGraphDumpEnabled && dump) env.VPA_GRAPH_DUMP = dump;
    return { env };
  }

  function persistLaunchEnv() {
    try {
      localStorage.setItem('vgap-launch-env', JSON.stringify(launchOptions().env));
    } catch {}
  }

  // Re-run whenever any launch env control changes (the arguments only
  // exist so Svelte registers them as reactive dependencies).
  $: persistLaunchEnv(
    vpaScaleEnabled,
    vpaScale,
    vpaGraphBackendEnabled,
    vpaGraphBackend,
    vpaGraphDebug,
    vpaGraphPluginDirEnabled,
    vpaGraphPluginDir,
    vpaGraphDumpEnabled,
    vpaGraphDump
  );

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 7000);
    }
  }

  async function loadAll() {
    try {
      workspace = await api.getWorkspace();
      clients = await api.listClients();
      if (selected && !clients.some((client) => client.path === selected)) {
        selected = null;
        detail = null;
      }
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function openClient(path) {
    selected = path;
    detail = null;
    loading = true;
    try {
      detail = await api.clientDetail(path);
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      loading = false;
    }
  }

  function readyClass(client) {
    if (client.has_trn) return 'ok';
    if (client.new_turn) return 'wait';
    return 'plain';
  }

  function askDelete(client) {
    deleteTarget = client;
  }

  function cancelDelete() {
    deleteTarget = null;
  }

  async function confirmDelete() {
    const client = deleteTarget;
    if (!client) return;
    try {
      await api.deleteClient(client.path);
      if (selected === client.path) {
        selected = null;
        detail = null;
      }
      deleteTarget = null;
      await loadAll();
      notify(`Каталог «${client.name}» удалён.`, 'success');
    } catch (error) {
      notify(error.message, 'error');
      deleteTarget = null;
    }
  }

  onMount(loadAll);
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<header class="page-header">
  <div>
    <h1>Клиенты</h1>
    <p class="muted small">
      {workspace ? workspace.clients_root : 'Корень клиентов не задан'} · найдено {clients.length}
    </p>
  </div>
  <div class="header-actions">
    <button class="ghost" on:click={loadAll} disabled={busy}>Обновить</button>
  </div>
</header>

<div class="host-layout">
  <aside class="host-games panel">
    <div class="panel-head">
      <h2>Каталоги</h2>
    </div>
    <div class="game-list">
      {#each clients as client (client.path)}
        <div class="client-row">
          <button
            class="game-item"
            class:active={selected === client.path}
            on:click={() => openClient(client.path)}
            disabled={busy}
          >
            <span class="game-name">{client.name}</span>
            <span class="game-meta">
              раса {client.race ?? '?'} · ход {client.host_turn ?? '—'} ·
              <span class="meta-ready {readyClass(client)}">{client.ready ? 'готов' : 'не проверен'}</span> ·
              <span class="meta-link {client.linked ? 'ok' : 'plain'}">{client.linked ? 'связан' : 'без связи'}</span>
              {#if client.has_trn}<span class="trn-badge">TRN</span>{/if}
            </span>
          </button>
          <button
            class="delete-client"
            title="Удалить каталог"
            aria-label="Удалить каталог"
            on:click|stopPropagation={() => askDelete(client)}
            disabled={busy}
          >
            ×
          </button>
        </div>
      {:else}
        <p class="muted small">
          Клиентских каталогов нет. Положите каталог с PLAYERx.RST в корень клиентов.
        </p>
      {/each}
    </div>
  </aside>

  <div class="host-detail">
    {#if !selected}
      <section class="panel">
        <h1>Клиент</h1>
        <p class="muted">
          Выберите клиентский каталог. Запуск клиента — на вкладке Host, по цветной
          кнопке расы. TRN и RST синхронизируются автоматически.
        </p>
      </section>
    {:else if loading || !detail}
      <section class="panel"><p class="muted">Загрузка…</p></section>
    {:else}
      <section class="panel">
        <div class="launch-env">
          <span class="launch-env-title">Переменные запуска VPA</span>
          <label class="env-item">
            <input type="checkbox" bind:checked={vpaScaleEnabled} disabled={busy} />
            <span>VPA_SCALE</span>
            <input
              class="env-number"
              type="number"
              min="1"
              bind:value={vpaScale}
              disabled={busy || !vpaScaleEnabled}
            />
          </label>
          <label class="env-item">
            <input type="checkbox" bind:checked={vpaGraphBackendEnabled} disabled={busy} />
            <span>VPA_GRAPH_BACKEND</span>
            <select bind:value={vpaGraphBackend} disabled={busy || !vpaGraphBackendEnabled}>
              <option value="auto">auto</option>
              <option value="x11">x11</option>
              <option value="wayland">wayland</option>
            </select>
          </label>
          <label class="env-item">
            <input type="checkbox" bind:checked={vpaGraphDebug} disabled={busy} />
            <span>VPA_GRAPH_DEBUG</span>
          </label>
          <label class="env-item">
            <input
              type="checkbox"
              bind:checked={vpaGraphPluginDirEnabled}
              disabled={busy}
            />
            <span>VPA_GRAPH_PLUGIN_DIR</span>
            <input
              type="text"
              bind:value={vpaGraphPluginDir}
              placeholder="/opt/vpa/plugins"
              disabled={busy || !vpaGraphPluginDirEnabled}
            />
          </label>
          <label class="env-item">
            <input
              type="checkbox"
              bind:checked={vpaGraphDumpEnabled}
              disabled={busy}
            />
            <span>VPA_GRAPH_DUMP</span>
            <input
              type="text"
              bind:value={vpaGraphDump}
              placeholder="dump/prefix"
              disabled={busy || !vpaGraphDumpEnabled}
            />
          </label>
        </div>
      </section>
    {/if}
  </div>
</div>

{#if deleteTarget}
  <div class="modal-backdrop">
    <div class="modal">
      <p>Удалить каталог "{deleteTarget.name}"?</p>
      <div class="modal-actions">
        <button class="primary" on:click={confirmDelete}>Да</button>
        <button class="ghost" on:click={cancelDelete}>Нет</button>
      </div>
    </div>
  </div>
{/if}

<style>
  .trn-badge {
    display: inline-block;
    margin-left: 6px;
    padding: 1px 6px;
    border-radius: 999px;
    border: 1px solid rgba(74, 222, 128, 0.5);
    background: rgba(74, 222, 128, 0.16);
    color: var(--success);
    font-size: 0.68rem;
    font-weight: 700;
    letter-spacing: 0.04em;
  }

  .client-row {
    display: flex;
    gap: 6px;
    align-items: stretch;
  }

  .client-row .game-item {
    flex: 1;
    min-width: 0;
  }

  .delete-client {
    flex: 0 0 auto;
    width: 34px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: rgba(18, 26, 48, 0.72);
    color: var(--muted);
    font-size: 1.1rem;
    line-height: 1;
    cursor: pointer;
  }

  .delete-client:hover {
    color: #f87171;
    border-color: rgba(248, 113, 113, 0.6);
  }

  .delete-client:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.55);
    display: grid;
    place-items: center;
    z-index: 50;
  }

  .modal {
    min-width: 280px;
    max-width: 420px;
    padding: 20px;
    border-radius: 16px;
    border: 1px solid var(--border);
    background: #121a30;
    box-shadow: 0 20px 60px rgba(0, 0, 0, 0.5);
  }

  .modal p {
    margin: 0 0 16px;
  }

  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
  }

  .meta-ready.ok,
  .meta-link.ok {
    color: var(--success);
  }
  .meta-ready.wait {
    color: #facc15;
  }
  .meta-ready.plain,
  .meta-link.plain {
    color: var(--text, #e5e7eb);
  }

  .launch-env {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
    padding: 0;
    border: 0;
    background: transparent;
  }
  .launch-env-title {
    font-size: 0.78rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 4px;
  }
  .env-item {
    display: flex;
    flex-direction: row;
    align-items: center;
    justify-content: flex-start;
    gap: 5px;
    width: 100%;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .env-item > span {
    flex: 0 0 auto;
    white-space: nowrap;
  }
  .env-item input[type='checkbox'] {
    width: auto;
    flex: 0 0 auto;
    margin: 0;
    padding: 0;
  }
  .env-item input[type='text'],
  .env-item select {
    width: auto;
    flex: 0 1 auto;
    min-width: 140px;
  }
  .env-item .env-number {
    width: 64px;
    flex: 0 0 auto;
  }
</style>
