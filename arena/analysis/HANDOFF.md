# Передача дел: VGA Planets Host 0.1 / бот / арена

**Дата:** 2026-12-15  
**Версия проекта:** **0.1** (новая нумерация с 0.1; семантика — `VERSIONING.md`;
прежняя история 2.0 — `Archive.md`/`audit.md`)  
**Состояние:** пре-релиз нового workflow обучения бота. Все тесты ядра зелёные;
последний кандидат `candidate-v6` — рабочий прорыв (MP в пределах шума, dry/parked/
fuel_delivered сильно лучше), но формально §7.4 ещё не все критерии закрыты.

> **Релиз 0.1.0 опубликован (2026-12-15):** приватный репозиторий
> https://github.com/maximpopov76-sys/vgap-host, ветка `main`, тег `v0.1.0`;
> свежий клон проходит 1714 OK (skipped=12). Изменения теперь под git-контролем.  
> **Следующий релиз:** `0.2.0` — интеграция JEV (`arena/analysis/JEV-PLAN.md`,
> `VERSIONING.md`). До пуша `0.1.0` не начинать `cycle-05` и пилот JEV без
> отдельного решения; текущие файлы должны позволять продолжить с нуля.

## Romulus × The Q: RomQ_bot v1, пробы 19_dec_004/005/006 (2026-12-19, актуально)

- **Сделано:** завершено сравнение Romulus × The Q по всем модулям (экономика,
  колонизация, война, движение, дипломатия/разведка/расы); сводка 14 улучшений —
  `arena/analysis/ROMULUS-THEQ-IMPROVEMENTS.md`, журнал —
  `ROMULUS-THEQ-MERGE-LOG.md`. Собран отдельный **RomQ_bot v1**:
  `bots/tournament/romq-native/` (копия Romulus + I-01 `attackShip` вектор/fallback,
  I-02 `aggressive=(ch>0 and warready>=45)`, I-03 поздний тех до 10 с резервом
  150 mc после хода 15), бинарник `build/romq_bot` (sha256 `472a7766…`), коммит
  `d3aed40`; исходный `romulus-native` не менялся (sha256 `8f535447…`).
- **Арена:** `--mp-driver {mp,romulus,romq}`, драйвер `romq`, generic native
  seat, `--save-initial-game`/`--init-from` (коммит `7df0c70`); тесты
  `tests/test_arena_romq.py` 16 OK, `tests/test_arena_*.py` 226 OK, полный набор
  **2694 OK (skipped=14)**, ruff clean.
- **Пробы 1–2 (50 ходов, seed 1001, standard, PHost 4.1h):**
  - `19_dec_004_50t_romulus5_romq6_std`: Romulus `[1,3,6,7,9]` vs RomQ
    `[2,4,5,8,10,11]`; официальный счёт 8579 vs 10665.
  - `19_dec_005_50t_romq5_romulus6_mirror_std`: RomQ `[1,3,6,7,9]` vs Romulus
    `[2,4,5,8,10,11]`; старт из снимка пробы 1 (`--init-from`), RST хода 1 всех
    11 рас совпадают побайтово; счёт 8017 vs 11194.
  - По одинаковым наборам рас: X `[1,3,6,7,9]` Romulus 8579 → RomQ 8017
    (**−562, −6,6 %**); Y `[2,4,5,8,10,11]` Romulus 11194 → RomQ 10665
    (**−529, −4,7 %**); Σ 19773 → 18682 (**−1091, −5,5 %**).
  - В пробах сыграны все 11 рас: раса 5, не указанная в задании (5+5 рас),
    по правилу арены досталась RomQ (набор Y); сравнение — по одинаковым наборам.
- **Разбор:** в обоих наборах RomQ теряет −2 базы (−240) и много боевых
  кораблей (−280 на X, −340 на Y); на Y +6 планет (+60) не компенсируют.
  Tech H выше (10,00 vs 8,40 на X; 9,83 vs 8,67 на Y), суммарный tech больше.
  A/B (фиксированный seed): base 8668/11155; только I-01 8668/10905; только I-02
  8668/11035; только I-03 8017/10665 = v1; autobase (вне репо) 8018/10324 —
  отклонён. **I-03 полностью объясняет результат v1; I-01/I-02 — исправления,
  но вклада в счёт 50t не дали.** Вывод по 50t: **v1 не усилил Romulus** на
  этой seed-паре; кандидат для v2 — откатить/переработать I-03, сохранив
  I-01/I-02 (но см. решение пользователя ниже).
- **Проба 3 (100 ходов, seed 1001, вариант B):**
  `19_dec_006_100t_romq4_romulus4_mp3_std` — mpBot `[3,4,5]` **5035**
  (1678,3/раса), RomQ `[2,8,10,11]` **15205** (3801,3/раса), Romulus
  `[1,6,7,9]` **15312** (3828,0/раса). RomQ vs Romulus: **−107 (−0,7 %)** —
  почти паритет на 100 ходах; у RomQ больше планет/баз/добычи/населения
  (38,0/26,8/374k/1,98M vs 36,2/25,8/308k/1,71M), но меньше кораблей
  (35,0 vs 49,0; боевых 15,5 vs 32,5), фабрик (3556 vs 4526), шахт (4535 vs
  5824) и кредитов (95,5k vs 161,1k); Tech H 10 у обоих. mpBot существенно
  ниже обоих нативных. 117 warnings `Yellow Alert` — штатно для mpBot-рас
  3,4,5, ошибок нет; VPA replay 86,8 с без ошибок.
  - Сходимость mpBot (300 рас-ходов): `command_convergence` 99,72 %
    (89 320/89 567), `obligation_coverage` 98,0 % (1566/1598), orphan 247,
    unmet 32; `mission 1 explore` 61,7 %, стабильность миссии 69,4 %,
    dry 12,5 %. У RomQ/Romulus: top-миссия `5 sensor` 59,1 %/56,0 %,
    top3 94,4 %/91,7 %, стабильность 94,0 %/91,7 %, тех +уровней 1162/672,
    intercept 87/38, primary_enemy 530/654.
- **Артефакты и VPA:** полный отчёт — `arena/analysis/19_dec_ROMQ_PROBES.md`.
  В архивах 004/005/006: `probe_metrics.json`, `PROBE-REPORT.md`,
  `pattern_probes.json`, `action_analysis.json`, `ACTION-ANALYSIS.md`,
  `probe_timings.json`, `vpa/VPA1.DB` (единая объединённая база: 50/100 ходов
  × 11 рас, ORDR 58 032/57 424/225 731 приказ, VPA replay без ошибок; данные
  клиента и финальные RST; VPA-бинарник не кладётся; в 006 также `reports/`
  digest/story для mpBot-рас 3,4,5). JSONL-решений у нативных Romulus/RomQ
  нет, поэтому `command_convergence`/`obligation_coverage`/orphan/unmet для
  них `n/a`; анализ действий сделан по TRN/ORDR + RST.
- **Решения пользователя (2026-12-19):**
  1. проба 3 — **вариант B** (Romulus `1,6,7,9`, RomQ `2,8,10,11`, mpBot
     `3,4,5`), проведена;
  2. **v2 пока не делать** («текущего достаточно»); RomQ_bot v1 оставить как
     есть, кандидаты I-04..I-14 — на будущее;
  3. расу 5 в пробах 1–2 **оставить как есть** (все 11 рас, раса 5 у RomQ).
- **VPA-просмотрщик архивов:** при запуске из вкладки «Тесты» VPA
  останавливался на `New RST file(s) found! Unpack (y/n)?` и затем
  `Enter the Fed password:`. Причина не в логике The Q: архивные
  `PLAYERx.RST` имели исходную метку хода (не совпадающую с `GENx.DAT` после
  патча повторяющихся секунд при replay) и пустой пароль (GEN — `NOPASSWORD`).
  Исправлено: `archive_vpa_client` готовит RST (метка = GEN, пароль
  `NOPASSWORD`); `scripts/open_arena_vpa.sh` перед запуском VPA готовит
  RAM-копию через `bots/tools/vpa_prepare.py` (старые архивы тоже открываются);
  тесты — см. `ROMULUS-THEQ-MERGE-LOG.md` (раздел «VPA-просмотрщик архивов»).
