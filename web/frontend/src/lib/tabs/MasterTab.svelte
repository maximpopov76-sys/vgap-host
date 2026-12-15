<script>
  import { onMount } from 'svelte';
  import { api } from '../api.js';

  let workspace = null;
  let busy = false;
  let message = '';
  let messageKind = 'info';
  let created = null;

  let maps = [];
  let mapsLoading = false;
  let selectedMap = '';
  let selectedMapInfo = null;
  $: selectedMapInfo = maps.find((item) => item.path === selectedMap) || null;

  // Пакеты ship-list'ов: значение селекта — id пакета, "" — встроенный стандарт.
  let shiplists = [];
  let shiplistsLoading = false;
  let shiplistsRoot = '';
  let selectedShiplist = '';
  $: selectedShiplistInfo =
    shiplists.find((item) => item.id === selectedShiplist) || null;

  // Все 500 координат выбранной карты читаются из её .dat на бэкенде:
  // JSON метаданных хранит только homes/overlays, а не сами планеты.
  let selectedPoints = null;
  let pointsLoading = false;
  let pointsError = '';
  let pointsSeq = 0;

  $: if (selectedMap) {
    loadMapPoints(selectedMap);
  } else {
    selectedPoints = null;
    pointsError = '';
    pointsLoading = false;
  }

  async function loadMapPoints(path) {
    const seq = ++pointsSeq;
    pointsLoading = true;
    pointsError = '';
    selectedPoints = null;
    try {
      const data = await api.mapPoints(path);
      if (seq !== pointsSeq || path !== selectedMap) return;
      selectedPoints = data;
    } catch (error) {
      if (seq !== pointsSeq || path !== selectedMap) return;
      pointsError = error.message;
    } finally {
      if (seq === pointsSeq) pointsLoading = false;
    }
  }

  const PREVIEW_SIZE = 100;

  function buildPreview(points, homes) {
    if (!Array.isArray(points) || points.length === 0) return null;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const [x, y] of points) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
    const span = Math.max(maxX - minX, maxY - minY, 1);
    const padding = span * 0.04;
    const size = span + padding * 2;
    const left = (minX + maxX) / 2 - size / 2;
    const bottom = (minY + maxY) / 2 - size / 2;
    const project = ([x, y]) => [
      ((x - left) / size) * PREVIEW_SIZE,
      // В SVG y растёт вниз, а в карте — вверх: ось инвертируется.
      ((bottom + size - y) / size) * PREVIEW_SIZE,
    ];
    return {
      planets: points.map(project),
      homes: (Array.isArray(homes) ? homes : [])
        .filter((point) => Array.isArray(point) && point.length >= 2)
        .map(project),
    };
  }

  $: mapPreview = buildPreview(selectedPoints?.points, selectedPoints?.homes);

  let form = {
    name: '',
    force: false,
  };

  let master = {
    seed: 42,
    races: 11,
    planets_per_race: 5,
    homes: '',
  };
  let masterLoaded = false;
  let savingMaster = false;

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 8000);
    }
  }

  async function loadWorkspace() {
    try {
      workspace = await api.getWorkspace();
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function loadMasterSettings() {
    try {
      const settings = await api.getMasterSettings();
      master = {
        seed: settings.seed,
        races: settings.races,
        planets_per_race: settings.planets_per_race,
        homes: (settings.homes || []).join(', '),
      };
      masterLoaded = true;
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  async function loadMaps() {
    mapsLoading = true;
    try {
      maps = await api.mapList();
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      mapsLoading = false;
    }
  }

  async function loadShiplists() {
    shiplistsLoading = true;
    try {
      const data = await api.shiplists();
      shiplists = data.shiplists || [];
      shiplistsRoot = data.root || '';
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      shiplistsLoading = false;
    }
  }

  function parseHomes(value) {
    return String(value)
      .split(/[\s,;]+/)
      .filter((item) => item !== '')
      .map(Number);
  }

  function homesValid(homes) {
    return (
      homes.length === 11 &&
      homes.every((number) => Number.isInteger(number) && number >= 1 && number <= 500)
    );
  }

  function gamesRootLabel() {
    if (!workspace) return '…';
    const root = workspace.games_root || '';
    return root.endsWith('/') ? root : `${root}/`;
  }

  async function saveMaster() {
    const homes = parseHomes(master.homes);
    if (!homesValid(homes)) {
      notify('Homeworlds: нужно 11 целых чисел в диапазоне 1..500.', 'error');
      return;
    }
    savingMaster = true;
    try {
      const settings = await api.saveMasterSettings({
        seed: Number(master.seed),
        races: Number(master.races),
        planets_per_race: Number(master.planets_per_race),
        homes,
      });
      master.homes = (settings.homes || homes).join(', ');
      notify('Настройки мастера сохранены в config/master.json.', 'success');
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      savingMaster = false;
    }
  }

  async function generate() {
    if (!form.name.trim()) {
      notify('Укажите имя папки.', 'error');
      return;
    }
    const homes = parseHomes(master.homes);
    const payload = {
      name: form.name.trim(),
      seed: Number(master.seed),
      races: Number(master.races),
      planets_per_race: Number(master.planets_per_race),
      force: Boolean(form.force),
      map: selectedMap || null,
      shiplist: selectedShiplist || null,
    };
    // Без выбранной карты homes уходит только валидным: иначе бэкенд возьмёт
    // сохранённые настройки. У выбранной карты приоритет у её родных миров.
    if (!selectedMap && homesValid(homes)) payload.homes = homes;

    busy = true;
    created = null;
    try {
      created = await api.createUniverse(payload);
      notify(`Вселенная «${created.name}» создана на ходу ${created.turn}.`, 'success');
      form.name = '';
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  onMount(async () => {
    await Promise.all([
      loadWorkspace(),
      loadMasterSettings(),
      loadMaps(),
      loadShiplists(),
    ]);
  });
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<header class="page-header">
  <div>
    <h1>New Universe Master</h1>
    <p class="muted small">
      {workspace ? `Корень игр: ${workspace.games_root}` : 'Загружаем настройки…'}
    </p>
  </div>
</header>

<div class="master-layout">
  <section class="panel narrow">
    <h2>Новая галактика</h2>

    <label>
      <span>Имя папки нового хоста</span>
      <div class="path-row">
        <span class="accent-path games-path">{gamesRootLabel()}</span>
        <input bind:value={form.name} placeholder="my-universe" maxlength="64" disabled={busy} />
      </div>
    </label>
    <p class="muted small">
      Будет создан пустой каталог со всеми файлами мира, стартовыми планетами,
      кораблями и RST всех рас. Каталог должен быть пустым или отсутствовать.
    </p>

    <label>
      <span>Карта вселенной</span>
      <select bind:value={selectedMap} disabled={busy || mapsLoading}>
        <option value="">По умолчанию / случайная</option>
        {#each maps as item (item.path)}
          <option value={item.path}>
            {item.type_name} · {item.name} · домов {item.homes.length}
          </option>
        {/each}
      </select>
    </label>

    {#if selectedMapInfo}
      <div class="map-choice">
        {#if mapPreview}
          <svg
            class="map-preview"
            viewBox="0 0 100 100"
            role="img"
            aria-label={`Все планеты карты ${selectedMapInfo.name}: ${selectedPoints?.points.length ?? 0}`}
          >
            {#each mapPreview.planets as [x, y]}
              <circle class="planet" cx={x} cy={y} r="0.6" />
            {/each}
            {#each mapPreview.homes as [x, y]}
              <circle class="home" cx={x} cy={y} r="1.7" />
            {/each}
          </svg>
        {:else}
          <div class="map-preview placeholder {pointsError ? 'error' : ''}">
            {pointsLoading ? '…' : pointsError ? '!' : '·'}
          </div>
        {/if}
        <div class="map-meta">
          <p>
            <strong>{selectedMapInfo.type_name}</strong>
            · планет: {selectedPoints?.points.length ?? '…'}
            · родных миров: {selectedMapInfo.homes.length}
          </p>
          <p class="muted small map-path">{selectedMapInfo.path}</p>
        </div>
      </div>
    {:else if mapsLoading}
      <p class="muted small">Загружаем список карт…</p>
    {:else if maps.length === 0}
      <p class="muted small">
        Готовых карт нет: будет использована стандартная карта. Создайте карту на
        вкладке Map Generator.
      </p>
    {/if}

    <label>
      <span>Ship list</span>
      <select bind:value={selectedShiplist} disabled={busy || shiplistsLoading}>
        <option value="">Стандартный (THOST / Tim's HOST)</option>
        {#each shiplists as item (item.id)}
          <option value={item.id} disabled={!item.valid}>
            {item.name}{item.version ? ` · v${item.version}` : ''}{item.valid
              ? ''
              : ' · невалиден'}
          </option>
        {/each}
      </select>
    </label>

    {#if selectedShiplistInfo}
      <div class="shiplist-info">
        <p class="shiplist-title">
          <strong>{selectedShiplistInfo.name}</strong>
          {#if selectedShiplistInfo.version}· v{selectedShiplistInfo.version}{/if}
        </p>
        {#if selectedShiplistInfo.author || selectedShiplistInfo.era}
          <p class="muted small">
            {selectedShiplistInfo.author || 'автор неизвестен'}{selectedShiplistInfo.era
              ? ` · ${selectedShiplistInfo.era}`
              : ''}
          </p>
        {/if}
        {#if selectedShiplistInfo.description}
          <p class="small">{selectedShiplistInfo.description}</p>
        {/if}
        {#if selectedShiplistInfo.warnings?.length}
          <div class="shiplist-warnings">
            <p class="small"><strong>Предупреждения:</strong></p>
            <ul>
              {#each selectedShiplistInfo.warnings as warning}
                <li class="small">{warning}</li>
              {/each}
            </ul>
          </div>
        {/if}
      </div>
    {:else}
      <p class="muted small">
        Стандартный список THOST / Tim's HOST: встроенные файлы проекта, ничего
        дополнительно выбирать не нужно.
      </p>
      {#if shiplistsLoading}
        <p class="muted small">Загружаем ship-list'ы…</p>
      {:else if shiplists.length === 0}
        <p class="muted small">
          Библиотека пуста: {shiplistsRoot || 'каталог не задан'}. Добавьте пакеты в
          ShipLists DIR на вкладке Settings.
        </p>
      {/if}
    {/if}

    <label class="inline checkbox">
      <input type="checkbox" bind:checked={form.force} disabled={busy} />
      <span>Перезаписать непустой каталог</span>
    </label>

    <button class="primary" on:click={generate} disabled={busy}>
      {busy ? 'Генерируем…' : 'Сгенерировать галактику'}
    </button>

    {#if created}
      <div class="result-box">
        <p><strong>{created.name}</strong> · ход {created.turn} · игроков {created.players.length}</p>
        <p class="muted small">{created.files.filter((f) => f.exists).length} файлов мира на месте.</p>
      </div>
    {/if}
  </section>

  <section class="panel narrow">
    <h2>Настройки мастера</h2>
    <p class="muted small">
      Значения хранятся в config/master.json и применяются при создании вселенной.
    </p>

    <div class="grid-3">
      <label>
        <span>Seed</span>
        <input type="number" bind:value={master.seed} disabled={busy || savingMaster} />
      </label>
      <label>
        <span>Рас</span>
        <input
          type="number"
          min="1"
          max="11"
          bind:value={master.races}
          disabled={busy || savingMaster}
        />
      </label>
      <label>
        <span>Планет на расу</span>
        <input
          type="number"
          min="1"
          max="500"
          bind:value={master.planets_per_race}
          disabled={busy || savingMaster}
        />
      </label>
    </div>

    <label>
      <span>Homeworlds (11 чисел через запятую или пробел)</span>
      <input
        bind:value={master.homes}
        placeholder="1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11"
        disabled={busy || savingMaster}
      />
    </label>

    <div class="row">
      <button class="secondary" on:click={saveMaster} disabled={busy || savingMaster}>
        {savingMaster ? 'Сохраняем…' : 'Сохранить настройки мастера'}
      </button>
      {#if masterLoaded}
        <span class="muted small">загружено из config/master.json</span>
      {/if}
    </div>
  </section>
</div>

<style>
  .master-layout {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px;
    align-items: start;
  }

  @media (max-width: 900px) {
    .master-layout {
      grid-template-columns: 1fr;
    }
  }

  .accent-path {
    color: var(--accent);
    font-weight: 600;
  }

  .path-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    min-width: 0;
  }

  .games-path {
    min-width: 0;
    overflow-wrap: anywhere;
  }

  .path-row input {
    flex: 1 1 180px;
    min-width: 0;
  }

  .map-choice {
    display: flex;
    gap: 12px;
    align-items: flex-start;
    min-width: 0;
  }

  .map-preview {
    flex: 0 0 auto;
    width: 150px;
    height: 150px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: #000;
  }

  svg.map-preview {
    display: block;
  }

  svg.map-preview circle.planet {
    fill: rgba(140, 154, 184, 0.9);
  }

  svg.map-preview circle.home {
    fill: var(--warning);
  }

  .map-preview.placeholder {
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--muted);
    font-size: 22px;
  }

  .map-preview.placeholder.error {
    color: var(--danger);
  }

  .map-meta {
    min-width: 0;
  }

  .map-meta p {
    margin: 0 0 6px;
  }

  .map-path {
    overflow-wrap: anywhere;
  }

  .shiplist-info {
    margin: -4px 0 8px;
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: rgba(18, 26, 48, 0.5);
  }

  .shiplist-info p {
    margin: 0 0 6px;
  }

  .shiplist-info p:last-child {
    margin-bottom: 0;
  }

  .shiplist-title {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 6px;
    align-items: baseline;
  }

  .shiplist-warnings ul {
    margin: 0;
    padding-left: 18px;
  }

  .shiplist-warnings li {
    margin: 2px 0;
  }
</style>
