# PLAYBOOK-COVERAGE-AUDIT: разбор несработавших правил v0/v1 (R8)

Дата: 2026-12-16. Режим: только чтение/анализ + новый документ. Код, тесты,
golden и `HANDOFF.md` не менялись; PHost/JEV не запускались; матчи не запускались
(использованы готовые архивы и `bot_replay` в режиме `shadow`).

Входные материалы: `PLAYBOOK-SHADOW-SURVEY.md` (v0, s6004, ходы 1–10),
`PLAYBOOK-SHADOW-V1.md` (v1, s6004, ходы 1–10), `playbooks-v0.json`,
`playbooks-v1-draft.json`, `DERIVED-RULES-v0.md`, `CORPUS-RULES-v1.md`,
`PLAYBOOK-V1-DRAFT.md`, `PLAYBOOK-CODE-AUDIT.md`, `vgap_bot/playbook_features.py`,
`vgap_bot/rule_engine.py`, `vgap_bot/strategy.py`.

## 1. Что сделано дополнительно (поздние/средние ходы)

Быстрый shadow-прогон по архиву `s5001-t100-self-r1-11-std` (100 ходов, 11 рас),
режим `shadow`, `--no-warmup`, все расы, окна 45–50 (`in_mid`) и 90–95 (`late`):

| Бандл | Окно | Wall time | Записей | Уникальных правил в fired |
|---|---|---:|---:|---:|
| v1-draft | 45–50 | 23.3 с | 63 | 25 |
| v1-draft | 90–95 | 24.9 с | 46 | 17 |
| v0 | 45–50 | 21.6 с | 60 | 15 |
| v0 | 90–95 | 24.2 с | 35 | 12 |

Команды (шаблон; `VGAP_PLAYBOOK_*` контекст очищен, `pconfig.src` архива даёт
`host_is_phost=true`, `esb=20`):

```bash
VGAP_PLAYBOOK_MODE=shadow \
VGAP_PLAYBOOK_BUNDLE="$PWD/arena/analysis/strategy-sources/playbooks-v1-draft.json" \
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
  --match arena/matches/s5001-t100-self-r1-11-std --race all \
  --from-turn 45 --to-turn 50 --out /tmp/opencode/r8-shadow-mid-all \
  --scratch /tmp/opencode --no-warmup
PYTHONPATH=. .venv/bin/python -m bots.tools.playbook_shadow_report \
  /tmp/opencode/r8-shadow-mid-all --json .../report.json --md .../report.md --top 100
```

Ограничения честно: `--no-warmup` начинает с холодных state book, поэтому
проверяется **достижимость условия** `when/unless` на реальных поздних RST, а не
история cooldown/for_turns. Разница числа записей (63/46 у v1 и 60/35 у v0)
— `RepeatBook`-схлопывание bookkeeping-записей, описанное в
`PLAYBOOK-SHADOW-V1.md`; покрытие считалось по объединению `fired`, а не по
числу записей. TRN не сравнивались с v0-прогоном (это не нужно для R8);
PlayerBot в shadow по-прежнему не меняет приказы по данным предыдущих этапов.

Дополнительно по RST s5001 програмно посчитаны значения фич (`FeatureProvider`
на v1-bundle): `neighbor_race` для всех 11 рас на 19 ходах, а для рас 1/6/7/8 —
`ship_limit_pct`, `enemy_carrier_detected`, `enemy_fleet_ratio`,
`fleet_alchemy_count`, `fleet_refinery_count`, `esb` и др.

## 2. Сводка покрытия

| Бандл | Окно 1–10 (survey) | Позже (45–50 / 90–95) | Объём по всем окнам |
|---|---:|---|---:|
| v0 (40 правил) | 26/40 | +2 (`ECO-006`, `LOG-004`) | **28/40**, 12 не покрыто |
| v1 (57 правил) | 39/57 | +4 (`ECO-006`, `LOG-004`, `BRG-MIL-101`, `ROB-MIL-101`) | **43/57**, 14 не покрыто |

