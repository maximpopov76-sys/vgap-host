<script>
  import { onMount } from 'svelte';
  import { api } from '../api.js';

  let busy = false;
  let message = '';
  let messageKind = 'info';
  let counts = null;
  let wsForm = {
    games_root: '',
    clients_root: '',
    maps_root: '',
    vpa_bin: '',
    vpa_dir: '',
    shiplists_root: '',
  };

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 7000);
    }
  }

  function applyWorkspace(workspace) {
    wsForm = {
      games_root: workspace.games_root || '',
      clients_root: workspace.clients_root || '',
      // maps_root может быть null: показываем действующий путь карт (games_root).
      maps_root: workspace.maps_root || workspace.games_root || '',
      vpa_bin: workspace.vpa_bin || '',
      vpa_dir: workspace.vpa_dir || '',
      shiplists_root: workspace.shiplists_root || '',
    };
  }

  async function loadWorkspace() {
    try {
      applyWorkspace(await api.getWorkspace());
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function refreshList() {
    busy = true;
    try {
      const [games, clients] = await Promise.all([api.listGames(), api.listClients()]);
      counts = { games: games.length, clients: clients.length };
      notify(`Игр: ${games.length} · Клиентов: ${clients.length}`, 'success');
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  async function saveWorkspace() {
    busy = true;
    try {
      const workspace = await api.updateWorkspace({
        games_root: wsForm.games_root.trim() || null,
        clients_root: wsForm.clients_root.trim() || null,
        maps_root: wsForm.maps_root.trim() || null,
        vpa_bin: wsForm.vpa_bin.trim() || null,
        vpa_dir: wsForm.vpa_dir.trim() || null,
        shiplists_root: wsForm.shiplists_root.trim() || null,
      });
      applyWorkspace(workspace);
      notify('Настройки рабочего места сохранены.', 'success');
      await refreshList();
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  onMount(loadWorkspace);
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<header class="page-header">
  <div>
    <h1>Настройки</h1>
    <p class="muted small">
      Корни каталогов и путь к VPA применяются без перезапуска сервера.
    </p>
  </div>
</header>

<section class="panel workspace-panel">
  <div class="panel-head">
    <h2>Рабочее место</h2>
    <span class="muted small">Каталоги можно изменить без перезапуска</span>
  </div>
  <div class="grid-2">
    <label>
      <span>Корень игр/хостов (Server data)</span>
      <input bind:value={wsForm.games_root} placeholder="/home/user/games" disabled={busy} />
    </label>
    <label>
      <span>Корень игр (Client data)</span>
      <input bind:value={wsForm.clients_root} placeholder="/home/user/clients" disabled={busy} />
    </label>
    <label>
      <span>Родительский каталог для карт</span>
      <input bind:value={wsForm.maps_root} placeholder={wsForm.games_root} disabled={busy} />
    </label>
    <label>
      <span>Каталог ship-list'ов (ShipLists DIR)</span>
      <input
        bind:value={wsForm.shiplists_root}
        placeholder="/home/user/shiplists"
        disabled={busy}
      />
    </label>
    <label>
      <span>VPA (исполняемый файл)</span>
      <input bind:value={wsForm.vpa_bin} placeholder="/opt/vpa/VPA" disabled={busy} />
    </label>
    <label>
      <span>Каталог VPA</span>
      <input bind:value={wsForm.vpa_dir} placeholder="/opt/vpa" disabled={busy} />
    </label>
  </div>
  <div class="row">
    <button class="secondary" on:click={saveWorkspace} disabled={busy}>Сохранить настройки</button>
    <button class="ghost" on:click={refreshList} disabled={busy}>Обновить список</button>
    {#if counts}
      <span class="muted small">Игр: {counts.games} · Клиентов: {counts.clients}</span>
    {/if}
  </div>
</section>