- **Патч VPA-Linux:** сам клиент `VPA/VPA` пропатчен, чтобы пустой/пробельный
  пароль считался `NOPASSWORD` (без `Enter the ... password:` и
  `password-protected`): `VPA/VPAINIT.PAS` в `CheckDataFiles`/`CheckPassword`;
  исходник `scripts/patches/vpa-linux-3.67.6-blank-password.patch`, описание и
  проверка — `arena/analysis/VPA-PASSWORD-PATCH.md`. Оригинал сохранён как
  `VPA/VPA.3.67.6.orig` (откат — копированием). VPA/ в git не коммитится.
- `making_a_choice.md` (интервью, готовность 61 %) не менялся.

## Веб-«Тесты»: расширенные метрики и запуск VPA по расам (2026-12-19)

- **Сделано (субагент, коммит см. `git log`):**
  - `GET /api/viewer/database?path=...&race=...` (`web/backend/app.py`) —
    детали последнего хода `VPA*.DB`: по всем 11 расам score/планеты/колонии/
    базы/корабли/военные/фрахтовщики/фабрики/шахты/defense/base_defense/
    supplies+кредиты (планеты + корабли)/колонисты/нативы/население/техи
    E-H-W-T, добыча N/T/D/M (топливо/тритан/дуран/молибден) и остатки в
    грунте, итоги; список кораблей выбранной расы с корпусом, двигателем,
    вооружением (военные = `warship`; гражданские = freighter + alchemy +
    refinery). Актуальные PLAN/SHIP фильтруются по `owner=race`,
    `when=last_turn.number` (stale-записи VPA DB не считаются).
  - `TestsTab.svelte` + `api.js`: после «Просмотр» — сводка по выбранной расе
    (добыто, supplies/кредиты всего), широкая таблица всех метрик, списки
    «Военные корабли» / «Гражданские корабли»; в таблице «Доступные VPA*.DB»
    вместо одной кнопки — 11 кнопок `1..11`. Смена расы перезагружает детали.
  - `scripts/open_arena_vpa.sh`: fallback для merged DB — если
    `VPA<race>.DB` нет, но есть `VPA1.DB`, в RAM-view создаётся
    `VPA<race>.DB` из `VPA1.DB` (источник не меняется), затем `vpa <race>
    <view>`; существующий per-race DB предпочитается.
  - Тесты `tests/test_web_viewer.py` (endpoint, stale-фильтр, валидация,
    launcher fallback/prefers/missing, dry-run race 5); полный набор
    **2707 OK (skipped=14)**, `npm run build` OK (`web/frontend/dist`
    пересобран, не tracked). Проверено API на 006 race 5: 25 планет, 12 баз,
    37 кораблей (6 военных + 1 Merlin + 30 фрахтовщиков), добыто
    N/T/D/M = 61 992/55 326/73 564/73 358, supplies 165 923, кредиты 167 444.
- **Примечание:** значения в веб-панели берутся из последнего хода VPA DB;
  в рассказе `19_dec_006_RACE5_STORY.md` — из RST T100 (возможны небольшие
  расхождения на единицы–сотни из-за replay/DB).

## 1. Что сделано (2026-12-15)

### Новый измерительный и управляющий workflow бота
- **TaskLedger / ShipIntent**: `vgap_bot/task_ledger.py` + `Decision.task`
  (`decisions.py`), проводка в `military.py` и `player.py`.
  - Режимы: `off` (default) / `shadow` / `enforce`; env `VGAP_INTENT_MODE`,
    CLI `python -m vgap_bot play ... --intent-mode ...` (`bots/INTENT-MODES.md`).
  - `off`/`shadow` не меняют команды; `enforce` включает узкий набор правил
    (I1 dedupe/owner-priority, I2 identity, pair-detection/atomic, mutation/
    downgrade accept; I3/I4/I6 — телеметрия/report-only по итогам v5).
  - `task_record` содержит mission/target/waypoint/pair_role/pair_strikes/
    pending_split/pair_grace/last_pair_event/deadline/fuel_budget.
- **Plan B (топливная логика, core, работает во всех режимах):**
  - `planet_can_refuel(waive_reserve=True)` для танкеров/one-way;
  - `_tanker_delivery_plan` при отсутствии home-источника уходит в one-way
    вместо отказа (tanker «топливный утёс» побеждён);
  - `_resolve_stall` — только загрузки на своей планете-источнике;
  - `_enforce_fuel_budget` — report-only; `_finalize_tasks` не продлевает
    deadline; garrison hold — только конечный deadline на своей планете;
  - pair continuity/стабильный `pair_id` (`P{min}-{max}`, tow `P0-{min}-{max}`);
  - `_balanced_fuel_halves` в `_merge_planet_cargo` различает ship-to-ship
    пару и планетную загрузку (0x19/0x0B), защита от materialized.
- **Инструменты измерения (готовы, версии/тесты):**
  - `bots/tools/pattern_probes.py` — 30 проб по архивам; реестр
    `arena/analysis/patterns.json`; контракт `arena/analysis/MEASUREMENT.md`.
  - `bots/arena/run_panel.py` — фиксированная панель baseline/candidate
    (self-play 11 рас, 50 ходов, `--no-vpa-replay`, защита от смешивания версий).
  - `bots/tools/bot_replay.py` — детерминированный replay/diff/golden;
    `bots/REPLAY.md`, `arena/golden/README.md`; golden
    `arena/golden/s6004-r9-t43-50` обновлён под Plan B (T7, 2026-12-15).
  - `bot_version` (sha256 дерева `vgap_bot/`) пишется в `match.json`;
    `intent_mode` в `panel.json`/`match.json` пока не пишется (пробел инструментов).
- **Проектная документация:** `arena/analysis/TASK-LEDGER-SPEC.md` (ТЗ
  инкремента), `CANDIDATE-REPORT*.md` (v1–v6), `GITHUB-RELEASE.md`,
  `JEV-PLAN.md`, `VERSIONING.md`.

### Арена / панели
- Серия `cycle-10x50` (`arena/analysis/cycle-10x50/TRACKER.md`): сделаны 4/10
  (старый цикл до TaskLedger); серия приостановлена для подготовки workflow.
- Baseline-панель: `arena/analysis/panels/baseline/` (old code, seeds 6001–6003,
  MP 16515, bot_version `4d9f422c…`).
- Панели v1–v5: провалены (host RED/materialized → исправлены; v5 — 0 host
  ошибок, MP −4.19%, но dry/fuel cliff).
- **Панель v6:** `arena/analysis/panels/candidate-v6/`, отчёт
  `arena/analysis/panels/CANDIDATE-REPORT-v6.md`.
  - bot_version `ad7424e59abc…`; `VGAP_INTENT_MODE=enforce`;
  - **host:** 0 Red Alert / Turn ignored / materialized / vanished / Yellow;
  - **MP:** 16515 → 16455 (**−0.36%**): 6001 +365, 6002 −393, 6003 −32;
  - dry_fleet 24.2→17.6%, deep_parked 53→13.3, fuel_delivered 11081→26504 kt,
    write_off 1881→99, useful_mission 59.8→70.4, combat ships +29%;
  - пары: 568→1348, доставлено 382→931 (69%);
  - хуже: handoff_to_hold 3.1→10.8, zero_speed_with_fuel +0.7 п.п.,
    churn 26.57 (>25), tanker_idle_overlap 54.6 (definition/fallback),
    пара P281-492 (1 split), раса 6 −297 при base SD 140;
  - **вердикт:** формально §7.4 не все критерии (pair_split=1, churn, tanker_idle,
    целевые пробы, R6), но по существу — рабочий прорыв; **принято с оговорками
    как рабочий baseline** (решение пользователя 2026-12-15).

### Тесты
- Полный набор перед v6: **1714 OK, 6 skipped** (~25 с).
- После обновления версии 0.1 на 2026-12-15: перепроверить `tests.test_web`
  и полный suite (ожидается то же число, version=0.1).
- Старый тест `test_delivery_without_a_known_return_source_is_refused` заменён
  на `..._goes_one_way` (осознанное Plan B изменение).

## 2. Где что лежит