Итого реально покрыто на архиве **43 из 57 правил v1**; 4 правила имеют смысл
только в `mid` и в раннем окне не срабатывают по условию; 14 остаются
непокрытыми и разобраны ниже. «Покрыто» = правило хотя бы раз появилось в
`fired` в одном из прогонов; это не означает, что его значение выиграло policy
(например `PB-CRY-DEF-101` срабатывает, но глобальных побед не даёт).

## 3. Все несработавшие правила (18), разбор по условиям

Заголовок «v0/v1» — статус в раннем survey; «позже» — результат новых прогонов
45–50 / 90–95. `unresolved` указан в формате «фича: число записей».

| ID | scope | when / unless | Статус v0/v1 shadow и позже | Классификация | Рекомендация |
|---|---|---|---|---|---|
| `PB-GEN-ECO-005` | planet | `base_idle_turns >= 1` | 0 fired; unresolved `base_idle_turns` 106 (v0), 110 (v1), 63 (mid), 46 (late) | needs-feature: в RST нет истории строительства базы | **Оставить** как кандидат, в enforce не брать, пока не подан `FeatureContext.base_idle_turns` из state book/лога |
| `PB-GEN-ECO-006` | global | `fleet_alchemy_count >= 1` | 0 в 1–10 (s6004); fired 60/60 (v0 mid), 35/35 (v0 late), 63/63 (v1 mid), 46/46 (v1 late) | feature/phase-gated: в s6004 ходах 1–10 `fleet_alchemy_count=0`; на s5001 alchemy-корабли появляются ≈к 5–10-му ходу у части рас, а в mid/late — у всех | **Вынести в mid/late**, оставить; в early-окне s6004 условие честно false |
| `PB-GEN-DEF-001` | planet | `planet_owned and planet_defense >= 1`; override `OV-GEN-01` (`host_is_phost`, replace) | 0 fired во всех окнах; `defense.dp_mode=max` каждую запись от `OV-GEN-01` | obsolete/dead by design: HOST-брейкпоинты, в PHost заменены override | **Удалить** или пометить legacy/dead; никогда не включать в whitelist |
| `PB-GEN-LOG-004` | fleet | `fleet_tanker_count >= 1 and fleet_low_warp_count >= 1` | 0 в 1–10; fired 60/60 (v0 mid), 35/35 (v0 late), 63/63 (v1 mid), 46/46 (v1 late) | mid/late-situational: в early нет low-warp корпусов/танкера | **Вынести в mid/late**, оставить |
| `PB-FED-ECO-003` | global | `ship_limit_pct >= 0.8` | 0 во всех окнах; у расы 1 `ship_limit_pct` ≤ 0.09 даже на 100-м ходу | needs-config/long-game: порог 0.8 недостижим в текущем лимите кораблей | **Оставить**, но не enforce; нужен отдельный сценарий с высоким ship limit или калибровка порога |
| `PB-FED-MIL-003` | global | `neighbor_race in [6, 8] and enemy_fleet_ratio < 1.2` | 0 во всех окнах; у расы 1 `neighbor_race` = 0 (нет контакта) или 5 | anti-race: нужен сосед-Борг/Робот | **Оставить** как anti-race, нужна фикстура Fed vs 6/8; не в первый whitelist |
| `PB-FED-MIL-004` | fleet | `enemy_carrier_detected and enemy_fleet_ratio < 1.0`; `unless threat_level >= 4` | 0 во всех окнах; в 1–10 нет контакта/носителя, с 20-го носитель есть, но `threat_level=4..5` → unless всегда истина | anti-race/situational + conflicting `unless`: нужны носитель + слабый флот + низкая угроза одновременно | **Исправить** порог `unless` (или оставить редким сценарием); в enforce не брать |
| `PB-FED-MIL-005` | fleet | `esb >= 50` | 0 во всех окнах; `pconfig.src` даёт `esb=20`; `OV-FED-01` (`esb<50`) ставит Missouri | needs-config: порог выше фактического ESB матча | **Оставить** как config-dependent; проверить на матче с ESB≥50, в whitelist не включать |
| `PB-FED-MIL-006` | global | `neighbor_race == 2` | 0 во всех окнах; сосед расы 2 никогда не был главной угрозой | anti-race: нужен сосед-Лизард | **Оставить** как anti-race, нужна фикстура Fed vs Lizard |
| `PB-FED-MIL-007` | planet | `neighbor_race == 2 and planet_has_base`; `unless fleet_capital_count >= 1` | 0 во всех окнах (`neighbor_race != 2`; `fleet_capital_count=0`, т.е. unless не блокирует) | anti-race: тот же матчап Лизард | **Оставить** как anti-race, нужна фикстура Fed vs Lizard |
| `PB-FED-MIL-009` | global | `neighbor_race == 3` | 0 во всех окнах; сосед 3 не встречался | anti-race: нужен сосед-Птица | **Оставить** как anti-race, нужна фикстура Fed vs Bird |
| `PB-FED-MIL-010` | global | `neighbor_race == 6 and turn <= 30` | 0 во всех окнах; сосед 6 не встречался | anti-race + узкое окно хода ≤30 | **Оставить** как anti-race, нужна фикстура Fed vs Borg в early/mid |
| `PB-FED-MIL-011` | ship | `doctrine_is_offensive and own_minefield_near_path` | 0 fired; unresolved `own_minefield_near_path` 9 (v0 early), 9 (v1 early), 6 (mid), 3 (late) | needs-feature: минные поля отсутствуют в RST | **Оставить**, не enforce до подачи фичи из TRN/decision state; либо удалить как невыразимое |
| `PB-FED-EXP-002` | target | `planet_has_natives` | 0 fired; unresolved `planet_has_natives` 4 (v0 early), 4 (v1 early), 6 (mid), 3 (late) | target-scope unresolved: target без записи планеты | **Исправить**: перевести на planet-scope или явно связать target→planet; см. §5 |
| `PB-BRG-MIL-101` | fleet | `in_mid and fleet_capital_count < 2`; `unless money < 800` | v1: 0 в 1–10; fired 5/6 (45–50, только раса 6); 0 в 90–95 | mid-only window: `in_mid` = 21–60; в late условие false | **Вынести в mid**, оставить; отдельно проверить намерение «Biocide вместо Annihilation» (сейчас выражается только через `roles.capital=2`) |
| `PB-ROB-MIL-101` | fleet | `in_mid and fleet_minelayer_count < 1` | v1: 0 в 1–10; fired 1/6 (45–50, раса 8); 0 в 90–95 | mid-only window + частое false (минёр уже построен) | **Вынести в mid**, оставить низким приоритетом |
| `PB-CRY-MIL-101` | global | `neighbor_race == 7 and threat_level >= 2` | 0 во всех окнах; у расы 7 `neighbor_race` = 0 или 5, никогда 7 | **dead expression / playbook race mismatch**: `neighbor_race` = раса сильнейшей угрозы (`strategy.py:1243`), т.е. «враг — Кристалл», но правило лежит в плейбуке Кристалла | **Исправить**: заменить `when` на `threat_level >= 2` (как у `PB-CRY-DEF-101`) или перенести в general как анти-кристалл; иначе **удалить** как дубль `PB-CRY-DEF-101`. См. §4 |
| `PB-GEN-NAT-101` | target | `planet_has_natives and (in_early or in_mid)`; `unless planet_natives_population < 100` | 0 fired; unresolved `planet_has_natives` 55 (v1 early), 63 (mid), 46 (late) | target-scope unresolved: на planet-scope та же фича резолвится у ECO-004/NAT-102..105 | **Исправить** scope/контекст: planet-scope или target→planet; до этого не enforce. См. §5 |

