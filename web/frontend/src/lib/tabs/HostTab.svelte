<script>
  import { onMount } from 'svelte';
  import { api } from '../api.js';
  import MapPreview from '../components/MapPreview.svelte';

  let games = [];
  let selected = null;
  let detail = null;
  let loading = false;
  let busy = false;
  let message = '';
  let messageKind = 'info';

  let turns = 1;
  let report = null;
  let pendingConfirm = false;
  let raceClients = [];
  let raceBusy = 0;
  let deleteTarget = null;
  let raceButtons = [];
  let hostTrn = {};
  // Races the vgap_bot plays before every host turn.  combinedUniverse is the
  // debug mode: after the turn every RST is merged into the human client's VPA
  // database; in normal mode the bots just play and no VPA runs.
  let botRaces = [];
  let combinedUniverse = false;

  const raceNumbers = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];

  // Svelte's legacy compiler evaluates template expressions in `untrack` and
  // only tracks variables referenced directly in the markup. Reading
  // `raceClients`/`report` inside helper functions therefore did not repaint
  // the Host buttons after a turn — only a full page reload did. Build the
  // view-models in reactive statements that reference the sources directly,
  // then iterate over these arrays/maps in the template.
  $: {
    const clients = raceClients || [];
    const reportRaces = report?.races || [];
    raceButtons = raceNumbers.map((race) => {
      const client = clients.find((item) => item.race === race) || null;
      const fallback = reportRaces.find((item) => item.race === race) || null;
      let state = 'gray';
      if (client) {
        state = client.state;
      } else if (fallback?.client) {
        state = 'yellow';
      }
      let title = `Раса ${race}`;
      if (client) {
        if (state === 'gray') {
          title = `Раса ${race}: клиента нет — нажмите, чтобы создать ${client.deploy_name}`;
        } else if (state === 'yellow') {
          title = client.has_rst
            ? `Раса ${race}: клиент ${client.client_name} ждёт запуска (в каталоге есть RST)`
            : `Раса ${race}: клиент ${client.client_name} ждёт запуска (нужен TRN)`;
        } else {
          title =
            `Раса ${race}: TRN готов` +
            `${client.trn_timestamp ? ` (${client.trn_timestamp})` : ''} — нажмите, чтобы открыть клиент`;
        }
      }
      return { race, state, title };
    });
  }

  $: hostTrn = (report?.races || []).reduce((acc, item) => {
    let state = 'missing';
    if (item.status === 'fresh') state = 'fresh';
    else if (item.status === 'stale' || item.status === 'invalid') state = 'warn';
    const parts = [`Раса ${item.race}`, `ход ${report?.turn ?? '?'}`];
    if (item.timestamp) parts.push(item.timestamp);
    parts.push(statusLabel(item.status || 'missing'));
    acc[item.race] = { state, title: parts.join(' · ') };
    return acc;
  }, {});

  // Маркер игры хранит {id,name,version}; без него использован стандартный список.
  $: shipListLabel = detail?.shiplist
    ? `${detail.shiplist.name}${detail.shiplist.version ? ` (v${detail.shiplist.version})` : ''}`
    : "стандартный (THOST / Tim's HOST)";

  function launchEnvOptions() {
    try {
      return JSON.parse(localStorage.getItem('vgap-launch-env') || '{}');
    } catch {
      return {};
    }
  }

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 7000);
    }
  }

  async function loadGames() {
    try {
      games = await api.listGames();
      if (selected && !games.some((game) => game.name === selected)) {
        selected = null;
        detail = null;
      }
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function openGame(name) {
    selected = name;
    detail = null;
    loading = true;
    report = null;
    pendingConfirm = false;
    try {
      detail = await api.getGame(name);
      await Promise.all([loadReport(), loadRaceClients()]);
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      loading = false;
    }
  }

  async function refreshAll() {
    if (!selected) return;
    try {
      detail = await api.getGame(selected);
      await loadGames();
      await Promise.all([loadReport(true), loadRaceClients(true)]);
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function refreshDetail() {
    await refreshAll();
  }

  async function loadRaceClients(quiet = false) {
    if (!selected) {
      raceClients = [];
      return;
    }
    try {
      const payload = await api.gameClients(selected);
      raceClients = payload?.races || [];
    } catch (error) {
      if (!quiet) notify(error.message, 'error');
    }
  }

  async function loadReport(quiet = false) {
    if (!selected) return;
    try {
      report = await api.prepareTurn(selected);
      pendingConfirm = false;
    } catch (error) {
      if (!quiet) notify(error.message, 'error');
    }
  }

  function raceItem(race) {
    return raceClients.find((item) => item.race === race) || null;
  }

  async function watchRaceUntilGreen(race) {
    // VPA can stay open for a long time; keep watching well past a normal
    // session so the button turns green as soon as the client writes its TRN.
    for (let i = 0; i < 3600; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (!selected) return;
      await loadRaceClients(true);
      const item = raceItem(race);
      if (item && item.state === 'green') {
        await refreshAll();
        return;
      }
    }
  }

  async function raceClick(race) {
    if (!selected || busy || raceBusy) return;
    const item = raceItem(race);
    raceBusy = race;
    try {
      if (!item || !item.linked) {
        const name = item?.deploy_name || `PL${race}_${selected}`;
        await api.deployClient({ game: selected, race, name, run: false });
        notify(
          `Создан клиент ${name}. Раса ${race} ждёт первого запуска (жёлтая кнопка).`,
          'success'
        );
      } else {
        const result = await api.launchClient(item.client, false, {
          env: launchEnvOptions(),
        });
        const prepCode = result.launch?.prep?.exit_code;
        notify(
          `Клиент расы ${race} запущен${prepCode !== undefined ? ` (/B: ${prepCode})` : ''}. ` +
            'После завершения VPA TRN автоматически уедет на хост.',
          'success'
        );
        watchRaceUntilGreen(race);
      }
      await refreshAll();
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      raceBusy = 0;
    }
  }

  function toggleBotRace(race, checked) {
    if (checked) {
      botRaces = [...new Set([...botRaces, race])].sort((a, b) => a - b);
    } else {
      botRaces = botRaces.filter((item) => item !== race);
    }
  }

  async function runNow(confirmMissing = false) {
    if (!selected) return;
    busy = true;
    try {
      const result = await api.runTurns(selected, Number(turns), confirmMissing, {
        bot_races: botRaces,
        combined_universe: combinedUniverse,
      });
      detail = result.game;
      report = result.report || report;
      pendingConfirm = false;
      const archived = result.archived?.length
        ? ` Архив: ${result.archived.length} TRN.`
        : '';
      const vpaErrors = (result.vpa || []).reduce(
        (sum, item) => sum + (item.errors?.length || 0),
        0
      );
      const vpaNote = vpaErrors ? ` Ошибок VPA: ${vpaErrors}.` : '';
      notify(
        `Ход прокручен: ${result.before} → ${result.after}.${archived}${vpaNote}`,
        vpaErrors ? 'error' : 'success'
      );
      await refreshAll();
    } catch (error) {
      if (error.status === 409 && error.body?.report) {
        report = error.body.report;
        pendingConfirm = true;
        notify(error.message, 'error');
      } else {
        notify(error.message, 'error');
      }
    } finally {
      busy = false;
    }
  }

  async function makeBackup() {
    if (!selected) return;
    busy = true;
    try {
      const created = await api.createBackup(selected);
      notify(`Создан бэкап ${created.name}.`, 'success');
      await refreshAll();
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  async function restore(backup) {
    if (!selected) return;
    if (!confirm(`Восстановить «${selected}» из ${backup}? Текущее состояние будет сохранено как новый бэкап.`)) {
      return;
    }
    busy = true;
    try {
      const result = await api.restoreBackup(selected, backup);
      detail = result.game;
      notify(`Игра восстановлена из ${backup}.`, 'success');
      await refreshAll();
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  function askDeleteGame(game) {
    deleteTarget = game;
  }

  function cancelDeleteGame() {
    deleteTarget = null;
  }

  async function confirmDeleteGame() {
    const game = deleteTarget;
    if (!game) return;
    busy = true;
    try {
      await api.deleteGame(game.name);
      if (selected === game.name) {
        selected = null;
        detail = null;
        report = null;
        raceClients = [];
      }
      deleteTarget = null;
      await loadGames();
      notify(`Игра «${game.name}» удалена.`, 'success');
    } catch (error) {
      notify(error.message, 'error');
      deleteTarget = null;
    } finally {
      busy = false;
    }
  }

  function formatDate(timestamp) {
    if (!timestamp) return '—';
    return new Date(timestamp * 1000).toLocaleString('ru-RU');
  }

  function statusLabel(status) {
    return {
      fresh: 'свежий',
      stale: 'устарел',
      missing: 'нет',
      invalid: 'повреждён',
      duplicate: 'уже применён',
    }[status] || status;
  }

  onMount(() => {
    loadGames();
    const tick = () => {
      if (!selected || busy || raceBusy) return;
      loadRaceClients(true);
      if (!pendingConfirm) loadReport(true);
    };
    const timer = setInterval(tick, 2000);
    const onFocus = () => {
      if (selected) refreshAll();
    };
    const onVisible = () => {
      if (!document.hidden && selected) refreshAll();
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisible);
    };
  });
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<div class="host-layout">
  <aside class="host-games panel">
    <div class="panel-head">
      <h2>Игры</h2>
      <span class="muted small">{games.length}</span>
    </div>
    <div class="game-list">
      {#each games as game (game.name)}
        <div class="game-row">
          <button
            class="game-item"
            class:active={selected === game.name}
            on:click={() => openGame(game.name)}
            disabled={busy}
          >
            <MapPreview points={game.map_points || []} height={64} />
            <span class="game-name">{game.name}</span>
            <span class="game-meta">ход {game.turn} · игроков {game.players.length}</span>
            {#each game.backups || [] as item (item.name)}
              <span class="backup-inline">{item.name}</span>
            {/each}
          </button>
          <button
            class="delete-game"
            title="Удалить игру"
            aria-label="Удалить игру"
            on:click|stopPropagation={() => askDeleteGame(game)}
            disabled={busy}
          >×</button>
        </div>
      {:else}
        <p class="muted small">Игр пока нет. Создайте галактику во вкладке «New Universe Master».</p>
      {/each}
    </div>
  </aside>

  <div class="host-detail">
    {#if !selected}
      <section class="panel">
        <h1>Хост</h1>
        <p class="muted">
          Выберите игру слева. Перед ходом хост соберёт TRN из связанных клиентских
          каталогов и покажет отчёт.
        </p>
      </section>
    {:else if loading || !detail}
      <section class="panel"><p class="muted">Загрузка…</p></section>
    {:else}
      <header class="page-header">
        <div>
          <h1>{detail.name}</h1>
          <p class="muted small">
            {detail.engine} · Ship list: {shipListLabel} · обновлено {formatDate(detail.updated)}
          </p>
        </div>
        <div class="header-actions">
          <button class="ghost" on:click={refreshDetail} disabled={busy}>Обновить</button>
        </div>
      </header>

      <div class="host-stats">
        <div class="turn-column">
          <section class="panel">
            <div class="panel-head">
              <h2>Прокрутить ход</h2>
            </div>
            <div class="turn-body">
              <div class="turn-controls">
                <div class="row">
                  <label class="inline">
                    <span>Ходов</span>
                    <input type="number" min="1" max="100" bind:value={turns} disabled={busy} />
                  </label>
                  <button class="primary" on:click={() => runNow(false)} disabled={busy}>
                    {busy ? 'PHost работает…' : 'Прокрутить ход'}
                  </button>
                  {#if pendingConfirm}
                    <button class="danger" on:click={() => runNow(true)} disabled={busy}>
                      Подтвердить ход без свежих TRN
                    </button>
                  {/if}
                </div>
              </div>
              <div class="race-indicator" aria-label="TRN в каталоге хоста">
                {#each raceButtons as item (item.race)}
                  <span class="race-number {hostTrn[item.race]?.state || 'missing'}"
                    title={hostTrn[item.race]?.title || `Раса ${item.race}`}>{item.race}</span>
                {/each}
              </div>
            </div>
          </section>

          <section class="panel">
            <h2>Ход</h2>
            <div class="stat-value">{detail.turn}</div>
            <p class="muted small">Игроков с файлами: {detail.players.length}</p>
          </section>
        </div>

        <section class="panel">
          <div class="panel-head">
            <h2>Клиенты</h2>
            <span class="muted small">нажмите расу</span>
          </div>
          <div class="clients-row">
            <div class="race-bot-grid">
              {#each raceButtons as item (item.race)}
                <div class="race-cell">
                  <input
                    type="checkbox"
                    class="bot-check"
                    checked={botRaces.includes(item.race)}
                    disabled={busy || raceBusy !== 0}
                    aria-label={`Назначить бота на расу ${item.race}`}
                    title={`Бот играет за расу ${item.race}: при прокрутке его TRN заменит команды`}
                    on:change={(event) => toggleBotRace(item.race, event.currentTarget.checked)}
                  />
                  <button
                    class="race-button {item.state}"
                    class:active={raceBusy === item.race}
                    class:bot={botRaces.includes(item.race)}
                    title={`${item.title}${botRaces.includes(item.race) ? ' · бот перезапишет TRN при прокрутке' : ''}`}
                    disabled={busy || raceBusy !== 0}
                    on:click={() => raceClick(item.race)}
                  >{item.race}</button>
                </div>
              {/each}
            </div>
            <div class="combined-universe">
              <label
                class="inline checkbox-inline"
                title="Обычный режим (галочка снята): боты играют только за отмеченные расы, каждая раса получает свой RST, VPA не запускается. Отладочный режим (галочка стоит): после каждого хода все RST копируются в каталог вашей расы и VPA /B прогоняет все 11 рас (раса 1 последней), чтобы в VPA1.DB были данные всех рас."
              >
                <input type="checkbox" bind:checked={combinedUniverse} disabled={busy} />
                <span>Включать в мою базу все расы</span>
              </label>
              <p class="muted small combined-hint">
                Без галочки: боты играют за отмеченные расы, RST не дублируются,
                VPA не запускается. С галочкой (отладка): все RST копируются в ваш
                каталог, VPA /B собирает данные всех 11 рас в вашей базе.
              </p>
            </div>
          </div>
          <div class="race-legend muted small">
            <span><i class="dot gray"></i>нет клиента</span>
            <span><i class="dot yellow"></i>ждёт запуска</span>
            <span><i class="dot green"></i>TRN готов</span>
          </div>
          <MapPreview points={detail.map_points || []} height={150} />
        </section>
      </div>

      {#if report}
        <section class="panel">
          <h2>Отчёт по TRN</h2>
          <p class="muted small">
            Отчёт по TRN на ход {report.turn}: свежих — {report.counts.fresh},
            нет — {report.counts.missing}, устарели — {report.counts.stale},
            повреждены — {report.counts.invalid}.
          </p>
          <table>
            <thead>
              <tr><th>Раса</th><th>Клиент</th><th>Статус</th><th>Время</th></tr>
            </thead>
            <tbody>
              {#each report.races as item (item.race)}
                <tr>
                  <td>{item.race}</td>
                  <td>{item.client ? item.client.split('/').pop() : '—'}</td>
                  <td class:warn={item.status !== 'fresh'}>{statusLabel(item.status)}</td>
                  <td class="muted small">{item.timestamp || '—'}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </section>
      {/if}

      <section class="panel">
        <div class="panel-head">
          <h2>Бэкапы</h2>
          <button class="secondary small-button" on:click={makeBackup} disabled={busy}>
            Создать бэкап
          </button>
        </div>
        {#if detail.backups && detail.backups.length}
          <ul class="backup-list">
            {#each detail.backups as item, index (item.name)}
              <li>
                <span class="backup-name">{item.name}</span>
                <button class="ghost small-button" on:click={() => restore(item.name)} disabled={busy}>
                  Восстановить
                </button>
              </li>
            {/each}
          </ul>
        {:else}
          <p class="muted small">Бэкапов пока нет.</p>
        {/if}
      </section>

      <section class="panel">
        <details>
          <summary>Игроки и файлы мира</summary>
          {#if detail.players.length}
            <table>
              <thead><tr><th>Раса</th><th>RST</th><th>TRN</th></tr></thead>
              <tbody>
                {#each detail.players as player}
                  <tr>
                    <td>Раса {player.race}</td>
                    <td>{player.has_rst ? `${player.rst_size} байт` : '—'}</td>
                    <td>{player.has_trn ? `${player.trn_size} байт` : '—'}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          {:else}
            <p class="muted small">RST ещё не созданы. Прокрутите первый ход.</p>
          {/if}
          <table>
            <thead><tr><th>Файл</th><th>Статус</th><th class="right">Размер</th></tr></thead>
            <tbody>
              {#each detail.files as file}
                <tr>
                  <td><code>{file.name}</code></td>
                  <td class:warn={!file.exists}>{file.exists ? 'OK' : 'нет'}</td>
                  <td class="right">{file.exists ? file.size : '—'}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </details>
      </section>

      <section class="panel">
        <h2>Лог PHost</h2>
        <pre class="log">{detail.log_tail || 'host.log пока пуст'}</pre>
      </section>
    {/if}
  </div>
</div>

{#if deleteTarget}
  <div class="modal-backdrop">
    <div class="modal">
      <p>Удалить игру "{deleteTarget.name}"?</p>
      <div class="modal-actions">
        <button class="primary" on:click={confirmDeleteGame}>Да</button>
        <button class="ghost" on:click={cancelDeleteGame}>Нет</button>
      </div>
    </div>
  </div>
{/if}

<style>
  /* Левая колонка host-stats: «Прокрутить ход» над «Ход», шириной в колонку. */
  .turn-column {
    display: grid;
    gap: 18px;
    align-content: start;
    min-width: 0;
  }

  /* Кнопки хода + столбик TRN. */
  .turn-body {
    display: flex;
    align-items: flex-start;
    gap: 18px;
  }

  .turn-controls {
    flex: 1;
    min-width: 0;
    display: grid;
    gap: 10px;
  }

  .race-indicator {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 1px;
    margin-left: auto;
    font-variant-numeric: tabular-nums;
    line-height: 1.3;
  }

  .race-number {
    width: 24px;
    text-align: right;
    font-weight: 700;
    cursor: default;
  }

  .race-number.fresh {
    color: var(--success);
  }

  .race-number.warn {
    color: #facc15;
  }

  .race-number.missing {
    color: var(--muted);
  }

  /* Строка «Клиенты»: слева сетка рас, справа объединённая вселенная. */
  .clients-row {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 12px 20px;
    margin: 4px 0 10px;
  }

  .race-bot-grid {
    flex: 1 1 260px;
    min-width: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 8px 6px;
    margin: 0;
  }

  .race-cell {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 3px;
  }

  .bot-check {
    margin: 0;
    accent-color: #a855f7;
    cursor: pointer;
  }

  .bot-check:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }

  .checkbox-inline {
    gap: 6px;
  }

  .checkbox-inline input {
    accent-color: #a855f7;
  }

  .combined-universe {
    flex: 0 1 auto;
    max-width: 100%;
    display: grid;
    gap: 4px;
    padding-top: 2px;
  }

  .combined-hint {
    margin: 0;
  }

  .race-button {
    width: 34px;
    height: 34px;
    padding: 0;
    border-radius: 10px;
    border: 1px solid var(--border);
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    cursor: pointer;
    transition: transform 0.12s ease, box-shadow 0.12s ease;
  }

  .race-button:hover:not(:disabled) {
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.28);
  }

  .race-button:disabled {
    opacity: 0.55;
    cursor: progress;
  }

  .race-button.gray {
    background: rgba(148, 163, 184, 0.12);
    border-color: rgba(148, 163, 184, 0.35);
    color: var(--muted);
  }

  .race-button.yellow {
    background: rgba(250, 204, 21, 0.18);
    border-color: rgba(250, 204, 21, 0.6);
    color: #facc15;
  }

  .race-button.green {
    background: rgba(74, 222, 128, 0.18);
    border-color: rgba(74, 222, 128, 0.55);
    color: var(--success);
  }

  /* A race assigned to the bot keeps its state colour's meaning but turns
     purple so the user sees which buttons the next run will overwrite. */
  .race-button.bot {
    background: rgba(168, 85, 247, 0.28);
    border-color: rgba(168, 85, 247, 0.85);
    color: #e9d5ff;
    box-shadow: inset 0 0 0 1px rgba(168, 85, 247, 0.35);
  }

  .race-button.active {
    outline: 2px solid var(--accent, #60a5fa);
    outline-offset: 1px;
  }

  .race-legend {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    margin-bottom: 12px;
  }

  .race-legend span {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }

  .race-legend .dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    display: inline-block;
  }

  .race-legend .dot.gray {
    background: rgba(148, 163, 184, 0.7);
  }

  .race-legend .dot.yellow {
    background: #facc15;
  }

  .race-legend .dot.green {
    background: var(--success);
  }

  .game-row {
    display: flex;
    gap: 6px;
    align-items: stretch;
  }

  .game-row .game-item {
    flex: 1;
    min-width: 0;
  }

  .delete-game {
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

  .delete-game:hover {
    color: #f87171;
    border-color: rgba(248, 113, 113, 0.6);
  }

  .delete-game:disabled {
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
</style>