| Путь | Что это |
|---|---|
| `vgap_bot/` | бот: `military.py`, `economy.py`, `expansion.py`, `player.py`, `task_ledger.py`, `decisions.py`, `strategy.py`, … |
| `vgap_host/`, `web/` | хост PHost, FastAPI + Svelte панель; версия 0.1 |
| `bots/arena/run_panel.py`, `run_series.py`, `run_match.py` | панель/серия/матч |
| `bots/tools/pattern_probes.py`, `bot_replay.py`, `rule_extract.py`, … | пробы, replay, исследование VPA DB |
| `arena/analysis/TASK-LEDGER-SPEC.md` | ТЗ TaskLedger/гейта и приёмки §7.4 |
| `arena/analysis/MEASUREMENT.md`, `patterns.json` | контракт проб и реестр паттернов |
| `arena/analysis/panels/` | baseline + candidate v1–v6 + отчёты |
| `arena/golden/` | golden-сценарий replay (обновлён под Plan B) |
| `arena/matches/`, `arena/analysis/panels/*/matches/` | архивы (в git НЕ коммитить) |
| `arena/analysis/HANDOFF.md`, `GITHUB-RELEASE.md`, `JEV-PLAN.md`, `VERSIONING.md`, `WORKFLOW-BENCHMARK.md`, `STRATEGY-KNOWLEDGE-BASE.md`, `jev/` | контекст, релиз, JEV, версионность, бенчмарк, база знаний |
| `bots/STRATEGY-EARLY-GAME.md` | экспертные правила пользователя (стратегия) |
| `specs/phost-docs/` | формулы PHost 4.1h — источник истины |
| `.opencode/resilience/` | личная телеметрия/сессии OpenCode — в git НЕ коммитить |
| `VPA/` | локальный VPA-Linux; проприетарные файлы в git НЕ коммитить |

## 3. Проверка и команды

```bash
# полный набор тестов
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q

# пробы по архиву
PYTHONPATH=. .venv/bin/python -m bots.tools.pattern_probes arena/matches/<id> --json

# replay golden / сравнение
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay --check arena/golden/s6004-r9-t43-50

# панель (новая out-директория; режим enforce через env!)
VGAP_INTENT_MODE=enforce PYTHONPATH=. .venv/bin/python -m bots.arena.run_panel \
  --seeds 6001,6002,6003 --turns 50 --label candidate-v7 \
  --out arena/analysis/panels/candidate-v7 \
  --baseline arena/analysis/panels/baseline

# веб-сборка
(cd web/frontend && npm run build)
```

## 4. Правила и грабли (не забыть)

- Архивы immutable: VPA запускать только на RAM-копии; VPA не принимает путь
  длиннее 66 символов и молча выходит с 0.
- `0x09` между кораблями одного игрока PHost отвергает; передача топлива —
  два согласованных абсолютных `0x0B` + корректный `0x19` (поверхность после
  загрузки; иначе materialized/vanished и Red Alert).
- Цена теха: переход `N -> N+1` = `N * BaseTechCost`.
- Бот вызывается отдельным процессом каждый ход: не править `vgap_bot/` во
  время матча; один агент на файл; не запускать матч во время правок.
- `off` и `shadow` не должны менять команды; `enforce` проверять на панели
  и сырых host-логах (warnings в `match.json` неполные — смотреть host-turn*.log).
- `intent_mode` не пишется в `panel.json`; enforce подтверждать по `task`-полям
  в decisions и host-логам.
- Для весов/правил: финальный арбитр — PHost-панель и пробы, не LLM/JEV.
- **Голосовые уведомления обязательны** (`AGENTS.md`, `PROCESS.md` §9) (`say --cue question/done/agent/agent-done/attention/error`, см. `PROCESS.md` §9 и `AGENTS.md`): вызывать shell-команду `say`, а не только писать в чат.
- Не коммитить проприетарные файлы VPA (`PLANETS.EXE`, `RESOURCE.PLN`,
  `REG.KEY`, `VPH35.DLL` и т.п.), ключи, архивы матчей, `.opencode`, `.venv`,
  `games/`, `clients/`, `shiplists/`, `backups/`, логи.

## 5. Что делать дальше (порядок)

1. **GitHub-релиз `0.1.0`:** завершён 2026-12-15 — `origin` настроен, `main` и
   тег `v0.1.0` запушены, свежий клон проверен. Дальнейшие изменения — как обычно:
   ветка/PR или локальные коммиты + тесты перед push.
2. **Релиз `0.2.0` — JEV** (`JEV-PLAN.md`, `JEV-EVAL-PROTOCOL.md`):
   - клиент/харнесс уже добавлены: `bots/research/jev/` (`client.py`,
     `schemas.py`, `evaluate.py`, CLI, 10 тестов) — offline, с кэшем;
   - **доступ:** OpenRouter Decisions API `POST /api/v1/decisions`,
     модель `typesafe/jev-1.14`, ключ из `/home/max/.env`; клиент —
     `bots/research/jev/openrouter.py` (бюджетный лимит $1, лог вызовов),
     пилот — `bots/research/jev/pilot.py`, тесты `tests/test_jev_client.py`,
     `tests/test_jev_openrouter.py` (26 OK);
   - **первый пилот 2026-12-15:** 70 вызовов, расход **$0.00179** из $1;
     accuracy на сыром состоянии: build 22.5% vs majority 60%, tech 10% vs
     majority 43.3%; surrogate Spearman 0.12 / −1.0; p50 0.8с, p95 ~16.8с;
   - **пилот 2 (аудит good/bad с правилами + RST + выжимкой топ-баз):**
     50 примеров (26 bad из pool + 24 случайных good), 4м48с, $0.00987;
     accuracy 76% (majority 52%), precision 75%, recall 80.8%, F1 0.778;
     подробности и вердикт — `arena/analysis/jev/JEV-EVAL-REPORT.md`:
     контекст помогает (рост в 3–7 раз), но пока не превосходит текущий
     SubQ-процесс по качеству; нужен чистый экспертный эталон/порог отказа.
     Суммарно потрачено ~$0.0157 из бюджета $1.
3. **Релиз `0.3.0` — Golden_Games** (`GOLDEN-GAMES-PLAN.md`): вкладка
   архива исторических партий `VPA*.DB` + рейтинг-листы TOP-N; сырые базы
   не коммитить в публичный репозиторий, provenance-манифест и
   privacy/лицензионные ограничения — в плане.
4. **Потом** возобновить арену: `cycle-05` (seed 6005) и остальные точки
   серии, либо новый цикл на v6-коде; обновить baseline-панель на новой
   версии перед сравнением.
5. **Backlog v7/economy:** шахты на топливных колониях и гейт
   `fleet_fuel_scarce` (считать только сухие боевые корпуса? обсудить),
   pair P281-492, handoff_to_hold, churn 26.57, раса 6, `intent_mode` в
   metadata, актуализация `STATUS.md`/`TRACKER.md` под новый цикл.

## 6. Stage 0: бенчмарк и корпус стратегий (2026-12-15)

- Предварительные тайминги: `arena/analysis/WORKFLOW-BENCHMARK.md` (match 125.5с, replay 38.1с, digest 5.3с, Python digest 10с/probes 12.4с/analyze 3.5с; analysis/patches ~19 мин).
- Решение по векторной базе/праву/структуре знаний: `arena/analysis/STRATEGY-KNOWLEDGE-BASE.md` (канон — markdown/JSON правила; корпус и FTS/векторный индекс — локально в `data/`, не в публичном git).
- Корпус источников DOS_F: идёт инвентаризация `arena/analysis/strategy-sources/SOURCE-INVENTORY.md` (VGAPHINT, RACE_*, Shaskov, FIDO_ECH, OTC-отчёты).

- Долгосрочное видение «Джарвис» для игрока (брифинг хода, автоматизация рутины, командный режим, корпус знаний): `arena/analysis/JARVIS-VISION.md`. Не забыть при планировании 0.4+/Golden_Games/ассистента.

- Решение пользователя (2026-12-15): Python остаётся на роли кластеризации/выделения паттернов — JEV проиграл по времени/масштабу; JEV рассматривается только как offline-оценщик паттернов/правил (при доказанной пользе). Векторная БД/корпус знаний — отложено до структурных решений (см. `STRATEGY-KNOWLEDGE-BASE.md`, `JARVIS-VISION.md`).