Примечания к таблице:

- `PB-GEN-ECO-006` и `PB-GEN-LOG-004` в v0-обзоре попали в список «14 не
  сработавших» только потому, что окно было 1–10; на 45–50 и 90–95 они
  срабатывают на **всех** расах.
- `PB-BRG-MIL-101`/`PB-ROB-MIL-101` — не «мёртвые», а их `in_mid` вне окна
  1–10; в mid оба реально сработали на своих расах (6 и 8).
- `PB-FED-MIL-004` показывал `enemy_carrier_detected=True` с 20-го хода, но
  `enemy_fleet_ratio<1.0` выполняется только с ≈60-го (0.87/0.94/0.78), а
  `threat_level` там уже 5 — `unless` гасит правило. Сценарий с низкой
  угрозой в архиве отсутствует.
- Для `PB-GEN-ECO-005` unresolved сохраняется на всех окнах: это не «поздно»,
  а принципиально отсутствующий источник данных.

## 4. Отдельно: мёртвые условия

| ID | Почему недостижимо | Доказательство | Что делать |
|---|---|---|---|
| `PB-CRY-MIL-101` | `neighbor_race == 7` внутри playbook расы 7. `neighbor_race` — раса вражеской угрозы; чтобы увидеть 7, игрок-Кристалл должен столкнуться с **другим** Кристаллом. В архиве 11 уникальных рас — такого нет; в матче с одной расой на игрока невозможно | Скан 19 ходов × 11 рас: у расы 7 `neighbor_race` = 0 (3 хода) или 5 (16 ходов); на 45–50 и 90–95 правило 0 fired | Исправить условие или удалить. Это единственное правильное «мёртвое выражение» v1 |
| `PB-GEN-DEF-001` | Устаревшая HOST-механика брейкпоинтов; при `host_is_phost` override `OV-GEN-01` (mode=replace) всегда ставит `defense.dp_mode=max` | `object_targets` в shadow каждую запись: winner `OV-GEN-01` | Пометить obsolete/dead, удалить из кандидатов на enforce |

