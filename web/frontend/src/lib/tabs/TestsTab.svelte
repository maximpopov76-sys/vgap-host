<script>
  import { onMount } from 'svelte';
  import { api } from '../api.js';

  const races = Array.from({ length: 11 }, (_, index) => index + 1);

  let rootPath = '';
  let rootInfo = null;
  let databases = [];
  let filter = '';
  let selected = null;
  let race = 1;
  let report = null;
  let launchText = '';
  let sortKey = 'mtime';
  let sortDir = 'desc';
  let loading = false;
  let busy = false;
  let message = '';
  let messageKind = 'info';

  let miniStand = null;
  let miniStandError = '';
  let miniStandReport = '';
  let miniStandReportPath = '';
  let miniStandReportLoading = false;

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 7000);
    }
  }

  async function loadMiniStandReport(path) {
    if (!path) return;
    miniStandReportLoading = true;
    miniStandReportPath = path;
    try {
      const result = await api.viewerLog(path);
      miniStandReport = result.content || '';
    } catch (error) {
      miniStandReport = `Не удалось загрузить отчёт: ${error.message}`;
    } finally {
      miniStandReportLoading = false;
    }
  }

  async function scan(path) {
    loading = true;
    miniStandError = '';
    try {
      const target = path && path.trim() ? path.trim() : null;
      const [dbResult, standResult] = await Promise.allSettled([
        api.viewerDatabases(target),
        api.viewerMiniStand(target),
      ]);

      if (dbResult.status === 'fulfilled') {
        const result = dbResult.value;
        rootPath = result.path;
        rootInfo = result;
        databases = result.databases || [];
        selected = null;
        report = null;
        launchText = '';
        if (!result.exists) {
          notify(`Каталог не найден: ${result.path}`, 'info');
        }
      } else {
        notify(dbResult.reason?.message || String(dbResult.reason), 'error');
      }

      if (standResult.status === 'fulfilled') {
        miniStand = standResult.value;
        miniStandReport = '';
        miniStandReportPath = '';
        if (miniStand?.exists && miniStand.reports?.length) {
          const preferred =
            miniStand.reports.find((r) => r.name === 'runs/latest-ladder.md') ||
            miniStand.reports[0];
          await loadMiniStandReport(preferred.path);
        }
      } else {
        miniStand = null;
        miniStandReport = '';
        miniStandReportPath = '';
        miniStandError = standResult.reason?.message || String(standResult.reason);
      }
    } finally {
      loading = false;
    }
  }

  $: filtered = databases.filter((db) => {
    const query = filter.trim().toLowerCase();
    if (!query) return true;
    return (
      db.name.toLowerCase().includes(query) ||
      db.directory.toLowerCase().includes(query)
    );
  });

  $: visible = [...filtered].sort((a, b) => {
    const left = sortValue(a, sortKey);
    const right = sortValue(b, sortKey);
    let order =
      typeof left === 'string' ? left.localeCompare(right) : left - right;
    if (order === 0) order = a.path.localeCompare(b.path);
    return sortDir === 'asc' ? order : -order;
  });

  function sortValue(db, key) {
    if (key === 'name') return db.name.toLowerCase();
    if (key === 'mtime') return db.mtime || 0;
    if (key === 'turns') return db.metrics ? db.metrics.turns : -1;
    if (key === 'mp') return db.metrics ? db.metrics.mp : -1;
    return 0;
  }

  function toggleSort(key) {
    if (sortKey === key) {
      sortDir = sortDir === 'asc' ? 'desc' : 'asc';
    } else {
      sortKey = key;
      sortDir = key === 'mtime' ? 'desc' : 'asc';
    }
  }

  function sortArrow(key) {
    if (sortKey !== key) return '';
    return sortDir === 'asc' ? '▲' : '▼';
  }

  function formatMtime(value) {
    if (!value) return '—';
    const date = new Date(value * 1000);
    const pad = (number) => String(number).padStart(2, '0');
    return (
      `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
      ` ${pad(date.getHours())}:${pad(date.getMinutes())}`
    );
  }

  async function open(db) {
    selected = db;
    race = db.race || 1;
    report = null;
    launchText = '';
    try {
      report = await api.viewerReport(
        db.path,
        rootInfo ? rootInfo.path : null
      );
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function launch(db) {
    if (!db) return;
    busy = true;
    try {
      const result = await api.viewerLaunch(
        db.directory,
        Number(race || db.race || 1),
        false
      );
      const command = (result.launch.command || []).join(' ');
      const lines = [`$ ${command}`];
      if (result.launch.message) {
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

  function shortDir(path) {
    const parts = String(path || '').split('/').filter(Boolean);
    return parts.slice(-2).join('/') || '/';
  }

  onMount(() => scan(''));
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<header class="page-header">
  <div>
    <h1>Тесты</h1>
    <p class="muted small">
      Все доступные VPA*.DB: открыть отчёт по базе или запустить VPA под
      нужной расой (как кнопки рас на Host).
    </p>
  </div>
</header>

<section class="panel tests-path">
  <label>
    <span>Путь до тестовых баз</span>
    <div class="path-row">
      <input
        bind:value={rootPath}
        placeholder="/home/user/clients"
        disabled={loading}
        on:keydown={(event) => {
          if (event.key === 'Enter') scan(rootPath);
        }}
      />
      <button class="primary" on:click={() => scan(rootPath)} disabled={loading}>
        Сканировать
      </button>
    </div>
  </label>
  {#if rootInfo}
    <p class="muted small">
      {rootInfo.path} · найдено баз {rootInfo.count} (глубина до {rootInfo.max_depth})
    </p>
  {/if}
</section>

{#if miniStandError}
  <section class="panel">
    <p class="muted">Мини-стенд: {miniStandError}</p>
  </section>
{/if}

{#if miniStand?.exists}
  {@const progress = miniStand.progress || {}}
  {@const ladder = miniStand.ladder || {}}
  {@const turns = ladder.turns || []}
  {@const lastTurn = progress.last_turn || turns[turns.length - 1] || null}
  {@const lastRaces = (progress.last_turn && progress.last_turn.races) || []}
  <section class="panel">
    <div class="panel-head">
      <h2>Мини-стенд (decision bench)</h2>
      <span class="muted small detail-path" title={miniStand.path}>{miniStand.path}</span>
    </div>

    <div class="metrics-summary">
      <span>Чистых ходов: <b>{progress.passed_turns ?? ladder.passed_turns ?? '—'} / {ladder.max_turns ?? '—'}</b></span>
      <span>Остановка: ход <b>{ladder.stopped_at ?? progress.current_turn ?? '—'}</b></span>
      <span>Gate: <b>{progress.gate ?? ladder.gate ?? '—'}</b></span>
      <span>Рас: <b>{progress.races_total ?? (ladder.races ? ladder.races.length : '—')}</b></span>
      {#if lastTurn}
        <span>
          Последний ход: <b>{lastTurn.turn}</b>
          <span class:status-pass={lastTurn.status === 'PASS'} class:status-fail={lastTurn.status === 'FAIL'}>
            {lastTurn.status || '—'}
          </span>
          ({lastTurn.passed_races ?? '—'}/{lastTurn.races_total ?? '—'} рас)
        </span>
      {/if}
    </div>
    {#if miniStand.message}
      <p class="muted small">{miniStand.message}</p>
    {/if}

    {#if lastRaces.length}
      <div class="race-breakdown">
        <span class="muted small">Последний ход по расам:</span>
        {#each lastRaces as item (item.race)}
          <span
            class="race-chip"
            class:race-pass={item.status === 'PASS'}
            class:race-fail={item.status === 'FAIL'}
            title={(item.failures && item.failures.length) ? item.failures.join('; ') : item.status}
          >
            {item.race} {item.status === 'PASS' ? 'PASS' : 'FAIL'}
          </span>
        {/each}
      </div>
      {#if lastRaces.some((item) => item.status !== 'PASS' && item.failures?.length)}
        <ul class="failure-list">
          {#each lastRaces.filter((item) => item.status !== 'PASS') as item (item.race)}
            <li>
              <span class="status-fail">Раса {item.race}</span>: {item.failures?.[0] || 'FAIL'}
            </li>
          {/each}
        </ul>
      {/if}
    {/if}

    {#if turns.length}
      <div class="db-table">
        <table>
          <thead>
            <tr>
              <th>Ход</th>
              <th>Статус</th>
              <th>Рас прошло</th>
              <th>Команд</th>
              <th>Отклонено</th>
              <th>Convergence</th>
              <th>Orphan</th>
              <th>Unmet</th>
              <th>Причины / ошибки</th>
            </tr>
          </thead>
          <tbody>
            {#each turns as turn (turn.turn)}
              <tr class:row-fail={turn.status === 'FAIL'} class:row-pass={turn.status === 'PASS'}>
                <td>{turn.turn}</td>
                <td class:status-pass={turn.status === 'PASS'} class:status-fail={turn.status === 'FAIL'}>
                  {turn.status || '—'}
                </td>
                <td>{turn.passed_races ?? '—'}/{turn.races_total ?? '—'}</td>
                <td>{turn.commands ?? '—'}</td>
                <td>{turn.rejected ?? '—'}</td>
                <td>
                  {turn.convergence?.command_convergence_pct ?? '—'}% /
                  {turn.convergence?.obligation_coverage_pct ?? '—'}%
                </td>
                <td>{turn.convergence?.orphan_commands ?? '—'}</td>
                <td>{turn.convergence?.unmet_obligations ?? '—'}</td>
                <td class="failure-cell" title={(turn.failures || []).join('\n')}>
                  {(turn.failures && turn.failures.length) ? turn.failures[0] : '—'}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {:else}
      <p class="muted">Данные лестницы не найдены.</p>
    {/if}

    {#if miniStand.reports?.length}
      <div class="report-picker">
        <span class="muted small">Отчёты:</span>
        <div class="report-buttons">
          {#each miniStand.reports as item (item.path)}
            <button
              class:primary={miniStandReportPath === item.path}
              class:ghost={miniStandReportPath !== item.path}
              class="small-button"
              on:click={() => loadMiniStandReport(item.path)}
              disabled={miniStandReportLoading}
              title={item.name}
            >
              {item.label}
            </button>
          {/each}
        </div>
      </div>
      {#if miniStandReportLoading}
        <p class="muted small">Загрузка отчёта…</p>
      {:else if miniStandReport}
        <pre class="log-content">{miniStandReport}</pre>
      {/if}
    {/if}
  </section>
{/if}

<section class="panel">
  <div class="panel-head">
    <h2>Доступные VPA*.DB</h2>
    <div class="tests-filter">
      <input bind:value={filter} placeholder="фильтр по имени/каталогу" />
      <span class="muted small">{visible.length} / {databases.length}</span>
    </div>
  </div>
  <div class="db-table">
    <table>
      <thead>
        <tr>
          <th>
            <button class="sort-button" on:click={() => toggleSort('name')}>
              База {sortArrow('name')}
            </button>
          </th>
          <th>Раса</th>
          <th>КиБ</th>
          <th>
            <button class="sort-button" on:click={() => toggleSort('mtime')}>
              Изменена {sortArrow('mtime')}
            </button>
          </th>
          <th>
            <button class="sort-button" on:click={() => toggleSort('turns')}>
              Ходов {sortArrow('turns')}
            </button>
          </th>
          <th>
            <button class="sort-button" on:click={() => toggleSort('mp')}>
              MP {sortArrow('mp')}
            </button>
          </th>
          <th>Лидер</th>
          <th>Каталог</th>
          <th>Действия</th>
        </tr>
      </thead>
      <tbody>
        {#each visible as db (db.path)}
          <tr class:active={selected && selected.path === db.path}>
            <td class="db-name">
              {db.name}
              {#if db.report}<span class="badge">REPORT</span>{/if}
            </td>
            <td>{db.race || '?'}</td>
            <td>{(db.size / 1024).toFixed(1)}</td>
            <td title={new Date(db.mtime * 1000).toLocaleString()}>
              {formatMtime(db.mtime)}
            </td>
            <td title={db.metrics_error || ''}>
              {db.metrics ? db.metrics.turns : '—'}
            </td>
            <td title={db.metrics_error || ''}>
              {db.metrics ? db.metrics.mp : '—'}
            </td>
            <td>
              {db.metrics ? `${db.metrics.leader.race}: ${db.metrics.leader.score}` : '—'}
            </td>
            <td class="muted" title={db.directory}>{shortDir(db.directory)}</td>
            <td class="row-actions">
              <button class="ghost small-button" on:click={() => open(db)}>
                Просмотр
              </button>
              <button
                class="primary small-button"
                disabled={busy}
                on:click={() => {
                  selected = db;
                  race = db.race || 1;
                  launch(db);
                }}
              >
                Запуск VPA
              </button>
            </td>
          </tr>
        {:else}
          <tr>
            <td colspan="9" class="muted">
              {databases.length ? 'Ничего не подходит под фильтр.' : 'Базы не найдены.'}
            </td>
          </tr>
        {/each}
      </tbody>
    </table>
  </div>
</section>

{#if selected}
  <section class="panel">
    <div class="panel-head">
      <h2>{selected.name}</h2>
      <span class="muted small detail-path">{selected.path}</span>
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
      <button class="primary" on:click={() => launch(selected)} disabled={busy}>
        Запустить vpa {race} …
      </button>
    </div>

    {#if selected.metrics}
      <div class="metrics-summary">
        <span>Ходов: <b>{selected.metrics.turns}</b></span>
        <span>
          Первый/последний:
          <b>{selected.metrics.first_turn}/{selected.metrics.last_turn}</b>
        </span>
        <span>MP: <b>{selected.metrics.mp}</b></span>
        <span>MP/раса: <b>{selected.metrics.mp_per_race}</b></span>
        <span>
          Лидер:
          <b>{selected.metrics.leader.race} ({selected.metrics.leader.score})</b>
        </span>
      </div>
      <div class="db-table">
        <table class="scores-table">
          <thead>
            <tr>
              <th>Race</th>
              <th>Score</th>
              <th>Planets</th>
              <th>Bases</th>
              <th>Warships</th>
              <th>Freighters</th>
            </tr>
          </thead>
          <tbody>
            {#each selected.metrics.scores as item (item.race)}
              <tr>
                <td>{item.race}</td>
                <td>{item.score}</td>
                <td>{item.planets}</td>
                <td>{item.bases}</td>
                <td>{item.combat_ships}</td>
                <td>{item.freighters}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {:else if selected.metrics_error}
      <p class="muted small">Метрики недоступны: {selected.metrics_error}</p>
    {/if}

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
  </section>
{/if}

<style>
  .tests-path :global(input) {
    min-width: 26rem;
  }
  .tests-filter {
    display: flex;
    align-items: center;
    gap: 0.6rem;
  }
  .tests-filter input {
    padding: 8px 10px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--bg-elev);
    color: var(--text);
    min-width: 16rem;
  }
  .db-table {
    overflow-x: auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.92rem;
  }
  th,
  td {
    text-align: left;
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }
  th {
    color: var(--muted);
    font-weight: 600;
  }
  .sort-button {
    padding: 0;
    border: none;
    background: none;
    color: inherit;
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  .sort-button:hover {
    color: var(--text);
  }
  .metrics-summary {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem 1.25rem;
    margin: 0.25rem 0 0.75rem;
    font-size: 0.92rem;
  }
  .scores-table {
    margin-bottom: 1rem;
  }
  tr.active td {
    background: var(--bg-elev-2);
  }
  .db-name {
    font-weight: 600;
  }
  .badge {
    margin-left: 0.45rem;
    padding: 1px 6px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--accent);
    font-size: 0.72rem;
    font-weight: 600;
  }
  .row-actions {
    display: flex;
    gap: 0.5rem;
  }
  .detail-path {
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 60vw;
  }
  .status-pass {
    color: #7dca8a;
    font-weight: 600;
  }
  .status-fail {
    color: #ff9b8e;
    font-weight: 600;
  }
  .row-fail td {
    background: rgba(180, 60, 50, 0.08);
  }
  .failure-cell {
    max-width: 28rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .race-breakdown {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem 0.5rem;
    align-items: center;
    margin: 0.25rem 0 0.75rem;
  }
  .race-chip {
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    font-size: 0.8rem;
    white-space: nowrap;
  }
  .race-pass {
    color: #7dca8a;
  }
  .race-fail {
    color: #ff9b8e;
    border-color: rgba(255, 155, 142, 0.35);
  }
  .failure-list {
    margin: 0 0 0.75rem;
    padding-left: 1.2rem;
    font-size: 0.9rem;
  }
  .report-picker {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 0.75rem;
    align-items: center;
    margin: 0.75rem 0;
  }
  .report-buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
  }
</style>