- Stage 3 seed готов: `arena/analysis/strategy-sources/PLAYBOOK-SCHEMA.md`, `DERIVED-RULES-v0.md`, `playbooks-v0.json` (2 playbook, 40 правил: general early-econ + Federation torp/refit; 65 features, 24 action bindings, 39 probes). Следующий шаг — `vgap_bot/playbook.py` + FeatureProvider/RuleEngine/CLI-валидатор/пробы по спеке.
- Stage 3B готов: `vgap_bot/playbook_features.py` (FeatureProvider v0: 41 вычисляется, 4 из контекста, 6 ролевых/10 без контекста missing) + `vgap_bot/rule_engine.py` (чистый RuleEngine: priority/unless/phase/specificity/merge/state book `for_turns`/`cooldown`, трассировка `emitted_by`, JSON state, CLI). Тесты Stage 3A/B: 91 OK; полный набор 1844 OK (skipped=7), ruff чист. Реальный G1/player1.rst: все 40 правил получают trace; equal-key конфликт `PB-GEN-DEF-001 ↔ PB-GEN-DEF-002` разрешается детерминированно, при `host_is_phost` override снимает конфликт. Дальше — Stage 3C shadow-подключение без изменения приказов. Stage 3A готов: `vgap_bot/playbook.py`, `tests/test_playbook.py` (46 OK), `PLAYBOOK-CODE-AUDIT.md`; validate v0 — 0 ошибок/8 предупреждений, fuzz 500 — 40/40 правил, 0 конфликтов.
- Stage 3C готов: opt-in shadow-режим `PlayerBot(playbook_mode="shadow", playbook_bundle=...)`/CLI `--playbook-mode`/env `VGAP_PLAYBOOK_MODE`; `vgap_bot/playbook_shadow.py`; при off поведение/логи/файлы не меняются, при shadow добавляется один bookkeeping `playbook-shadow` Decision с `bot:playbook:<id>` rule_ref и сводкой fired/unresolved/conflicts, state book `.mp_player-playbook-<race>.json`; ошибки shadow не роняют TRN. Тесты `tests.test_playbook_shadow` 22 OK; полный набор 1866 OK (skipped=7); ruff чист. Дальше: golden fixture + shadow-прогон на архиве/арене и анализ покрытия/конфликтов перед enforce.
- Stage 3D-1 готов: 6 ролевых фич (`fleet_colony/supply_freighter_count`, `fleet_tanker_count`, `role_colony/supply_freighter`, `role_tanker`) классифицируются в `playbook_features.py` (единый `_classify_roles`, `FeatureContext.hull_profile`); на shadow s6004 unresolved упал с 8–12 до 4–7 правил на ход, TRN не изменились; тесты 77 OK (features 30), полный набор 1876 OK. Stage 3D-2 готов: 10 planned-проб реализованы в `bots/tools/pattern_probes.py` (теперь 40 проб, `tests.test_pattern_probes` 92 OK; `minefield_coverage_pct`/`loki_escort_pct` честно `n/a`, остальные считают доступные данные). `c158ef9`: shadow читает `host_is_phost`/`esb` из `pconfig.src` и env/JSON; на s6004 unresolved упал до 1–4 правил на ход (fired 11–15), TRN не изменились. Полный набор после Stage 3D: 1907 OK (skipped=7), ruff чист. Остались `base_idle_turns`, `own_minefield_near_path`, target-фичи контактов без RST. Дальше: golden-фикстура shadow-прогона, анализ перед enforce.
- Stage 3E готов: `bots/tools/playbook_shadow_report.py` (сводка shadow-логов: fired/unresolved/conflicts/policy по ходам/расам, JSON/MD), golden `arena/golden/playbook-shadow-s6004-r1-t1-5/` (раса 1, ходы 1–5, нормализованный expected) + `tests/test_playbook_golden.py` (2 replay + сравнение, ~3 с); `tests.test_playbook_shadow_report tests.test_playbook_golden` 28 OK, полный набор 1935 OK (skipped=7), ruff чист; подробности `arena/analysis/strategy-sources/PLAYBOOK-GOLDEN.md`. Дальше: широкий shadow-прогон (расы/ходы) и анализ правил для кандидатов в enforce.
- Широкий shadow-survey s6004 (все 11 рас, ходы 1–10): 106 shadow-записей, 26/40 правил сработали (2085 срабатываний), 0 shadow-ошибок; unresolved: `base_idle_turns` 106, `target_has_fuel`/`target_is_planet` по 95, `own_minefield_near_path` 9, `planet_has_natives` 4; 30 equal-key конфликтов `PB-GEN-LOG-001 ↔ PB-GEN-LOG-002` на глобальных `logistics.*` при ship-scope (нужен object-aware target или исключение из enforce). Результаты и рекомендации: `arena/analysis/strategy-sources/PLAYBOOK-SHADOW-SURVEY.md`. Перед enforce: спроектировать pre-plan/whitelist-гейт (сейчас shadow запускается после планирования и не влияет на настройки).