Не считать мёртвыми: `PB-FED-MIL-003/006/007/009/010` (anti-race — нужны
другие матчапы), `PB-FED-ECO-003`/`PB-FED-MIL-005` (нужна другая конфигурация
мата), `PB-GEN-ECO-005`/`PB-FED-MIL-011` (нужны внешние данные), `PB-GEN-NAT-101`/
`PB-FED-EXP-002` (target-scope). Их «0 fired» — свойство архива, а не
противоречие в выражении.

## 5. Отдельно: target-scope unresolved

Обе проблемы — один и тот же корень: для `scope: target` фича `planet_has_natives`
не резолвится, потому что у объекта-цели нет записи планеты. На `scope: planet`
та же фича работает (`PB-GEN-ECO-004`, NAT-102..105) — это доказано v1-shadow.

| ID | scope | unresolved | Почему | Вариант исправления |
|---|---|---|---|---|
| `PB-GEN-NAT-101` | target | 55 (1–10), 63 (45–50), 46 (90–95) | target-объекты без planet record | Перевести на `planet` (пересечётся с ECO-004/NAT-102..105, нужен явный приоритет) или явно резолвить target→planet в FeatureProvider |
| `PB-FED-EXP-002` | target | 4 (1–10), 6 (45–50), 3 (90–95) | тот же корень на расе 1 | тот же подход; либо оставить как довесок к `PB-GEN-ECO-004` и удалить дубль |

Родственные, но не target-scope unresolved (для полноты): `base_idle_turns`
(106/110/63/46 — нет истории базы), `own_minefield_near_path` (9/9/6/3 — нет
мин в RST), `target_has_fuel`/`target_is_planet` (95/99/63/46 — контакт без
записи в RST) у `PB-GEN-LOG-001/002`. LOG-001/002 при этом **fired** (74 и 16
записей v1), unresolved касается только части объектов — это отдельная история
и в рамках R8 не является причиной несрабатывания.

## 6. Что покрыто поздно и что не покрыто совсем

**Покрыто только позже (в 1–10 не срабатывает по условию):** `PB-GEN-ECO-006`,
`PB-GEN-LOG-004`, `PB-BRG-MIL-101`, `PB-ROB-MIL-101`. Это корректное фазовое
поведение, а не баг; в v0 из-за окна 1–10 в «не сработавших» значились первые два.

