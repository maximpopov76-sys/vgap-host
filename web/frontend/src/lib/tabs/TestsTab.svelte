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

  let details = null;
  let detailsError = '';
  let detailsLoading = false;
  let detailsPath = '';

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

  async function loadDetails(db, selectedRace) {
    if (!db) return;
    detailsLoading = true;
    detailsError = '';
    const path = db.path;
    detailsPath = path;
    try {
      const result = await api.viewerDatabaseDetails(path, selectedRace);
      if (detailsPath === path && selected && selected.path === path) {
        details = result;
        race = Number(result.race || selectedRace || race || 1);
      }
    } catch (error) {
      if (detailsPath === path) {
        details = null;
        detailsError = error.message || String(error);
      }
    } finally {
      if (detailsPath === path) detailsLoading = false;
    }
  }

  async function onRaceChange() {
    if (selected) await loadDetails(selected, Number(race));
  }

  async function open(db) {
    selected = db;
    race = Number(db.race || 1);
    report = null;
    launchText = '';
    details = null;
    detailsError = '';
    const detailsPromise = loadDetails(db, race);
    try {
      report = await api.viewerReport(db.path, rootInfo ? rootInfo.path : null);
    } catch (error) {
      notify(error.message, 'error');
    }
    await detailsPromise;
  }

  async function launch(db, raceOverride = null) {
    if (!db) return;
    const launchRace = Number(raceOverride || race || db.race || 1);
    busy = true;
    try {
      selected = db;
      race = launchRace;
      const result = await api.viewerLaunch(db.directory, launchRace, false);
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

  async function launchDbRace(db, raceNumber) {
    selected = db;
    race = Number(raceNumber);
    launchText = '';
    await launch(db, raceNumber);
  }

  function shortDir(path) {
    const parts = String(path || '').split('/').filter(Boolean);
    return parts.slice(-2).join('/') || '/';
  }

  function fmtNum(value) {
    const n = Number(value ?? 0);
    return Number.isFinite(n) ? n.toLocaleString('ru-RU') : String(value ?? '—');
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
              <div class="race-launch-buttons" aria-label="Запуск VPA по расе">
                {#each races as item (item)}
                  <button
                    class="ghost small-button race-launch"
                    disabled={busy}
                    title={`Запустить VPA раса ${item}`}
                    on:click={() => launchDbRace(db, item)}
                  >
                    {item}
                  </button>
                {/each}
              </div>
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
        <select bind:value={race} disabled={busy || detailsLoading} on:change={onRaceChange}>
          {#each races as item (item)}
            <option value={item}>{item}</option>
          {/each}
        </select>
      </label>
      <button class="primary" on:click={() => launch(selected, Number(race))} disabled={busy}>
        Запустить vpa {race} …
      </button>
      {#if detailsLoading}
        <span class="muted small">Загрузка метрик…</span>
      {/if}
    </div>

    {#if detailsError}
      <p class="muted small">Детали базы недоступны: {detailsError}</p>
    {/if}

    {#if details}
      <div class="metrics-summary">
        <span>Ход: <b>{details.last_turn}</b></span>
        <span>Раса: <b>{details.race}</b></span>
        <span>Счёт: <b>{fmtNum(details.selected?.score)}</b></span>
        <span>Планеты: <b>{fmtNum(details.selected?.planets)}</b></span>
        <span>Базы: <b>{fmtNum(details.selected?.bases)}</b></span>
        <span>Корабли: <b>{fmtNum(details.selected?.ships_total)}</b></span>
      </div>

      <div class="detail-block">
        <h3>Сводка по расе {details.race}</h3>
        <p class="small">
          Добыто: топливо (N) <b>{fmtNum(details.selected?.mined?.neutronium)}</b>,
          тританиум <b>{fmtNum(details.selected?.mined?.tritanium)}</b>,
          дураниум <b>{fmtNum(details.selected?.mined?.duranium)}</b>,
          молибден <b>{fmtNum(details.selected?.mined?.molybdenum)}</b>,
          всего <b>{fmtNum(details.selected?.mined?.total)}</b>.
        </p>
        <p class="small">
          В наличии: supplies <b>{fmtNum(details.selected?.supplies_total)}</b>
          (планеты {fmtNum(details.selected?.supplies_planets)} + корабли {fmtNum(details.selected?.supplies_ships)}),
          кредиты <b>{fmtNum(details.selected?.credits_total)}</b>
          (планеты {fmtNum(details.selected?.credits_planets)} + корабли {fmtNum(details.selected?.credits_ships)}).
        </p>
      </div>

      <div class="db-table">
        <table class="scores-table wide-table">
          <thead>
            <tr>
              <th title="Race">Race</th>
              <th title="Score">Score</th>
              <th title="Planets">PLN</th>
              <th title="Colonies">CLN</th>
              <th title="Bases">BS</th>
              <th title="Ships total">SHP</th>
              <th title="Warships (combat)">WSHP</th>
              <th title="Freighters">FRS</th>
              <th title="Factories">FACT</th>
              <th title="Mines">MIN</th>
              <th title="Defense posts">DEF</th>
              <th title="Base defense">BDEF</th>
              <th title="Supplies total (planets+ships)">SUP</th>
              <th title="Credits total (planets+ships)">CRD</th>
              <th title="Colonists">COL</th>
              <th title="Natives">NAT</th>
              <th title="Population (colonists+natives)">POP</th>
              <th title="Tech engines (max)">TE</th>
              <th title="Tech hulls (max)">TH</th>
              <th title="Tech weapons (max)">TW</th>
              <th title="Tech torps (max)">TT</th>
              <th title="Mined neutronium (fuel)">MN</th>
              <th title="Mined tritanium">MT</th>
              <th title="Mined duranium">MD</th>
              <th title="Mined molybdenum">MM</th>
              <th title="Mined total">MΣ</th>
              <th title="Ground neutronium">GN</th>
              <th title="Ground tritanium">GT</th>
              <th title="Ground duranium">GD</th>
              <th title="Ground molybdenum">GM</th>
            </tr>
          </thead>
          <tbody>
            {#each details.races as item (item.race)}
              <tr class:active={item.race === details.race}>
                <td>{item.race}</td>
                <td>{fmtNum(item.score)}</td>
                <td>{fmtNum(item.planets)}</td>
                <td>{fmtNum(item.colonies)}</td>
                <td>{fmtNum(item.bases)}</td>
                <td>{fmtNum(item.ships_total)}</td>
                <td>{fmtNum(item.combat_ships)}</td>
                <td>{fmtNum(item.freighters)}</td>
                <td>{fmtNum(item.factories)}</td>
                <td>{fmtNum(item.mines)}</td>
                <td>{fmtNum(item.defense_posts)}</td>
                <td>{fmtNum(item.base_defense)}</td>
                <td>{fmtNum(item.supplies_total)}</td>
                <td>{fmtNum(item.credits_total)}</td>
                <td>{fmtNum(item.colonists)}</td>
                <td>{fmtNum(item.natives)}</td>
                <td>{fmtNum(item.population)}</td>
                <td>{item.tech.e}</td>
                <td>{item.tech.h}</td>
                <td>{item.tech.w}</td>
                <td>{item.tech.t}</td>
                <td>{fmtNum(item.mined.neutronium)}</td>
                <td>{fmtNum(item.mined.tritanium)}</td>
                <td>{fmtNum(item.mined.duranium)}</td>
                <td>{fmtNum(item.mined.molybdenum)}</td>
                <td>{fmtNum(item.mined.total)}</td>
                <td>{fmtNum(item.ground.neutronium)}</td>
                <td>{fmtNum(item.ground.tritanium)}</td>
                <td>{fmtNum(item.ground.duranium)}</td>
                <td>{fmtNum(item.ground.molybdenum)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>

      <div class="detail-block">
        <h3>Военные корабли ({details.ships.counts.military})</h3>
        {#if details.ships.military.length}
          <div class="db-table">
            <table class="ships-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Корпус</th>
                  <th>Двигатель</th>
                  <th>Вооружение</th>
                </tr>
              </thead>
              <tbody>
                {#each details.ships.military as ship (ship.id)}
                  <tr>
                    <td>{ship.id}</td>
                    <td title={`Hull ${ship.hull_id}`}>{ship.hull}</td>
                    <td title={`Engine ${ship.engine_id}`}>{ship.engine}</td>
                    <td>{ship.armament}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        {:else}
          <p class="muted small">Военных кораблей нет.</p>
        {/if}
      </div>

      <div class="detail-block">
        <h3>Гражданские корабли ({details.ships.counts.civilian})</h3>
        {#if details.ships.civilian.length}
          <div class="db-table">
            <table class="ships-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Тип</th>
                  <th>Корпус</th>
                  <th>Двигатель</th>
                  <th>Вооружение</th>
                </tr>
              </thead>
              <tbody>
                {#each details.ships.civilian as ship (ship.id)}
                  <tr>
                    <td>{ship.id}</td>
                    <td>{ship.kind}</td>
                    <td title={`Hull ${ship.hull_id}`}>{ship.hull}</td>
                    <td title={`Engine ${ship.engine_id}`}>{ship.engine}</td>
                    <td>{ship.armament}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        {:else}
          <p class="muted small">Гражданских кораблей нет.</p>
        {/if}
      </div>
    {:else if selected.metrics}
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
    width: auto;
    max-width: none;
    table-layout: auto;
    border-collapse: collapse;
    font-size: 0.92rem;
  }
  th,
  td {
    text-align: left;
    padding: 4px 6px;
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
    flex-wrap: wrap;
    align-items: flex-start;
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
  .race-launch-buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem;
    align-items: center;
  }
  .race-launch {
    min-width: 1.8rem;
    padding: 2px 6px;
    text-align: center;
  }
  .detail-block {
    margin: 0.75rem 0;
  }
  .detail-block h3 {
    margin: 0 0 0.4rem;
    font-size: 0.95rem;
  }
  .detail-block p {
    margin: 0.2rem 0;
  }
  .wide-table th,
  .wide-table td {
    padding: 3px 5px;
    white-space: nowrap;
  }
  .ships-table th,
  .ships-table td {
    white-space: nowrap;
  }
</style>