- План enforce-гейта: `arena/analysis/strategy-sources/PLAYBOOK-ENFORCE-PLAN.md` (pre-plan RuleEngine, whitelist policy targets → настройки, opt-in mode=enforce, object-scoped конфликты отложены). Следующий шаг — Stage 4A реализация.
- Stage 4A готов: opt-in `enforce` (`vgap_bot/playbook_enforce.py`, `PlayerBot(playbook_mode="enforce")`, CLI/env); pre-plan `RuleEngine.step` до `plan_economy`/`plan_military`, whitelist policy targets → копии настроек (`economy.tax_policy`, `economy.credit_reserve`, `fleet.doctrine`, planner `fleet.roles.*`, `logistics.dry_streak_limit`), bookkeeping `playbook-enforce` Decision + `TurnPlan.playbook_enforce`, ошибки → fallback без падения; off/shadow не изменены. Тесты: 194 targeted OK, полный набор 1956 OK (skipped=7), ruff чист. Ограничения: task/target-правила в pre-plan unresolved; object-aware targets и поля вроде dp_mode/mine_policy не применяются. Дальше: A/B off vs enforce на панели PHost/пробах.
- - A/B 01 enforce-all (seeds 6001–6003, 50 ходов, self-play): MP 17590 → 16900 (**−690, −3.9%**), регрессии write_off_count 102→210, support_hull_idle 220→296, rotation/intent churn хуже; улучшились dry_fleet_pct/fuel_delivered/useful_mission. Вердикт: enforce-all отклонён, default off; добавлен фильтр `VGAP_PLAYBOOK_TARGETS`; запущен A/B 02 без `logistics.dry_streak_limit`. Отчёт: `arena/analysis/strategy-sources/PLAYBOOK-ENFORCE-AB-01.md`.
- - A/B 02 enforce без `logistics.dry_streak_limit` (targets: economy.tax_policy, economy.credit_reserve, fleet.doctrine, fleet.roles.*): MP 17590 → 18438 (**+848, +4.8%**), seeds +406/+545/−103; dry_fleet_pct 19.2→17.5%, fuel_delivered +6003, fuel_margin_violations −3.3, first_wave_empty_cargo −144, role_cooldown_hold −27; хуже weak_heuristic +23, handoff/preempt_to_hold +7/+6.6 п.п., write_off +9, planet_factories −1.6. Гипотеза про dry_streak_limit подтверждена; кандидат многообещающий, default остаётся off; запущена проверка на новых seed 6004–6006. Отчёт: `PLAYBOOK-ENFORCE-AB-02.md`.
- - A/B 03 (новые seed 6004–6006, enforce-nodry vs off): +154 MP (+0.9%) на новых seed; суммарно 6 seed +1002 (+2.9%), 3/6 seed лучше; по расам race10 +801, race4/5 −461/−413. Нестабильно; подозрение на общий `fleet.roles.minelayer` (PB-GEN-DEF-004). Отчёт: `PLAYBOOK-ENFORCE-AB-03.md`. Запущена ablation A/B 04 без minelayer (targets: economy.tax_policy, economy.credit_reserve, fleet.doctrine, fleet.roles.escort/scout).
- - A/B 05 (только `fleet.roles.minelayer`, seeds 6001–6003): MP 17590 → 17386 (**−204, −1.2%**), seeds +251/+202/−657; first_wave_empty_cargo −75, fuel_delivered +3494, но write_off +35, fuel_margin_violations +3.3, planet_factories −1.1. Эффекты разных target-наборов не аддитивны/сильно зависят от seed; надёжного кандидата для default нет, enforce остаётся experimental/off. Сводка A/B 01–05: `PLAYBOOK-ENFORCE-AB-05.md`. Следующий шаг: расширить выборку для единственного плюсового варианта (Fed+minelayer без dry, +1002 за 6 seed) и/или object-aware targets.
- - A/B 06 (enforce-nodry на новых seed 6007–6009): Δ MP −646 (−3.8%) [seed6007 +50, 6008 −727, 6009 +31]; итог по 9 seed +356 (+0.7%), 5/9 лучше, медиана +31 MP. Устойчиво: first_wave_empty_cargo −121 (8/9 лучше), role_cooldown_hold −20, fuel_delivered +2182; хуже idle_hold +8.6, handoff/preempt +4.8/+4.6 п.п., intent_churn +2.5. Вердикт: enforce-nodry НЕ принят, enforce остаётся experimental/off; никакой target-набор из A/B 01–06 не включать. Отчёт: `PLAYBOOK-ENFORCE-AB-06.md`. Дальше — структурные улучшения: object-aware targets, недостающие поля настроек, проверка правил на пробах.
- Stage 4B готов: object-aware policy targets (`target_scope: global|object` у правила; `RuleEngineResult.object_targets`/`object_policy`, shadow-сводка и golden обновлены). `PB-GEN-LOG-001/002` и `PB-GEN-DEF-001/002` больше не дают equal-key конфликтов: `logistics.*` живёт на кораблях, `defense.dp_mode` — на планетах; enforce по-прежнему читает только глобальные targets. Тесты: targeted 112 OK, полный набор 1971 OK (skipped=7), fuzz 500 accepted, ruff чист. Подробности: `arena/analysis/strategy-sources/PLAYBOOK-OBJECT-TARGETS.md`, `PLAYBOOK-CODE-AUDIT.md` §9.8. Дальше: потребитель object targets в планировщике (per-ship/per-planet настройки).
- - Stage 4C готов: первый потребитель object targets — per-planet `defense.dp_mode`. `EconomySettings.planet_dp_mode` + `production_targets` (`minimum` → ≥1 DP, `max` → defense_cap в фазе обороны, `breakpoints` игнорируется; пустой default сохраняет прежнее поведение). `playbook_enforce.apply_object_policy` применяет `planet:<id> -> defense.dp_mode` (whitelist + `VGAP_PLAYBOOK_TARGETS`), payload получил `applied_object`/`skipped_object`; ship `logistics.*` остаются skipped (нужен post-plan слой). На G1 с `host_is_phost=True`: planet 500→max (OV-GEN-01), остальные minimum, planet 459 0→1 defpost. Тесты targeted 217 OK, полный набор 1987 OK (skipped=7), ruff чист. Документы: `PLAYBOOK-OBJECT-CONSUMER.md` + обновления `PLAYBOOK-ENFORCE-IMPLEMENTATION.md`/`PLAYBOOK-OBJECT-TARGETS.md`. Дальше: post-plan consumer ship logistics object targets, затем A/B на панели/пробах.
- - Stage 4D готов: поля настроек `EconomySettings.factory_target`/`mine_target` (`None` = прежний cap по населению, `max`/`none`/int) и `happy_target` (порог `max`-политики, default 60) + маппинг в `playbook_enforce` (whitelist `economy.factory_target`, `economy.mine_target`, `economy.happy_target`, фильтр `VGAP_PLAYBOOK_TARGETS`, invalid/skipped). Default/off/shadow не изменены; PB-GEN-ECO-001/PB-FED-ECO-001 доходят до `plan_economy` (mine target 50, happy 62). Targeted 238 OK, полный набор 2008 OK (skipped=7), ruff чист. Документ: `PLAYBOOK-POLICY-FIELDS.md`. A/B новых targets не запускался; ship logistics object consumer остаётся будущим post-plan шагом.
- - Web: новая вкладка «Тесты» (`web/frontend/src/lib/tabs/TestsTab.svelte`) — плоский список всех `VPA*.DB` под корнем архива (`GET /api/viewer/databases`: раса из имени, mtime, ближайший `REPORT.md`, `metrics` из самой базы — ходы, MP, лидер, scores по расам; битая база → `metrics: null` + `metrics_error`), сортировка по времени/имени/ходам/MP, фильтр, метрики в таблице и детальной панели, кнопки «Просмотр» (отчёт) и «Запуск VPA» (реальный запуск, как кнопки рас на Host; dry-run из UI убран). Тесты: `tests.test_web` 30 OK (`ViewerDatabasesApiTests` 7), `npm run build` успешно.
- Stage 4E готов: post-plan потребитель ship object targets. `military.apply_ship_fuel_policies` пересчитывает парную топливную загрузку (`0x0B` + `0x19`) движущейся задачи по `logistics.fuel_margin_pct`/`round_trip_when_no_refuel`, сохраняя баланс с планетой; `playbook_enforce.apply_ship_policy` (whitelist ship-целей, фильтр targets, `applied_ship`/`skipped_ship`) и `run_enforce_post_plan` (второй `RuleEngine.step` уже с реальными `ShipTask`, финальное сохранение state book). `run_enforce(..., save_state=False)` из `PlayerBot`: pre-plan больше не пишет книгу, чтобы task-зависимое правило не блокировало себя cooldown'ом. На replay s6004 (хода 1–5, enforce) `ship:108` на ходу 5 получил оба target'а, загрузка 31→27 kt. Targeted `tests.test_playbook_enforce` 41 OK, полный набор 2016 OK (skipped=7), ruff чист. Документ: `PLAYBOOK-SHIP-CONSUMER.md` + обновления `PLAYBOOK-OBJECT-TARGETS.md`/`PLAYBOOK-ENFORCE-IMPLEMENTATION.md`. A/B не запускался, default остаётся off; дальше — A/B на панели/пробах и недостающие поля (`mine_policy`, ...).
- - Stage 4F готов: фича `planet_native_type` в FeatureProvider (nrace 0–9 → строки типов аборигенов, implemented в словаре), тесты 123 OK, полный набор 2023 OK (skipped=7), ruff чист. Правила NAT-102..105 формализуемы, но пока кандидаты, в v0 не добавлены.
- - Stage 4G готов: `playbooks-v1-draft.json` (6 playbook, 57 правил; v0 + 17 кандидатов из `corpus-rules-v1`), `PLAYBOOK-V1-DRAFT.md`, `tests/test_playbook_v1_draft.py`; validate 0 errors/20 warnings, shadow на G1 без падений; не заменяет v0 до shadow+A/B.
- - Stage 4H / R1 готов: строковые литералы в грамматике выражений (`vgap_bot/strategy.py`: double/single quotes + escapes, `==`/`!=`/`in [...]`, JSON round-trip), validator-скан идентификаторов в `playbook.py` не смотрит внутрь строк; NAT-102..105 в v1 draft переведены на `"avian"`/`"amorphous"`/`"insectoid"`/`in [...]`, 10 workaround-токенов удалены из vocabulary. На G1 NAT-102/103/104 реально fired (resolved 0), NAT-105 resolved/matched 0 (positive — unit-тест); 3 конфликта NAT vs `PB-GEN-ECO-004` разрешаются приоритетом. Fuzz 500 accepted (57 rules fired, 4 never fired = NAT-* из-за generic fuzz string). Targeted 161 OK, полный набор 2037 OK (skipped=7), ruff чист. Документы: `PLAYBOOK-V1-DRAFT.md`, `PLAYBOOK-SCHEMA.md`, `PLAYBOOK-CODE-AUDIT.md`. Дальше: R2 shadow v1 на архиве/golden (все расы, ходы), затем R3/R4/R5.
- - Stage R2 (shadow v1) готов: s6004 все расы 1–11 × ходы 1–10 (33.6 с) — 110/110 shadow-записей, 39/57 правил, 2653 срабатывания, 0 ошибок/parse/replay, TRN бит-в-бит равны v0-shadow; новые NAT-102..105 резолвятся на реальных планетах (31/19/31/32 записей), BRG/ROB/EMP/CRY правила срабатывают по своим расам; unresolved: `base_idle_turns` 110, `target_has_fuel`/`target_is_planet` 99, `planet_has_natives` 55, `own_minefield_near_path` 9; 191 declared-конфликт (все priority-resolved: ECO-001↔ECO-101, ECO-004↔NAT-102/103/104) + необъявленное перекрытие CLK-101→FED-MIL-001 на Fed ходах 7–10; 4 мёртвых новых правила (CRY-MIL-101 `neighbor_race==7` в своём playbook, BRG/ROB-MIL-101 `in_mid` вне окна, NAT-101 target-scope). Golden v1: `arena/golden/playbook-shadow-v1-s6004-r1-t1-5/` + `tests/test_playbook_v1_golden.py` (6 OK с v0 golden). Документы: `PLAYBOOK-SHADOW-V1.md`, `PLAYBOOK-V1-DRAFT.md`, `PLAYBOOK-GOLDEN.md`. Вердикт: v1 готов к ограниченному enforce A/B по whitelist (не blanket), затем замена v0. Дальше: R3 rule whitelist, R4 поля, R5 A/B.
- - Stage R3 (rule-level allowlist) готов: `VGAP_PLAYBOOK_RULES`/`resolve_allowed_rules`/`rules=` (`run_enforce`, `run_enforce_post_plan`, `PlayerBot(playbook_rules=...)`, CLI `--playbook-rules`); матчинг fnmatch (`PB-GEN-DEF-*`, `PB-*-LOG-003`), фильтрация копии бандла после валидации → disallowed не попадают в fired/targets/applied/applied_ship и state book; counters/overrides остаются, если их id или целевое правило разрешены; post-plan наследует фильтр pre-plan; payload `rules_filter`/`rules_allowed`/`rules_skipped` + counts. Targeted enforce 58 OK, targeted 89 OK; ruff чист. Документы: `PLAYBOOK-ENFORCE-IMPLEMENTATION.md`, `PLAYBOOK-ENFORCE-PLAN.md`. Дальше: R4 недостающие поля/цели, R5 A/B.
- - Stage R4 готов: `EconomySettings.colonist_tax_target`/`native_tax_target` (cap 0..100 поверх happiness/MaxPlanetaryIncome, только понижает выбранный процент; `None` = прежнее поведение; порог 1M колонистов и аморфы сохранены), `MilitarySettings.preferred_warship` (подстрока имени корпуса ставит корпус первым среди armed-кандидатов `plan_builds`; пустая строка = классический порядок). Enforce whitelist `economy.colonist_tax_target`, `economy.native_tax_target`, `fleet.preferred_warship` (валидация, old/new/winner); на G1 ECO-004 теперь applied `native_tax_target: None→6`. Осознанно не реализованы (нет отдельной логики планировщика): `defense.mine_policy`, `planet.garrison_min_clans`, `economy.base_priority`, `expansion.*`, `defense.base_fighter_target`, `economy.merlin_reserve_mode`. Targeted 568 OK, ruff чист. Документы: `PLAYBOOK-POLICY-FIELDS.md`, `PLAYBOOK-ENFORCE-IMPLEMENTATION.md`. Дальше: R5 A/B на панели/пробах для object-потребителей/R3/R4, затем R6 интеграция v1.
- - Resilience sidebar: продюсер `bots/tools/arena_stats.py` переведён с legacy `arena.json` на декларативный `.opencode/resilience/widget.json` (schema 1: line с run/TURN/blink, tables Avg/Last с ролями цветов, kv с matchId, TTL 6ч; `record`/`live`/`sync`/`show`/`migrate`); текущий виджет мигрирован (12 матчей, Avg 210/14/412/5056/5371/11/94/5955, Last 205/12/390/4613/5125/11/77/5068); `tests.test_bot_arena_stats` 19 OK, ruff чист; документы `bots/ARENA.md`, `arena/README.md`.
- - A/B 07 (R5, seeds 6001–6003, 50 ходов, self-play, `--no-reports`; off vs enforce только новых потребителей: `defense.dp_mode,economy.factory_target/economy.mine_target/economy.happy_target/economy.colonist_tax_target/economy.native_tax_target,fleet.preferred_warship,logistics.fuel_margin_pct/round_trip_when_no_refuel`): MP 16355 → 10503 (**−5852, −35.8%**, все 3 seed хуже). Причина: `PB-GEN-ECO-003` (`scope: planet`) эмитит глобальный `economy.colonist_tax_target=0` → налог с колонистов 0 на всех планетах (кредиты −90%, warships −91.5%); вторично `economy.mine_target=50` жёстко ограничивает шахты 50/планету (mines −74%, mined −40%). Enforce-набор НЕ принят, default off. До нового A/B: исправить семантику tax targets (per-planet / не глобализовать planet-rule) и `mine_target` (диапазон 50–100 или переименовать в cap), затем ablation по одному target. Отчёт: `PLAYBOOK-ENFORCE-AB-07.md`.
- - Resilience widget (2026-12-16): одна таблица `Avg`/`Last` (без дубля шапки), колонки `PL BS SHP MND ALC DRY TimS` (FAC/MIN заменены на `MND` — добыто в Mt, kt/1000, ≤4 символа), строка `Last` сравнивается с `Avg` стрелками `↑` green / `↓` red / `=` muted, ширина ≤40; реестр бэкфилл из архивов (`arena_stats backfill`, выбор архива по run/series; добавлены `htech/warships/freighters` в mp), `MND` ненулевой (s6001=101 Mt off / 61 Mt enforce); тесты `test_bot_arena_stats` 26 OK, ruff чист.
- - A/B 08 (R5b, seeds 6001–6003, 50 ходов): после фикса tax-семантики (`4280780`) — **tax-only** (`economy.colonist_tax_target,economy.native_tax_target`) MP 16209 → 17046 (**+837, +5.2%**, все 3 seed лучше: +183/+187/+467; пробы: dry −5.2 п.п., tax_happiness +20, write_off 100→82, useful +2.0 п.п., combat ships +17.3; хуже churn +3.5, fuel delivered −1537). **mine-only** (`economy.mine_target`, v0 cap 50) 16209 → 15789 (**−420, −2.6%**, все 3 seed хуже: write_off 100→495, combat ships −33, fuel −6704) — cap 50 не включать. Enforce остаётся off; кандидат tax требует проверки на новых seed 6004–6006. Отчёт: `PLAYBOOK-ENFORCE-AB-08.md`.
- - A/B 09 (R5c, seeds 6004–6006, 50 ходов): tax-only vs off — MP 16931 → 17349 (**+418, +2.5%**; seed6004 +149, 6005 −430, 6006 +699). На **6 seed** (A/B 08+09): 33140 → 34395 (**+1255, +3.8%**), 5/6 seed лучше, медиана +186; оба блока положительные (+5.2% и +2.5%). Пробы: max_dry_streak 33.3→17.0, handoff/preempt −4.4/−4.1 п.п., first_wave_empty_cargo −135, fuel_delivered +1001, write_off 87→83, happiness +7.7; хуже useful_mission −2.3 п.п., planet_factories −2.6, hiss_zero_yield +7.3. `enforce` остаётся experimental/off; **tax-only** — единственный подтверждённый кандидат (нужно решение пользователя/расширение seed). Отчёт: `PLAYBOOK-ENFORCE-AB-09.md`.
- - Stage R9 (metadata режимов) готов: `bots/arena/run_match.py` пишет `modes` в `match.json`/`REPORT.md` (`intent`, `playbook`, `playbook_bundle`, `playbook_targets`, `playbook_rules` из env, старые архивы без поля читаются как пустой снимок), `run_panel.py` — `modes` в `panel.json` (panel-level + per-match) и в `panel-report.json/md` (baseline/candidate/same + warning, guard не изменён); новый `tests/test_arena_modes.py`; targeted 144 OK, полный набор 2109 OK (skipped=7), ruff чист. Документы: `bots/ARENA.md`, `PLAYBOOK-ENFORCE-IMPLEMENTATION.md`. Дальше: R8 аудит покрытия, решение по tax-only/v1 (R6).
- - Stage R8 (аудит покрытия правил) готов: `PLAYBOOK-COVERAGE-AUDIT.md` — union окон 1–10 / 45–50 / 90–95 на s6004/s5001: v0 28/40 покрыто, v1 43/57; поздно срабатывают ECO-006, LOG-004, BRG-MIL-101, ROB-MIL-101; не покрыты нигде: мёртвые CRY-MIL-101 (`neighbor_race==7` в своём playbook), GEN-DEF-001 (всегда перекрыт OV-GEN-01 на PHost), target-scope NAT-101/FED-EXP-002, needs-feature ECO-005/FED-MIL-011, needs-config FED-ECO-003/MIL-005, anti-race FED-MIL-003/004/006/007/009/010. Быстрые shadow-прогоны (`--no-warmup`, ~23–25 с каждый), PHost/JEV не запускались. Дальше: решения R6 (починить dead/target-scope, что оставить вне enforce) и R7.
- - Разбор провала начальных фаз на `s6004-t50-self-r1-11-std` (раса 1, ходы 1–20) — `arena/analysis/INITIAL-PHASES-POSTMORTEM-s6004.md`. Корень не в настройках, а в конфликте эвристик и отсутствии контракта фаз: (1) `_first_wave_build` через `hull_roles` выбирает Large Freighter hull17 (score 0.833) и Bohemian hull3 (0.823), обходя `LIGHT_SCOUT_MASS=100`; hull17 не считается `_first_wave_hull`, поэтому `first_wave_need` держится 6 и база строит 4 hull17 (engine7, t1–4) + 6 hull3 (t5–10) вместо 4–6 дешёвых разведчиков; (2) alchemy imperative на t1 покупает Htech 1→10 и Etech 1→7, забирает кредиты 10120→3014 и на базе-хабе отключает `_terraformer_imperative`; Bohemian (heat) ушли в колонизацию, cool-терраформер Eros hull8 не построен ни разу при 7 горячих планетах к t21; (3) fallback при `hub_imperative` с t11–20 штампует 9 Medium Freighter hull16 (engine7/6), Merlin не оплачивается никогда; Etech застревает на 7 (`engine_tech_floor=7` + early return), при `LOGISTICS_ENGINE_TECH=10` transport не откладывается и получает engine7/6 вместо 9; `_prefer_scout_engine` переписывает engine fallback-корпуса; (4) `plan_leg_fuel` считает one-way без массы загруженного топлива и без 20% margin: #83 t2 (hull17, 46.01 ly) план warp7/6 kt, после загрузки масса 130→136 и `_travel_warp` даёт 7 kt need → speed6, 2 хода, приход на #205 с fuel=0 t4; это не first-wave hull → нет mission11 beam-up, `idle_tasks` даёт mission5 sweep, корабль сухой t4–20, дальше танкеры возят 98/202 kt; (5) пустые transport/freighter у дома попадают в `scout_roles` и летают пустыми `explore sector` вместо грузов; только #108 получил 1 колониста secure #282. К t20: 19 кораблей (4 hull17 eng7, 6 hull3 eng7, 9 hull16 eng6/7), 15 планет по 1 колонисту без развития, дом credit181/mines183/fact219/M-ground 5 (from588), много сухих. План: P1 first-wave hull contract + запрет support/terraformer; P2 масса+margin+beam-up, согласование warp/reason; P3 отдельный пул терраформеров heat/cool и не блокировать alchemy; P4 engine9 для логистики, запрет fallback Medium Freighter, загрузка грузов; P5 unit-тесты + A/B seeds 6001–6006. Дальше: P1/P2 через субагентов.
- - 2026-12-16: ОБЯЗАТЕЛЬНО читать `ATTENTION.md` в корне проекта — туда собраны все требования и выводы дня (порицание за лень/отсутствие логического шага, правила фаз, Outrider/X-Ray/engine7, терраформеры big-need и приоритет экспансии, атомарный tech, топливо/warp, контракты ролей, единая модель двух сходящихся деревьев и метрики CCR/coverage). Без этого не принимать решения по ранним фазам и не добавлять новые правила вне модели.
- - P1–P4 (2026-12-16, commit `aa88601`): контракт ранних фаз внедрён в код. First wave: жёсткие limits (mass<=100, cargo>0, не support/terraformer/alchemy/refinery/transport), race1 s6004 t1 выбирает hull1 OUTRIDER + engine7 + beam2 X-Ray, волна владеет слотом базы даже на alchemy-хабе. Fuel/warp: mass-aware one-way +20% margin, speed/reason синхронны, dry ship на не-своей планете ставит mission11 beam-up. Терраформеры: только big-need (owned, natives>=10000, species!=5, temp<15/>84), one per direction, после первой волны, без hoarding/tech-приоритета. Tech: economy не покупает спекулятивные техи; `plan_military` Pass1 full-tech определяет желаемый билд, `_build_tech_targets`/`_apply_atomic_tech` выставляют/списывают E/H/W/T одним max-target на (base, code), trim-цикл откатывает всё при неоплате; speculative Merlin parts убраны; `_fill_alchemy_hub` no-op. Transport/logistics defer ниже engine9/Etech10. Проверка t1 s6004: builds=[hull1 eng7 beam2], base tech={Etech7}, без Htech10/Merlin parts. Полный набор 2128 OK (skipped=7), ruff clean; golden fixtures playbook-shadow обновлены (playbook-корпус не менялся). Следующий обязательный блок: единая модель двух сходящихся деревьев (`strategy_tree`/`ascent`) + `ShipContract`/authority guard (роль не переписывается) + метрики `command_convergence`/`obligation_coverage`/strict gate, см. `ATTENTION.md` и `RULES-CONSISTENCY-AUDIT.md`.
- - 2026-12-16: Spec Kit (`specify-cli 1.5.1`) установлен и подключён к OpenCode: `uv tool install specify-cli`, `specify init --here --force --integration opencode --integration-options="--configure-ignore-file --events false"`, расширения `bug` и `assess`; команды в `.opencode/commands/` (локально, git-ignored), `.specify/` и `.ignore` в репо, `.specify/memory/constitution.md` адаптирован под правила проекта. Как использовать в workflow — `arena/analysis/SPECKIT-WORKFLOW.md`. Events/plugin не включены (можно позже `specify integration upgrade opencode --integration-options="--configure-ignore-file"`). Команды в OpenCode вызываются через `/speckit.specify`, `/speckit.plan`, `/speckit.bug.assess` и т.п. после перезапуска/новой сессии.
- - 2026-12-16/17: единая модель решений и мини-стенд доведены до зелёного гейта. `a35afd8` — два дерева (`STRATEGY-TREE.md`, `strategy_tree.py`), convergence-аудит (`convergence.py`), пробы; `71eb189` — `decision_bench.py`+CLI+тесты, 11-расовая лестница (все 11 рас на каждом ходу; FAIL любой расы блокирует PHost/следующий ход), честные alternatives/constraints/atomic-tech inputs, engine9/Etech10 для Medium/Large Freighter (defer ниже), mutation/red-team тесты; basic suite 13/13 PASS. `9f6bd86` — фикс ложного `C_NO_EMPTY_FREIGHTER_SCOUT` на idle-garrison (speed 0, без waypoint/цели) и детерминизм PHost (`-S`, seed = номер хода). `6553300` — `emergency_evac_tasks` при непосредственной armed-угрозе + convergence `X.emergency_evac`/`P4.fleet_defense` через валидную эвакуацию (rogue evac без угрозы по-прежнему orphan). `a94ef9f` — «пустой» freighter проверяется по фактическому грузу RST; узкий mission-11 fuel-op для контракта freighter; contract-aware получатель/ротация; `HullBuild.target_planet_id` + выбор big-need цели терраформера. `32327a9` — узкий `_mission11_fuel_only`/`_terraformer_fuel_op` и contract-aware роль `support` для топливных/hold задач терраформера. Итог: `arena/matches/mini-stand` — **20/20 чистых ходов × 11 рас** (seed123, convergence 100/100, orphan=0, unmet=0, strict rejects=0 на каждом ходу), `progress.json` gate `ready_for_100_turn_probe`; полный набор 2275 OK (skipped=7), ruff чист. `6f5fc90` — веб-вкладка «Тесты» показывает секцию «Мини-стенд» (`GET /api/viewer/mini-stand`, сводка, таблица 20 ходов, отчёты); 66 web-тестов OK, uvicorn перезапущен. Следующий шаг: 100-ходовая VPA-проба с новой моделью решений, анализ `command_convergence`/`obligation_coverage`/`orphan`/`unmet` и ранних фаз.
- - 2026-12-17: ранние фазы, движки, топливо, оборона, колонизация и combat_power. `a3bbd8c`/`d42eebc` — цвета stale-виджета и модель субагента в роадмапе; `39df60d` — `engine_policy` (пороги 5.5/2.0/1.0, `warp_cap`/role floor, tie-break); `3780b30` — base_defense только по immediate-threat, defense posts только phase3/не homeworld, `0x31`=0 (рост fighters 1→60 устранён); `a142369` — интеграция engine_policy в choose_engine + колонизация фаз 2/3 (Ctax=0 до 1M, ΔCHAPPY≥−5, грузы 100/100 и 25/75, 100/250/700, weak nearest-first); `1aee667` — `budget_forecast` (Merlin engine1 = 5358 mc, ledger, delay E7→E9); `518b540` — строгий `_travel_warp`/`optimal_warp`/`route_fuel` (PHost fixed-point, unknown +20%, known roundtrip−forecast+10%), Merlin-гейт (engine1/beam1, запрет warships/terraformer/Large Freighter до Merlin, база не простаивает, first wave без замен), авто early_phase; `33734ff` — `_scout_dry_hold` mission1; `2f6cd18` — эвакуация armed scout/weak ships с hold fallback; `d16a717` — `combat_power` (offence×durability×special, Outrider 0.81/Nocturne 5.5/Nebula 50/freighter 0/evac 1.5-0.75); `2194f0d` — приоритетный список бесплатных моделей субагентов (primary `opencode-go/iceman-contributor-free`, 13 моделей по бенчмарку 37/37); `e27d8a8` — Threat.strength, severity-полосы 2/8/25, force-ratio эвакуация, torp kill/damage из TORPSPEC, convergence на strength. Проверка: full suite **2529 OK (skipped=8)**, ladder seed123 **20/20 × 11 рас PASS** (`ready_for_100_turn_probe`), basic 13/13 PASS, ruff changed files clean. Осталось: 100-ходовая strict-проба после изменений и калибровка весов combat_power на VCR/симуляциях.

