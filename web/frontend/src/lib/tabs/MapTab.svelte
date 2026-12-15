<script>
  import { onMount, onDestroy } from 'svelte';
  import { api } from '../api.js';
  import MapPreview from '../components/MapPreview.svelte';

  // Резервный список, чтобы форма оставалась рабочей, пока GET /api/map/types
  // ещё не реализован на бэкенде. Когда эндпоинт отвечает, каталог с
  // advanced-описаниями приходит с сервера.
  const FALLBACK_TYPES = [
    { value: 1, name_en: 'Random', name_ru: 'Случайная', advanced: [] },
    { value: 2, name_en: 'Spiral', name_ru: 'Спиральная', advanced: [] },
    { value: 3, name_en: 'Circle', name_ru: 'Круг', advanced: [] },
    { value: 4, name_en: 'Star clusters', name_ru: 'Звёздные скопления', advanced: [] },
    { value: 5, name_en: 'Artificial', name_ru: 'Искусственная', advanced: [] },
    { value: 6, name_en: 'Branch', name_ru: 'Ветви', advanced: [] },
    { value: 7, name_en: 'Domains', name_ru: 'Домены', advanced: [] },
    { value: 8, name_en: 'Cirrus', name_ru: 'Перистые облака', advanced: [] },
    { value: 9, name_en: 'Ripples', name_ru: 'Волны', advanced: [] },
    { value: 10, name_en: 'Honeycomb', name_ru: 'Соты', advanced: [] },
    { value: 11, name_en: 'Round dance', name_ru: 'Хоровод', advanced: [] },
  ];

  let workspace = null;
  let games = [];
  let busy = false;
  let message = '';
  let messageKind = 'info';
  let preview = null;
  let generated = null;

  let types = [];
  let advancedValues = {};

  // Автопревью (FR-017): дебаунс, чтобы ввод числа не спамил API.
  let typesReady = false;
  let previewBusy = false;
  let previewTimer = null;
  let previewSeq = 0;
  let lastPreviewKey = null;

  let form = {
    universe_type: 1,
    ring_size: 800,
    players: 11,
    seed: 1,
    adjust_checksum: true,
    mix_numbers: false,
    name: '',
    parent: '',
  };

  let showRing = false;
  let applyTo = '';
  let applyConfirm = false;

  $: activeType = types.find((type) => type.value === Number(form.universe_type));
  $: advancedFields = activeType?.advanced || [];

  // Ключ всех параметров, влияющих на превью. Поля перечислены явно:
  // Svelte не заглядывает внутрь params(), поэтому зависимости должны
  // быть видны прямо в реактивном выражении.
  $: previewKey = JSON.stringify([
    form.universe_type,
    form.ring_size,
    form.players,
    form.seed,
    form.adjust_checksum,
    form.mix_numbers,
    advancedFields.map((field) => [field.name, advancedValues[field.name]]),
  ]);
  $: if (typesReady) schedulePreview(previewKey);
  // Имя для «Применить к игре»: последняя сгенерированная карта важнее поля.
  $: applyName = generated?.name || form.name.trim();

  function notify(text, kind = 'info') {
    message = text;
    messageKind = kind;
    if (kind !== 'error') {
      setTimeout(() => {
        if (message === text) message = '';
      }, 8000);
    }
  }

  function typeDefaults(type) {
    const values = {};
    for (const field of type?.advanced || []) values[field.name] = field.default;
    return values;
  }

  function typeName(value) {
    const type = types.find((item) => item.value === Number(value));
    if (type) return type.name_ru;
    return value === null || value === undefined ? 'XYPlan' : `тип ${value}`;
  }

  function onTypeChange(event) {
    const value = Number(event.currentTarget.value);
    const type = types.find((item) => item.value === value);
    advancedValues = typeDefaults(type);
    generated = null;
  }

  function advancedPayload() {
    const payload = {};
    for (const field of advancedFields) {
      const raw = advancedValues[field.name];
      const value = raw === undefined ? field.default : raw;
      if (field.kind === 'bool') {
        payload[field.name] = Boolean(value);
      } else if (field.kind === 'text') {
        // Текстовые опции (например, надпись Artificial) отправляются строкой.
        payload[field.name] =
          value === undefined || value === null ? String(field.default ?? '') : String(value);
      } else {
        const numeric = Number(value);
        payload[field.name] =
          value === '' || value === null || Number.isNaN(numeric) ? field.default : numeric;
      }
    }
    return payload;
  }

  function params() {
    return {
      universe_type: Number(form.universe_type),
      ring_size: Number(form.ring_size),
      players: Number(form.players),
      seed: Number(form.seed),
      adjust_checksum: Boolean(form.adjust_checksum),
      mix_numbers: Boolean(form.mix_numbers),
      advanced: advancedPayload(),
    };
  }

  async function loadTypes() {
    try {
      const catalog = await api.mapTypes();
      types = Array.isArray(catalog) && catalog.length ? catalog : FALLBACK_TYPES;
    } catch (error) {
      types = FALLBACK_TYPES;
      notify(`Типы вселенных не загрузились: ${error.message}`, 'error');
    }
    if (!types.some((type) => type.value === Number(form.universe_type))) {
      form.universe_type = types[0].value;
    }
    advancedValues = typeDefaults(
      types.find((type) => type.value === Number(form.universe_type))
    );
    // Каталог загружен: можно один раз посчитать превью с его дефолтами.
    typesReady = true;
  }

  async function loadAll() {
    try {
      workspace = await api.getWorkspace();
      // parent больше не редактируется в UI, но нужен для вызовов API.
      form.parent = workspace.maps_root || workspace.games_root || '';
      games = await api.listGames();
    } catch (error) {
      notify(error.message, 'error');
    }
  }

  function schedulePreview(key, delay = 350) {
    if (key === lastPreviewKey) return;
    lastPreviewKey = key;
    if (previewTimer) clearTimeout(previewTimer);
    previewTimer = setTimeout(() => {
      previewTimer = null;
      doPreview();
    }, delay);
  }

  async function doPreview() {
    const seq = ++previewSeq;
    previewBusy = true;
    try {
      const result = await api.previewMap(params());
      if (seq !== previewSeq) return; // пришёл устаревший ответ
      preview = result;
    } catch (error) {
      if (seq !== previewSeq) return;
      notify(error.message, 'error');
    } finally {
      if (seq === previewSeq) previewBusy = false;
    }
  }

  async function doGenerate() {
    busy = true;
    generated = null;
    try {
      const payload = {
        ...params(),
        parent: form.parent.trim() || null,
        force: false,
      };
      const name = form.name.trim();
      if (name) payload.name = name;
      generated = await api.generateMap(payload);
      notify(`Карта сохранена: ${generated.path || generated.name}.`, 'success');
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  async function applyMap() {
    if (!applyName) {
      notify('Сначала сгенерируйте карту или укажите имя карты.', 'error');
      return;
    }
    if (!applyTo) {
      notify('Выберите игру.', 'error');
      return;
    }
    if (!applyConfirm) {
      notify('Подтвердите изменение карты существующей игры.', 'error');
      return;
    }
    busy = true;
    try {
      const result = await api.applyMap({
        map: applyName,
        parent: form.parent.trim() || null,
        game: applyTo,
        confirm: true,
        universe_type: Number(form.universe_type),
      });
      notify(`Карта «${result.map || applyName}» применена к игре «${applyTo}».`, 'success');
      applyConfirm = false;
      await loadAll();
    } catch (error) {
      notify(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  onMount(() => {
    loadAll();
    loadTypes();
  });

  onDestroy(() => {
    if (previewTimer) clearTimeout(previewTimer);
  });
</script>

{#if message}
  <div class="alert {messageKind}">{message}</div>
{/if}

<header class="page-header">
  <div>
    <h1>Map Generator</h1>
    <p class="muted small">
      11 типов вселенных XYPlan: 500 планет в поле 1000..3000, родные миры
      расставляются по закону типа.
    </p>
  </div>
</header>

<div class="map-layout">
  <section class="panel">
    <h2>Параметры</h2>
    <div class="grid-2">
      <label>
        <span>Тип вселенной</span>
        <select bind:value={form.universe_type} on:change={onTypeChange} disabled={busy}>
          {#each types as type (type.value)}
            <option value={type.value}>{type.value}. {type.name_ru} ({type.name_en})</option>
          {/each}
        </select>
      </label>
      <label>
        <span>Seed</span>
        <input type="number" bind:value={form.seed} disabled={busy} />
      </label>
      <label>
        <span>Ring size (radius), ly</span>
        <input type="number" min="1" bind:value={form.ring_size} disabled={busy} />
      </label>
      <label>
        <span>Players quantity</span>
        <input type="number" min="1" max="11" bind:value={form.players} disabled={busy} />
      </label>
    </div>

    <div class="row" style="margin-top:14px">
      <label class="inline checkbox">
        <input type="checkbox" bind:checked={form.adjust_checksum} disabled={busy} />
        <span>Adjust checksum</span>
      </label>
      <label class="inline checkbox">
        <input type="checkbox" bind:checked={form.mix_numbers} disabled={busy} />
        <span>Mix up the numbers</span>
      </label>
    </div>

    <h2 style="margin-top:22px">
      Advanced-опции{activeType ? `: ${activeType.name_ru}` : ''}
    </h2>
    {#if advancedFields.length}
      <div class="grid-2">
        {#each advancedFields as field (field.name)}
          {#if field.kind === 'bool'}
            <label class="inline checkbox">
              <input
                type="checkbox"
                bind:checked={advancedValues[field.name]}
                disabled={busy}
              />
              <span>{field.label_ru || field.label_en || field.name}</span>
            </label>
          {:else if field.kind === 'text'}
            <label>
              <span>{field.label_ru || field.label_en || field.name}</span>
              <input
                type="text"
                bind:value={advancedValues[field.name]}
                placeholder={typeof field.default === 'string' ? field.default : undefined}
                disabled={busy}
              />
            </label>
          {:else}
            <label>
              <span>{field.label_ru || field.label_en || field.name}</span>
              <input
                type="number"
                min={field.minimum ?? undefined}
                max={field.maximum ?? undefined}
                step={field.kind === 'int' ? 1 : 'any'}
                bind:value={advancedValues[field.name]}
                disabled={busy}
              />
            </label>
          {/if}
        {/each}
      </div>
    {:else}
      <p class="muted small">У этого типа нет дополнительных опций.</p>
    {/if}

    <h2 style="margin-top:22px">Сохранение</h2>
    <div class="grid-2">
      <label>
        <span>Имя карты (необязательно)</span>
        <input
          bind:value={form.name}
          placeholder="авто: xyplan_NNN"
          maxlength="64"
          disabled={busy}
        />
      </label>
    </div>
    <p class="muted small" style="margin-top:8px">
      Карта сохранится в подпапку выбранного типа (например, …/Spiral).
      Файлы: &lt;имя&gt;.dat, &lt;имя&gt;.png, &lt;имя&gt;.homes.lst, &lt;имя&gt;.json.
      Если имя не задано, оно будет сгенерировано как xyplan_NNN.
    </p>
    <div class="row" style="margin-top:12px">
      <button class="primary" on:click={doGenerate} disabled={busy}>Сгенерировать карту</button>
    </div>

    <h2 style="margin-top:22px">Применить к игре</h2>
    <p class="muted small">
      Изменение карты существующей игры требует подтверждения. Уже сыгранные ходы
      могут стать несогласованными — сделайте бэкап на вкладке Host.
    </p>
    <div class="grid-2">
      <label>
        <span>Игра</span>
        <select bind:value={applyTo} disabled={busy}>
          <option value="">— выберите —</option>
          {#each games as game}
            <option value={game.name}>{game.name} (ход {game.turn})</option>
          {/each}
        </select>
      </label>
      <label class="inline checkbox">
        <input type="checkbox" bind:checked={applyConfirm} disabled={busy} />
        <span>Подтверждаю изменение</span>
      </label>
    </div>
    <div class="row" style="margin-top:12px">
      <button class="danger" on:click={applyMap} disabled={busy || !applyName}>Применить</button>
    </div>
    {#if generated}
      <p class="muted small" style="margin-top:8px">
        Будет применена последняя сохранённая карта: <strong>{generated.name}</strong>.
      </p>
    {:else if applyName}
      <p class="muted small" style="margin-top:8px">
        Будет применена карта: <strong>{applyName}</strong>.
      </p>
    {:else}
      <p class="muted small" style="margin-top:8px">
        Сначала сгенерируйте карту или укажите имя карты в разделе «Сохранение».
      </p>
    {/if}
  </section>

  <section class="panel">
    <div class="panel-head">
      <h2>Предпросмотр</h2>
      <span class="muted small">
        {#if previewBusy}
          обновление…
        {:else if preview}
          ΣX {preview.sum_x} · ΣY {preview.sum_y} · {preview.checksum_mode}
        {/if}
      </span>
    </div>

    <label class="inline checkbox" style="margin-bottom:12px">
      <input type="checkbox" bind:checked={showRing} disabled={busy} />
      <span>Показать кольцо/домены</span>
    </label>

    {#if preview}
      <MapPreview
        points={preview.visible}
        homes={preview.home_points || preview.homes}
        overlays={showRing ? (preview.overlays || []) : []}
        ring={showRing ? Number(form.ring_size) : null}
        height={420}
      />
      <p class="muted small" style="margin-top:10px">
        Планет {preview.count} · ΣX {preview.sum_x} · ΣY {preview.sum_y} · тип:
        {typeName(preview.universe_type)}.
      </p>
      <div class="map-legend small">
        <span><i class="swatch planet"></i> планеты</span>
        <span><i class="swatch home"></i> родные миры</span>
        <span><i class="swatch ring"></i> кольцо/домены</span>
      </div>
      {#if showRing}
        <p class="muted small">
          Кольцо радиуса {form.ring_size} ly; пунктирные окружности и соты —
          границы кластеров, доменов, волн и конгестий.
        </p>
      {/if}
    {:else}
      <p class="muted small">
        Предпросмотр появится автоматически после загрузки параметров.
      </p>
    {/if}

    {#if generated}
      <div class="result-box">
        <p>
          <strong>{generated.name}</strong> · {generated.count ?? '—'} планет ·
          {typeName(generated.universe_type)}
        </p>
        {#if generated.path}
          <p class="muted small">{generated.path}</p>
        {/if}
        <p class="muted small">
          ΣX {generated.sum_x} · ΣY {generated.sum_y} · режим {generated.checksum_mode}
        </p>
      </div>
    {/if}
  </section>
</div>

<style>
  .map-legend {
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    margin-top: 8px;
    color: var(--muted);
  }

  .map-legend span {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }

  .map-legend .swatch {
    display: inline-block;
    width: 10px;
    height: 10px;
    border-radius: 50%;
  }

  .map-legend .swatch.planet {
    background: var(--accent);
  }

  .map-legend .swatch.home {
    background: var(--warning);
  }

  .map-legend .swatch.ring {
    width: 12px;
    height: 12px;
    background: transparent;
    border: 1px dashed rgba(140, 154, 184, 0.9);
  }
</style>