**Покрыто в early и остаётся покрытым в mid/late:** базовые ECO/EXP/DEF/LOG
(`ECO-001/003/004`, `DEF-002/003`, `LOG-001/002/003/005`, `CLK-101/102`,
`MIN-101`, NAT-102/103/104, расовые ECO-101/BRG/ROB/EMP). Число уникальных
правил падает к 90–95 (17 у v1), потому что early-фазовые `in_early`-правила
(`ECO-007`, `EXP-001/003`, `ECO-002`, NAT-105, BRG/ROB/EMP-ECO и т.д.) перестают
совпадать с фазой — это ожидаемо.

**Не покрыто ни в одном окне (14):**

- dead/obsolete: `PB-CRY-MIL-101`, `PB-GEN-DEF-001` — 2;
- target-scope unresolved: `PB-GEN-NAT-101`, `PB-FED-EXP-002` — 2;
- needs-feature: `PB-GEN-ECO-005`, `PB-FED-MIL-011` — 2;
- needs-config: `PB-FED-ECO-003` (ship limit), `PB-FED-MIL-005` (esb) — 2;
- anti-race/situational: `PB-FED-MIL-003/004/006/007/009/010` — 6.

Ни одно из 14 не «проверено и работает» — для enforce их брать нельзя (за
исключением случаев, когда задан соответствующий fixture/контекст).

## 7. Рекомендации для R6 и будущих этапов

1. **Whitelist v1 для enforce** строить только из 39 правил раннего окна плюс
   4 mid/late (`ECO-006`, `LOG-004`, `BRG-MIL-101`, `ROB-MIL-101`), и то с
   оговорками `PLAYBOOK-SHADOW-V1.md`: устранить дубль `ECO-101↔ECO-001` и
   перекрытие `CLK-101 → FED-MIL-001` по `fleet.roles.escort`.
2. **До R6 удалить/исправить 2 мёртвых правила**: `PB-CRY-MIL-101` (сменить
   `when` или удалить), `PB-GEN-DEF-001` (объявить obsolete). Это единственные
   правки «в коде правил», которые нужны по результатам R8.
3. **Для 6 anti-race правил Fed** завести отдельные сценарии/фикстуры
   (Fed vs Lizard/Bird/Borg/Robot) — прогон s5001 их не упражняет, потому
   что главной угрозой Fed всегда была раса 5. Без fixture их статус остаётся
   «unverified», а не «dead».
4. **Подключить недостающие фичи** `base_idle_turns` и
   `own_minefield_near_path` из state book/decision лога; либо явно зафиксировать
   решение, что правила с ними остаются вне enforce.
5. **Починить target-scope** (`PB-GEN-NAT-101`, `PB-FED-EXP-002`): либо
   target→planet link в FeatureProvider, либо перевести правила на planet-scope
   с явным приоритетом относительно `PB-GEN-ECO-004`/NAT-102..105.
6. **Конфигурационные правила** `PB-FED-ECO-003` и `PB-FED-MIL-005` требуют
   отдельного матча (высокий ship limit / ESB≥50); в текущем наборе seed
   пороги недостижимы — не выставлять их в enforce «вслепую».
7. **Методика для будущих аудитов**: считать покрытие по объединению `fired`
   за окна 1–10 / 21–60 / >60, сравнивать TRN/команды (не число записей из-за
   `RepeatBook`), и для каждого правила, не попавшего в `fired`, различать
   `unresolved` (нет фичи), false `when`, true `unless`, override и race/phase
   mismatch — текущий отчёт shadow этого разделения не делает, поэтому R8
   потребовал отдельного разбора.

## 8. Воспроизводимость

| Артефакт | Что содержит |
|---|---|
| `/tmp/opencode/r8-shadow-{v0-,}mid{, -all}-report.{json,md}` | сводки mid 45–50 |
| `/tmp/opencode/r8-shadow-{v0-,}late-report.{json,md}` | сводки late 90–95 |
| `/tmp/opencode/agg_shadow.py`, `agg_late.py`, `union_cov.py`, `neighbor_scan.py`, `fed_scan.py`, `feature_scan.py` | агрегация fired/unresolved, объединение покрытия, скан фич (вне репозитория) |

Все времена — на текущей машине, без PHost/JEV. Суммарно добавленные
прогоны ≈ 95 с; каждый укладывается в ~25 с, т.е. бюджет 1–2 минуты соблюдён.