## 7. 2026-12-18: probe-серия, скорость арены и фиксы скаутов

- **Коммиты:** `55f840d` perf(bot): все расы места играются одним параллельным `play-many` (+ флаг арены `--bot-workers`); `e637b05` docs: зафиксирована идея обратного обучения через объяснения (`how_to_learn_by_explanation.md`); `3b59496` fix(story): союзные контакты больше не считаются проигнорированными врагами (31 контакт → 8 реальных вражеских owner6; на архивах 001/002 осталось 86 эпизодов); `a99c3e5` fix(scouts): сохранены first-wave stops и контрактные топливные hold/recall/rotation/evac.
- **Проверки:** полный набор **2617 OK (skipped=14)**; `decision_bench basic` PASS; ladder seed123 / 20 ходов — **20/20 строк × 11 рас PASS**; ruff clean.
- **Пробы (50 ходов, seed 1001, Romulus):**
  - `17_dec_001` (baseline): MP **2755** vs 9545, 79.1 s.
  - `18_dec_001`: MP **4548** vs 9814, 81.9 s (VPA-реплей 38.5 s).
  - `18_dec_002`: MP **4565** vs 9834, 32.8 s (VPA 37.7 s; `play-many` auto ≈0.23–0.24 s/ход).
  - `18_dec_003`: MP **4950** vs 9504, 32.3 s (VPA 37.4 s) — **+2195 MP к baseline**; в race1 починен #181: в T3 отдаёт 1 колониста и заправляется 2→170, в T4 уходит дальше.
  - Отчёты: `arena/matches/<id>/REPORT.md` и `<id>/reports/raceN.story.md`; разбор race1 probe3 — `arena/matches/18_dec_003_50t_idlefix_romulus/reports/race1.summary.md`.
  - **Остаются аномалии** (race1 probe3): `mission11_own_planet_idle` 53, `idle_at_own_base` 31, `native_tax_zero_streak` 4; реальные вражеские контакты ещё игнорируются в других расах (`enemy_contact_ignored`: race2 29, race9 6, race5 3).
