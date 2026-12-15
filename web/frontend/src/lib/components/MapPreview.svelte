<script>
  export let points = [];
  // homes: индексы в points (homes.lst) или сами точки [x, y].
  export let homes = [];
  // ring: радиус кольца в ly; null/undefined/0 — кольцо не рисуем.
  export let ring = null;
  // overlays: геометрия зрителя от бэкенда (окружности кластеров/доменов/
  // волн/конгестий и сегменты сот). Поле может отсутствовать в старом ответе.
  export let overlays = [];
  export let height = 220;

  const FIELD_MIN = 1000;
  const FIELD_MAX = 3000;
  const FIELD_SPAN = FIELD_MAX - FIELD_MIN;

  $: minX = FIELD_MIN;
  $: minY = FIELD_MIN;
  $: span = FIELD_SPAN;
  $: center = minX + span / 2;
  $: radius = Math.max(3, Math.round(span / 260));
  $: homeRadius = Math.max(radius + 3, Math.round(radius * 1.7));
  $: ringRadius = Number(ring);
  $: showRing =
    ring !== null &&
    ring !== undefined &&
    ring !== '' &&
    Number.isFinite(ringRadius) &&
    ringRadius > 0;
  $: overlayList = Array.isArray(overlays) ? overlays : [];
  $: homePoints = (homes || [])
    .map((home) => {
      if (Array.isArray(home)) return home;
      if (typeof home === 'number') return points && points[home] ? points[home] : null;
      return null;
    })
    .filter((home) => home && home.length >= 2);

  // Карта в игре живёт в системе Y-вверх (Y=1000 низ, Y=3000 верх), а SVG
  // рисует Y вниз. Зеркалим Y внутри viewBox [1000..3000]: y_svg = 4000 − y.
  function flipY(value) {
    return FIELD_MIN + FIELD_MAX - Number(value);
  }
</script>

<div class="map-preview" style={`min-height:${height}px`}>
  {#if points && points.length}
    <svg viewBox={`${minX} ${minY} ${span} ${span}`} preserveAspectRatio="xMidYMid meet">
      <rect x={minX} y={minY} width={span} height={span} class="map-bg" />
      {#if showRing}
        <circle cx={center} cy={flipY(center)} r={ringRadius} class="map-ring" />
      {/if}
      {#each overlayList as overlay, index (index)}
        {#if overlay.kind === 'circle'}
          <circle
            cx={overlay.x}
            cy={flipY(overlay.y)}
            r={overlay.r}
            class="map-overlay"
            class:cluster={overlay.role === 'cluster'}
            class:domain={overlay.role === 'domain'}
            class:ripple={overlay.role === 'ripple'}
            class:congestion={overlay.role === 'congestion'}
            class:dashed={overlay.style === 'dashed'}
          />
        {:else if overlay.kind === 'segment'}
          <line
            x1={overlay.x1}
            y1={flipY(overlay.y1)}
            x2={overlay.x2}
            y2={flipY(overlay.y2)}
            class="map-overlay map-segment"
            class:honeycomb={overlay.role === 'honeycomb'}
          />
        {/if}
      {/each}
      {#each points as point, index (index)}
        <circle cx={point[0]} cy={flipY(point[1])} r={radius} class="map-dot" />
      {/each}
      {#each homePoints as point, index (index)}
        <circle cx={point[0]} cy={flipY(point[1])} r={homeRadius} class="map-home" />
      {/each}
    </svg>
  {:else}
    <span class="muted small">Нет точек для превью</span>
  {/if}
</div>

<style>
  .map-ring {
    fill: none;
    stroke: rgba(140, 154, 184, 0.6);
    stroke-width: 6;
    stroke-dasharray: 18 14;
  }

  .map-home {
    fill: var(--warning);
    stroke: #0b1020;
    stroke-width: 3;
  }

  .map-overlay {
    fill: none;
    stroke: rgba(140, 154, 184, 0.55);
    /* При viewBox 2000 толщина в SVG-единицах иначе почти не видна на экране. */
    stroke-width: 6;
  }

  .map-overlay.dashed {
    stroke-dasharray: 14 10;
  }

  .map-overlay.cluster {
    stroke: #7aa2ff;
  }

  .map-overlay.domain {
    stroke: #b48cff;
  }

  .map-overlay.ripple {
    stroke: #4fd1c5;
  }

  .map-overlay.congestion {
    stroke: #ff9f6e;
  }

  .map-overlay.map-segment {
    stroke-width: 5;
  }

  .map-overlay.honeycomb {
    stroke: rgba(140, 154, 184, 0.9);
    /* Сот много (сотни рёбер) — приглушаем, но не тоньше 5. */
    opacity: 0.5;
  }
</style>
