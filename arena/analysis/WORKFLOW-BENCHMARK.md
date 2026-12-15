# Stage 0: тайминги цикла и benchmark pattern extraction

Дата: 2026-12-15. Предварительные замеры на архиве `s6004-t50-self-r1-11-std`
(cycle-04), без новых матчей и без расходов JEV.

## 1. Известные тайминги стадий (cycle-04, summary.json)

| Стадия | Время | Комментарий |
|---|---:|---|
| Матч PHost (50 ходов, 11 рас) | **125.50 с** | 98% — вызовы бота |
| VPA replay | **38.12 с** | можно отключать в итерациях |
| Digest (в run_series) | **5.34 с** | `decisions` → `PATTERNS.digest.md` |
| Анализ LLM/SubQ + патчи | **~19 мин** | от конца матча 21:41 до `pool.jsonl` 22:00:47 / `patterns.md` 22:01:05 (включает ожидание/работу агента и патчи) |

Другие cycle: match 117–132 с, replay 33–39 с, digest 3–6 с — стабильно.

## 2. Воспроизводимый benchmark: `bots/tools/workflow_benchmark.py`

Инструмент меряет три реальных CLI на одном архивном матче. Архив не
меняется: `logs.tar.gz` распаковывается во временный каталог
(`/tmp/opencode`, потом удаляется), в нём находится `decisions/mp`, каждый
этап запускается отдельным процессом `sys.executable -m ...` с
`PYTHONPATH=.`; wall-clock — `time.perf_counter`:

```bash
PYTHONPATH=. .venv/bin/python -m bots.tools.workflow_benchmark \
  --match arena/matches/s6004-t50-self-r1-11-std \
  --out /tmp/opencode/bench/report.json
```

Окружение (2026-12-15): Python 3.12.3, Linux 7.0.0-38-generic x86_64,
`.venv`; матч `s6004-t50-self-r1-11-std` (50 ходов, 11 рас).

| Этап | прогон 1, с | прогон 2, с | Что делает |
|---|---:|---:|---|
| распаковка `logs.tar.gz` | 0.59 | 0.63 | 1353 файла архива |
| `decision_digest decisions --out-dir` | 6.09 | 7.07 | 50 012 решений → 12 digest-файлов |
| `pattern_probes <archive> --json` | 8.29 | 7.34 | 30 проб, 0 ошибок |
| `analyze_decisions decisions --format json` | 1.69 | 2.58 | 3 finding'а |
| **Python pattern extraction** | **16.08** | **16.99** | сумма трёх этапов |
| **total (wall-clock)** | **16.70** | **17.65** | включая распаковку |

Оговорка про кэш: разброс между прогонами ~6% (прогретый файловый кэш,
текущая загрузка машины); холодный кэш медленнее — ранние ручные замеры
(§3) дали 26 с суммарно. Для сравнения версий гонять 2–3 раза подряд и
брать медиану, фиксируя окружение.

Доля в цикле (по `arena/series/cycle-04/summary.json`: матч **125.5 с**,
VPA replay **38.1 с**, digest в серии **5.3 с**): pattern extraction ≈
**13%** времени матча (16.7/125.5), digest ≈ **5%**, сам VPA replay ≈
**30%** матча. Полный цикл с анализом/патчами ~19 мин → Python-группировка
≈ **1.5–2%** календарного времени цикла. Разница digest 5.3 с (в серии) vs
6–7 с (здесь) — прогрев/набор файлов; в отчёте это отдельное поле и не
смешивается.

JSON отчёта: `timings` (по этапам, `pattern_extraction_seconds`,
`total_seconds`), `stages` (точные команды, коды возврата, хвосты ошибок),
`outputs` (счётчики артефактов), `series`/`shares` (если найден summary по
`match_id`; отключается `--no-series`). Коды возврата: 0 — ок, 2 — нет
матча/архива/decisions, 3 — упал этап (отчёт всё равно пишется).

## 3. Прямые замеры Python pattern extraction на s6004 (ранние, вручную)

Логи распакованы в `/tmp/opencode/bench/logs`, замеры wall-clock:

| Команда | Время |
|---|---:|
| `python -m bots.tools.decision_digest decisions --out-dir ...` | **9.97 с** |
| `python -m bots.tools.pattern_probes arena/matches/s6004... --json` | **12.43 с** |
| `python -m bots.tools.analyze_decisions decisions --format json` | **3.54 с** |

(В `run_series` digest занял 5.34 с; воспроизводимый прогон §2 дал digest
6–7 с, probes 7–8 с, analyze 2–3 с. Разница с таблицей выше — прогрев кэша
и загрузка машины: сравнивать можно только одинаковые условия.)

Итого Python pattern extraction/probes на s6004 ≈ **26 с** (10+12+4) при
полном цикле ~15–20 мин → **~2–3% календарного времени цикла**; доминирует
анализ/патчи/панель, а не Python-группировка. Точные доли требуют
инструментирования `run_series`/анализа (тайминги по стадиям в JSON).

## 4. Оценка JEV на тех же объёмах (для Stage 1)

По измеренной latency `typesafe/jev-1.14` через OpenRouter (~0.8 с p50 на
вызов с содержательным контекстом):

| Вариант JEV | Объём s6004 | Время sequential | Оценка стоимости | Вывод |
|---|---:|---:|---:|---|
| per-decision | ~50 800 решений | ~11 часов | ~$10+ (при ~$0.0002/вызов) | вне бюджета $1, неприменимо |
| per-digest-group | ~500–900 групп/раса (тысячи всего) | ~10–30 мин+ | ~$0.1–$1+ | медленнее Python (6–7 с) и дороже |
| per-pattern | 12–20 паттернов | ~10–20 с | ~$0.003–$0.01 | сопоставимо по времени; качество надо проверить |

Вывод предварительно: **JEV не может заменить Python-агрегатор** на уровне
решений/групп; его осмысленное место — оценка/ранжирование уже выделенных
паттернов/правил (Stage 2) и, возможно, семантическая разметка выборки/
спорных групп, но не полный per-decision проход.

## 5. Что добавить в инструменты (следующий шаг Stage 0/1)

- В `run_series`/итерационный скрипт писать в `summary.json`:
  `timing: {match, vpa_replay, digest, probes, analysis, patch, tests, panel}`.
- `bots/tools/workflow_benchmark.py` — **готово** (§2): digest/probes/
  analyze_decisions на одном архиве, JSON-отчёт с таймингами, кодами
  возврата и `series`/`shares`; тесты `tests/test_workflow_benchmark.py`
  (быстрые unit + опциональный `VGAP_BENCH_SLOW=1`).
- Stage 1: тот же датасет — сравнение качества группировки Python vs JEV
  (per-group/per-pattern) + замер стоимости/времени; решение по gate.