- **Скорость:** `how_to_make_bit_faster.md` §8 — 5 реальных RST (расы 1–5, ход 20), медиана из 9 прогонов, 4 CPU: старый цикл 5 × `play` subprocess **1.116 s**; `play-many --workers 1` **0.481 s** (**2.32×**); `play-many --workers 0` (auto) **0.382 s** (**2.92×**). End-to-end арена: 81.9 s → 32.8 s (**2.5×**), VPA-реплей не изменился (38.5/37.7/37.4 s).
- **Обратное объяснение:** идея learning loop записана в `how_to_learn_by_explanation.md`: наблюдение → объяснение действий текущими правилами → точечные вопросы человеку по strange-действиям → `rule_candidates` → тесты/golden → проверка на серии. Ближайшие шаги по §6/§7 документа: машинный JSON эпизодов + `decision_id` в compact, `observed_story.py` для чужих RST/TRN, `explain.py` (`explained`/`mismatch`/`unknown_strange`), `questions.jsonl`/`answers.jsonl`, затем встроить в цикл после каждой пробы.

## 8. 2026-12-19: нативный порт The Q 1.52 и три пробы

- Инструменты: установлены JDK 25, DOSBox-X, radare2, Ghidra 12.2, GhidraDosToolbox (`install_dos_RE_tools.sh`; коммиты `3faa43e`, `6f436d5`).
- Паритет: исправлена регистрация `Q.REG` (ParamStr(0) в env Unicorn) и добавлен `--dos-time`; `BDATA.HST`/`Q10.LOG` совпадают, остаточные 3/25/3 байта в QM/SHIP/PDATA различаются между DOSBox 0.74, DOSBox-X и Unicorn — `arena/analysis/THEQ-PARITY.md`.
- Нативный порт: `bots/tournament/theq_native/` — `qplayer.py` (полный парсер QPLAYER.Q: 6671 инструкция, 82 функции, 0 desync), `builtins.py` (все 40 builtin'ов), `environment.py` (DGROUP/HOST/MEMO/GREY), `hostdata.py`, `trn_bridge.py`, `runner.py`, launcher `bots/tournament/theq-native/run_theq_native.sh`. Документы: `THEQ-VM-GRAMMAR.md`, `THEQ-BUILTINS.md`, `THEQ-ENVIRONMENT.md`, `THEQ-NATIVE-RUNNER.md`, `THEQ-PARITY.md`. 175 тестов пакета; PHost принимает TRN (с `-f FIZZ`).
- Арена: opponent `theq`, `--extra-seat DRIVER:RACES`, `--theq-cmd`, тайминги стадий `history[*].stages`/`stage_totals`, `seats` в match.json/REPORT; коммиты `7adb8b5`, `8e7c3f6`, тесты `test_arena_seats.py` (28).
- Метрики: `bots/tools/probe_metrics.py` (per-race/per-seat, средние, Merlin/500-ship turn, траектория, тайминги); 33 теста.
- Пробы (seed 1001, 50 ходов): `19_dec_001_50t_theq6_mp5_std` mp 5655 vs The Q 969; `19_dec_002_50t_theq4_romulus4_mp3_std` mp 4953, The Q 616, Romulus 7433; `19_dec_003_50t_mp11_std` mp 9599. Отчёты и `probe_metrics.json`/`PROBE-REPORT.md`/`probe_timings.json` в архивах; сводка — `arena/analysis/19_dec_PROBES.md`.
- Ограничение: The Q host-side→TRN мост неполон (колонизация/экономика/часть unload), счёт The Q не отражает силу оригинала; нужен host-side запуск или доработка моста. `making_a_choice.md` и схема бота не менялись.
