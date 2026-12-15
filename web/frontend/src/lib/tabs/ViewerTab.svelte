<script>
  import { onMount } from 'svelte';
  import { api } from '../api.js';

  const races = Array.from({ length: 11 }, (_, index) => index + 1);
  const kindLabels = {
    turn: 'сводка хода',
    bot: 'анализ бота',
    jsonl: 'decision-лог',
    research: 'исследование',
    orchestrator: 'оркестратор',
    rules: 'правила',
  };

  let rootPath = '';
  let rootInfo = null;
  let dirs = [];
  let dbs = [];
  let currentDir = null;
  let selectedDb = null;
  let report = null;
  let race = 1;
  let logs = null;
  let verdict = null;
  let logContent = null;
  let launchText = '';
  let dryRun = false;
  let loading = false;
  let busy = false;
  let message = '';
  let messageKind = 'info';
  const dirCache = new Map();

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 7000);
    }
  }

  function resetSelection() {
    selectedDb = null;
    report = null;
    logs = null;
    verdict = null;
    logContent = null;
    launchText = '';
  }

  async function loadRoot(path) {
    loading = true;
    try {
      const result = await api.viewerDirs(path && path.trim() ? path.trim() : null);
      rootPath = result.path;
      rootInfo = result;
      dirs = result.dirs || [];
      dbs = result.dbs || [];
      currentDir = null;
      resetSelection();
      dirCache.clear();
      if (!result.exists) {
        notify(`Каталог не найден: ${result.path}`, 'info');
      }
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      loading = false;
    }
  }

  async function openDir(dir) {
    if (!dir || currentDir === dir.path) return;
    currentDir = dir.path;
    resetSelection();
    const cached = dirCache.get(dir.path);
    if (cached) {
      dbs = cached.dbs || [];
      return;
    }
    try {
      const result = await api.viewerDirs(dir.path);
      dirCache.set(dir.path, result);
      if (currentDir === dir.path) dbs = result.dbs || [];
    } catch (error) {
      if (currentDir === dir.path) dbs = [];
      notify(error.message, 'error');
    }
  }

  async function openDb(db) {
    selectedDb = db;
    report = null;
    logs = null;
    verdict = null;
    logContent = null;
    launchText = '';
    try {
      report = await api.viewerReport(db.path, rootInfo ? rootInfo.path : null);
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function openLogs() {
    if (!selectedDb) return;
    busy = true;
    try {
      const [candidateList, judgement] = await Promise.all([
        api.viewerLogs(selectedDb.path, Number(race)),
        api.viewerOrchestrator(selectedDb.path, Number(race)),
      ]);
      logs = candidateList;
      verdict = judgement;
      logContent = null;
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  async function openLog(candidate) {
    busy = true;
    try {
      logContent = await api.viewerLog(candidate.path);
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  async function launch() {
    if (!selectedDb) return;
    busy = true;
    try {
      const result = await api.viewerLaunch(
        selectedDb.directory || rootPath,
        Number(race),
        dryRun
      );
      const command = (result.launch.command || []).join(' ');
      const lines = [`$ ${command}`];
      if (result.launch.dry_run) {
        lines.push('(dry-run: VPA не запускался)');
      } else if (result.launch.message) {
        lines.push(result.launch.message);
      } else {
        const prep = result.launch.prep || {};
        lines.push(`VPA /B exit: ${prep.exit_code ?? '?'}`);
        if (prep.log_tail) lines.push(prep.log_tail);
      }
      launchText = lines.join('\n');
      notify(`vpa ${result.race} ${result.path}`, 'success');
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  onMount(() => loadRoot(''));
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<header class="page-header">
  <div>
    <h1>Viewer</h1>
    <p class="muted small">
      Архив VPA-баз, метрики раунда из REPORT.md и логи оркестратора.
    </p>
  </div>
</header>

<section class="panel viewer-path">
  <label>
    <span>Путь до тестовых баз</span>
    <div class="path-row">
      <input
        bind:value={rootPath}
        placeholder="/home/user/clients"
        disabled={loading}
        on:keydown={(event) => {
          if (event.key === 'Enter') loadRoot(rootPath);
        }}
      />
      <button class="primary" on:click={() => loadRoot(rootPath)} disabled={loading}>
        Открыть
      </button>
    </div>
  </label>
  {#if rootInfo}
    <p class="muted small">
      {rootInfo.path} · каталогов {dirs.length} · баз в корне {dbs.length}
    </p>
  {/if}
</section>

<div class="viewer-layout">
  <aside class="panel viewer-column">
    <div class="panel-head">
      <h2>Каталоги</h2>
      <span class="muted small">{dirs.length}</span>
    </div>
    <div class="viewer-list">
      {#each dirs as dir (dir.path)}
        <button
          class="game-item"
          class:active={currentDir === dir.path}
          on:mouseenter={() => openDir(dir)}
          on:focus={() => openDir(dir)}
          on:click={() => openDir(dir)}
        >
          <span class="game-name">{dir.name}</span>
          <span class="game-meta">
            {dir.db_count} db{dir.has_report ? ' · REPORT.md' : ''}
          </span>
        </button>
      {:else}
        <p class="muted small">Каталогов нет.</p>
      {/each}
    </div>
  </aside>

  <section class="panel viewer-column">
    <div class="panel-head">
      <h2>Базы</h2>
      <span class="muted small">{dbs.length}</span>
    </div>
    <div class="viewer-list">
      {#each dbs as db (db.path)}
        <button
          class="game-item"
          class:active={selectedDb && selectedDb.path === db.path}
          on:click={() => openDb(db)}
        >
          <span class="game-name">{db.name}</span>
          <span class="game-meta">{(db.size / 1024).toFixed(1)} KiB</span>
        </button>
      {:else}
        <p class="muted small">
          {currentDir ? 'В каталоге нет *.db.' : 'Наведите на каталог слева.'}
        </p>
      {/each}
    </div>
  </section>

  <section class="panel viewer-detail">
    {#if !selectedDb}
      <h2>Метрики раунда</h2>
      <p class="muted">
        Выберите файл данных (например, VPA1.DB), чтобы увидеть таблицу
        «Scores by race» из REPORT.md.
      </p>
    {:else}
      <div class="panel-head">
        <h2>{selectedDb.name}</h2>
        <span class="muted small detail-path">{selectedDb.path}</span>
      </div>

      <div class="viewer-actions">
        <label class="race-pick">
          <span>Раса</span>
          <select bind:value={race} disabled={busy}>
            {#each races as item (item)}
              <option value={item}>{item}</option>
            {/each}
          </select>
        </label>
        <button class="secondary" on:click={openLogs} disabled={busy}>
          Вердикт оркестратора
        </button>
        <label
          class="inline-check"
          title="Только показать команду запуска, ничего не запускать"
        >
          <input type="checkbox" bind:checked={dryRun} disabled={busy} />
          <span>dry-run</span>
        </label>
        <button class="primary" on:click={launch} disabled={busy}>
          Запустить vpa {race} …
        </button>
      </div>

      {#if launchText}
        <pre class="log-content">{launchText}</pre>
      {/if}

      {#if report}
        {#if report.table}
          <pre class="report-table">{report.table}</pre>
        {:else}
          <p class="muted">{report.message || 'Таблица не найдена.'}</p>
        {/if}
        {#if report.report}
          <p class="muted small">REPORT.md: {report.report}</p>
        {/if}
      {:else}
        <p class="muted small">Загрузка отчёта…</p>
      {/if}
    {/if}
  </section>
</div>

{#if verdict}
  <section class="panel">
    <div class="panel-head">
      <h2>Заключение оркестратора</h2>
      <button class="ghost small-button" on:click={() => (verdict = null)}>
        Закрыть
      </button>
    </div>
    {#if verdict.found}
      <pre class="log-content">{verdict.text}</pre>
    {:else}
      <p class="muted">{verdict.message || 'Записей нет.'}</p>
    {/if}
    {#if verdict.source}
      <p class="muted small">Журнал: {verdict.source}</p>
    {/if}
  </section>
{/if}

{#if logs}
  <section class="panel">
    <div class="panel-head">
      <h2>Лог оркестратора</h2>
      <button
        class="ghost small-button"
        on:click={() => {
          logs = null;
          logContent = null;
        }}
      >
        Закрыть
      </button>
    </div>
    {#if logs.message}
      <p class="alert info">{logs.message}</p>
    {/if}
    <div class="log-grid">
      <div class="viewer-list log-list">
        {#each logs.candidates as candidate (candidate.path)}
          <button
            class="game-item"
            class:active={logContent && logContent.path === candidate.path}
            on:click={() => openLog(candidate)}
            disabled={busy}
          >
            <span class="game-name">{candidate.label}</span>
            <span class="game-meta">
              {kindLabels[candidate.kind] || candidate.kind}
              {#if candidate.turn != null}· ход {candidate.turn}{/if}
              {#if candidate.race != null}· раса {candidate.race}{/if}
            </span>
          </button>
        {:else}
          <p class="muted small">Кандидатов нет.</p>
        {/each}
      </div>
      <div class="log-view">
        {#if logContent}
          <div class="panel-head">
            <h2>{logContent.path.split('/').pop()}</h2>
            {#if logContent.truncated}
              <span class="muted small">показано начало файла</span>
            {/if}
          </div>
          <pre class="log-content">{logContent.content}</pre>
        {:else}
          <p class="muted">Выберите лог слева.</p>
        {/if}
      </div>
    </div>
  </section>
{/if}

<style>
  .viewer-path {
    display: grid;
    gap: 8px;
  }

  .path-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px;
  }

  .viewer-layout {
    display: grid;
    grid-template-columns: 260px 220px minmax(0, 1fr);
    gap: 18px;
    align-items: start;
  }

  .viewer-column {
    display: grid;
    gap: 10px;
    min-width: 0;
  }

  .viewer-list {
    display: grid;
    gap: 6px;
    overflow-y: auto;
    max-height: 380px;
  }

  .viewer-detail {
    display: grid;
    gap: 12px;
    min-width: 0;
  }

  .detail-path {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 50%;
  }

  .viewer-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: end;
  }

  .race-pick {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .race-pick select {
    width: 74px;
  }

  .inline-check {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 0.85rem;
    color: var(--muted);
  }

  .inline-check input {
    width: auto;
    margin: 0;
  }

  .report-table,
  .log-content {
    margin: 0;
    padding: 14px;
    border-radius: 12px;
    background: #070b16;
    border: 1px solid var(--border);
    overflow: auto;
    font-family: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 0.82rem;
    line-height: 1.45;
    white-space: pre;
  }

  .log-grid {
    display: grid;
    grid-template-columns: 300px minmax(0, 1fr);
    gap: 14px;
  }

  .log-list {
    max-height: 420px;
  }

  .log-content {
    max-height: 520px;
  }

  @media (max-width: 1100px) {
    .viewer-layout,
    .log-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
