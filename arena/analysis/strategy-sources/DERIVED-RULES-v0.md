# DERIVED-RULES-v0: пилотные правила StrategyPlaybook

Дата: 2026-12-15. Автор: исследовательский субагент
(`arena/analysis/strategy-sources`). Машиночитаемая версия:
`playbooks-v0.json` (те же id). Схема: `PLAYBOOK-SCHEMA.md`.

Источники: `FAQ&DOC/VGAPHINT.TXT` (Usenet hints v9, 1994), `vf120305.rar`
(VPL3 FAQ: `VP_STRAT`, `VP_ST01.M01`), `FEDS.ZIP!/FEDS.DOC` (Rufus Aurand,
1996), `RACE_01.TXT`, зеркало Shaskov (`fed.html`), проектные документы
`bots/STRATEGY-EARLY-GAME.md`, `bots/STRATEGY-PROFILE.md`,
`arena/analysis/patterns.json`, и формулы PHost
(`PH_DOCS1.RAR!/formulas.html`).

Права: это **собственные краткие выжимки** с атрибуцией. Полные чужие тексты
остаются в `data/strategy-sources/` (gitignored) и не коммитятся.

## 1. Легенда

- **confidence**: `high` (механика или два независимых источника),
  `medium` (один источник/эвристика), `low` (гипотеза).
- **status**: `confirmed` (подтверждено механикой/документацией),
  `probable` (правдоподобно, нужен тест), `disputed` (источники или
  настройки расходятся), `obsolete` (устарело), `hypothesis` (наша догадка).
- Маркеры: `[MECH]` механика-зависимое (сверять с `specs/phost-docs/formulas.html`),
  `[STRAT]` стратегия, `[TACT]` тактика, `[ECON]`, `[DIP]`, `[PITFALL]`.
- Формат: `when` / `unless` / `then` / `expected` / `priority` / `scope` /
  `source` / `provenance`. `expected` может ссылаться на пробу
  (`bots/tools/pattern_probes.py`) или метрику.

Фазы: `early` = ходы 1–20, `mid` = 21–60, `late` = после 60 (в v0 — заглушка).

## 2. Плейбук A: `gen-early-econ-v0` (общий ранний/экономический)

Доктрина: **productive-capacity-first** — сначала разведка и колонизация,
затем производственная мощность и логистика; война только как защита, пока
не закрыты базовые потребности. Источник ядра: `STRATEGY-EARLY-GAME.md`
(спецификация пользователя) + общие советы `VGAPHINT.TXT`/`VP_STRAT`.

Покрытие: 20 правил, early (13) + mid (7), late — заглушка.

### PB-GEN-EXP-001 — Первая волна: 4–6 дешёвых колонизаторов
`[STRAT]` · confidence **high** · status **confirmed** · mechanics: no
- **when**: `in_early and fleet_colony_freighter_count < 4`
- **unless**: `threat_level >= 4`
- **then**: `fleet.roles.colony_freighter = 4` → action `build.ship_role`
- **expected**: `fleet_colony_freighter_count >= 4` к 6-му ходу; probe `first_wave_empty_cargo_count`
- **priority/scope**: 120 / fleet
- **source**: STRATEGY-EARLY-GAME.md §Волна 1
- **provenance**: project, high, confirmed, extraction: verbatim-idea
- **note**: корпус только очень маленький и дешёвый; двигатель 7 (см. PB-GEN-LOG-005).

### PB-GEN-EXP-002 — Цикл разведчика: 1 клан → топливо → следующая планета
`[STRAT]` · confidence **high** · status **confirmed** · mechanics: **yes** (movement)
- **when**: `in_early and fleet_free_colony_targets > 0 and fleet_scout_count > 0`
- **unless**: —
- **then**: action `mission.cycle.scout_colonize` (взять колонистов, ближайшая незанятая планета, сбросить 1 клан, `beam up fuel`, дальше)
- **expected**: `planets_owned >= 6` к 12-му ходу
- **priority/scope**: 115 / ship
- **source**: STRATEGY-EARLY-GAME.md §Волна 1
- **provenance**: project, high, confirmed, checked: PHost movement
- **note**: возврат корабля не планируется; волна должна закладывать 4+ сектора.

### PB-GEN-EXP-003 — Лучше меньше хороших планет, чем много посредственных
`[STRAT]` · confidence **medium** · status **probable** · mechanics: no
- **when**: `in_early`
- **unless**: —
- **then**: `economy.colonize = best_utility` → action `expansion.colonize.best_utility`
- **expected**: — (нет пробы качества колонии)
- **priority/scope**: 110 / global
- **source**: VGAPHINT.TXT §III.C
- **provenance**: 1994 Usenet, medium, probable, extraction: paraphrase
- **note**: источник советует 4–5 хороших планет с минералами/аборигенами и 1000 кланов на каждой вместо 20 посредственных.

### PB-GEN-ECO-001 — Фабрики до максимума, шахты 50–100
`[ECON]` · confidence **medium** · status **disputed** · mechanics: **yes** (happiness/taxation)
- **when**: `in_early or in_mid`
- **unless**: —
- **then**: `economy.factory_target = max`, `economy.mine_target = 50`
- **expected**: `empire_factories_ratio >= 0.8`, `empire_mines_ratio >= 0.5`; probe `planet_factories_avg` (planned)
- **priority/scope**: 130 / global
- **source**: VGAPHINT.TXT §II.C; VP_STRAT §налоги
- **provenance**: 1994+1997, medium, disputed, checked: PHost Happiness/Taxation
- **note**: **противоречие источников**: VGAPHINT допускает до 100 шахт/фабрик и предупреждает о налогах; VP_STRAT считает 50 шахт достаточными; STRATEGY-EARLY-GAME строит 100+100. В PHost счастье падает от `(Mines+Factories)/300`, поэтому 50 шахт консервативнее. Нужна симуляция.

### PB-GEN-ECO-002 — Колонизационный набор: 20 кланов + 20 supplies + 60 MC
`[ECON]` · confidence **medium** · status **probable** · mechanics: **yes** (population growth)
- **when**: `in_early and fleet_supply_freighter_count >= 1`
- **unless**: —
- **then**: `economy.colony_kit_clans = 20`, `economy.colony_kit_supplies = 20`, `economy.colony_kit_money = 60` → action `mission.deliver.colony_kit`
- **expected**: probe `colony_kit_shortfall <= 0` (planned)
- **priority/scope**: 130 / fleet
- **source**: VP_STRAT §колонизация (Tim Palamarchuk)
- **provenance**: 1997, medium, probable, checked: PHost Population Growth
- **note**: 20 кланов — нижняя граница размножения для большинства климатов; 16 supplies + 48 MC дают те же 20 фабрик.

### PB-GEN-ECO-003 — Налог с колонистов только при населении > 1 млн
`[ECON]` · confidence **high** · status **probable** · mechanics: **yes** (taxation)
- **when**: `planet_owned and planet_population < 1000000 and not planet_has_natives`
- **unless**: —
- **then**: `economy.colonist_tax_target = 0`
- **expected**: probe `tax_happiness_margin >= 0` (planned)
- **priority/scope**: 140 / planet
- **source**: STRATEGY-EARLY-GAME.md §Правила; PHost formulas.html §Happiness и Taxation
- **provenance**: project, high, probable, checked: PHost Taxation
- **note**: для аборигенов порога нет — их налог определяется счастьем.

### PB-GEN-ECO-004 — Налог с аборигенов: базовые 6–8%, пока счастье ≥ 70
`[ECON]` · confidence **medium** · status **probable** · mechanics: **yes** (happiness)
- **when**: `planet_has_natives and planet_happiness >= 70`
- **unless**: —
- **then**: `economy.native_tax_target = 6`
- **expected**: probe `tax_happiness_margin >= 0` (planned)
- **priority/scope**: 140 / planet
- **source**: VP_STRAT §налоги (Edward Pukhov); STRATEGY-EARLY-GAME.md §Правила
- **provenance**: 1997+project, medium, probable, checked: PHost Happiness/Taxation
- **note**: инсектоиды дают больше при низком налоге; авиане переносят +5%; аморфов не облагать. Cyborg 20%+, Fascist низко, Fed — двойной доход: это отдельные расовые плейбуки.

### PB-GEN-ECO-005 — База не простаивает: каждый ход что-то строится
`[ECON]` · confidence **high** · status **confirmed** · mechanics: no
- **when**: `base_idle_turns >= 1`
- **unless**: —
- **then**: action `build.cheapest_useful`
- **expected**: probe `base_idle_turns` (planned)
- **priority/scope**: 160 / planet
- **source**: STRATEGY-EARLY-GAME.md §Правила
- **provenance**: project, high, confirmed
- **note**: пока нет ресурсов на Merlin, база строит самый дешёвый полезный корабль.

### PB-GEN-ECO-006 — Merlin не замораживает экономику хаба
`[ECON]` · confidence **high** · status **confirmed** · mechanics: no
- **when**: `fleet_alchemy_count >= 1`
- **unless**: —
- **then**: `economy.merlin_reserve_mode = incremental`
- **expected**: probe `credit_concentration <= 60`
- **priority/scope**: 155 / global
- **source**: STRATEGY-EARLY-GAME.md §Правила
- **provenance**: project, high, confirmed
- **note**: нельзя копить 10 ходов на Merlin, останавливая фабрики/шахты.

### PB-GEN-DEF-001 — Defense posts: только брейкпоинты (HOST)
`[MECH]` · confidence **medium** · status **obsolete** · mechanics: **yes** (ground combat)
- **when**: `planet_owned and planet_defense >= 1`
- **unless**: — (в PHost заменяется override OV-GEN-01)
- **then**: `defense.dp_mode = breakpoints` → action `defense.build_to_breakpoint`
- **expected**: probe `dp_breakpoint_waste == 0` (planned)
- **priority/scope**: 150 / planet
- **source**: VGAPHINT.TXT §II.A
- **provenance**: 1994, medium, **obsolete** для PHost, checked: PHost Ground Combat
- **note**: брейкпоинты 1,3,5,7,13,19,21,25,31,37,41,43,57,61,73… выведены для HOST 3.x (ступенчатые истребители/лучи). В PHost `Defender_rate = GroundDefenseFactor + Planet_defense/20` — непрерывно, брейкпоинтов нет.

### PB-GEN-DEF-002 — Минимум 1 defense post на каждой планете
`[MECH]` · confidence **high** · status **probable** · mechanics: **yes**
- **when**: `planet_owned and planet_defense < 1`
- **unless**: —
- **then**: `defense.dp_mode = minimum` → action `defense.build_to_breakpoint`
- **expected**: `planet_defense >= 1`
- **priority/scope**: 150 / planet
- **source**: VGAPHINT.TXT §II.A
- **provenance**: 1994, high, probable, checked: PHost Ground Combat
- **note**: 1 DP даёт планете щиты; 0 DP — нет.

### PB-GEN-DEF-003 — Настоящая оборона планеты — база с истребителями
`[STRAT]` · confidence **medium** · status **probable** · mechanics: **yes** (combat)
- **when**: `planet_owned and planet_has_base`
- **unless**: —
- **then**: `defense.base_fighter_target = 60` → action `base.stock_fighters`
- **expected**: — (нет пробы на заполненность баз)
- **priority/scope**: 145 / planet
- **source**: VGAPHINT.TXT §II.A
- **provenance**: 1994, medium, probable, checked: PHost Combat
- **note**: база с 60 истребителями делает планету несравнимо крепче, чем DP; DP выше 1 спорны.

### PB-GEN-DEF-004 — Минные поля на точках и маршрутах, мелкими перекрытиями
`[STRAT]` · confidence **high** · status **probable** · mechanics: **yes** (mine hits)
- **when**: `(in_early or in_mid) and threat_level >= 2`
- **unless**: —
- **then**: `defense.mine_policy = chokepoints`, `fleet.roles.minelayer = 1` → action `mission.lay_mines`
- **expected**: probe `minefield_coverage_pct >= 50` (planned)
- **priority/scope**: 160 / global
- **source**: VGAPHINT.TXT §III.B; VGAPHINT.TXT §IV
- **provenance**: 1994, high, probable, checked: PHost Mine Hits
- **note**: несколько малых полей стратегически лучше одного огромного; не «просто дропнуть мины во вражеской территории».

### PB-GEN-LOG-001 — Топливный бюджет: дорога + 20%, если на цели есть дозаправка
`[MECH]` · confidence **high** · status **confirmed** · mechanics: **yes** (movement)
- **when**: `target_is_planet and target_has_fuel`
- **unless**: —
- **then**: `logistics.fuel_margin_pct = 20`, `logistics.round_trip_when_no_refuel = false`
- **expected**: probe `fuel_budget_short_pct <= 5`
- **priority/scope**: 170 / ship
- **source**: STRATEGY-EARLY-GAME.md §Правила
- **provenance**: project, high, confirmed, checked: PHost Movement
- **note**: к неразведанной планете брать по минимуму: на поверхности с вероятностью 99% есть топливо, его можно поднять `beam up fuel`.

### PB-GEN-LOG-002 — Нет дозаправки на цели — резерв туда и обратно
`[MECH]` · confidence **high** · status **confirmed** · mechanics: **yes**
- **when**: `target_is_planet and not target_has_fuel`
- **unless**: —
- **then**: `logistics.fuel_margin_pct = 0`, `logistics.round_trip_when_no_refuel = true`
- **expected**: probe `fuel_budget_short_pct <= 5`
- **priority/scope**: 170 / ship
- **source**: STRATEGY-EARLY-GAME.md §Правила
- **provenance**: project, high, confirmed, checked: PHost Movement
- **note**: состояние планеты к прибытию прогнозировать по формулам PHost, а не эмпирически.

### PB-GEN-LOG-003 — Сухой корабль и ожидание топлива — красный флаг
`[PITFALL]` · confidence **high** · status **confirmed** · mechanics: **yes**
- **when**: `fleet_dry_count > 0`
- **unless**: —
- **then**: `logistics.dry_streak_limit = 3` → action `mission.fuel_recovery`
- **expected**: probe `max_dry_streak <= 10`, probe `dry_fleet_pct <= 20`
- **priority/scope**: 180 / fleet
- **source**: STRATEGY-EARLY-GAME.md §Правила; patterns.json §fuel-dead-end
- **provenance**: project, high, confirmed, checked: PHost Movement
- **note**: «застрял без топлива» = сбой планирования; в идеале миссии ожидания топлива быть не должно.

### PB-GEN-LOG-004 — Танкер — буксир/эскорт, а не спасатель
`[STRAT]` · confidence **high** · status **confirmed** · mechanics: **yes** (towing)
- **when**: `fleet_tanker_count >= 1 and fleet_low_warp_count >= 1`
- **unless**: —
- **then**: action `mission.tow.low_engine_ship`
- **expected**: probe `tanker_wait_max <= 3`, probe `tanker_pair_split_count == 0`
- **priority/scope**: 175 / fleet
- **source**: STRATEGY-EARLY-GAME.md §Правила; patterns.json §tanker-pair-terminal
- **provenance**: project, high, confirmed, checked: PHost Towing
- **note**: танкер на warp 9 буксирует новый Merlin с первыми двигателями к логистическому центру.

### PB-GEN-LOG-005 — Двигатель по классу корабля: разведчик 7, большой фрахтер 9
`[MECH]` · confidence **medium** · status **probable** · mechanics: **yes** (movement)
- **when**: `role_scout or role_colony_freighter or role_freighter`
- **unless**: —
- **then**: `fleet.engine_small_ship = 7`, `fleet.engine_large_freighter = 9` → action `build.engine_for_role`
- **expected**: — (расход топлива виден в матче)
- **priority/scope**: 165 / ship
- **source**: STRATEGY-EARLY-GAME.md §Правила
- **provenance**: project, medium, probable, checked: PHost Movement
- **note**: многоролевой корпус не должен получать скаут-двигатель только потому, что роль scout посчиталась первой. **Спор с VGAPHINT §III.C** («менее Transwarp ничего не стоит»): верно для боевых, не для дешёвых разведчиков.

### PB-GEN-EXP-004 — Терраформеры обязательны: климат к 50°
`[STRAT]` · confidence **high** · status **probable** · mechanics: **yes** (growth/happiness)
- **when**: `planet_owned and planet_climate != 50 and fleet_terraform_count >= 1`
- **unless**: `race == 7`
- **then**: `expansion.terraform_target_climate = 50` → action `terraform.assign`
- **expected**: probe `terraform_climate_avg <= 10` (planned)
- **priority/scope**: 150 / planet
- **source**: STRATEGY-EARLY-GAME.md §Правила; PHost formulas.html §Population Growth
- **provenance**: project+PHost, high, probable, checked: Happiness/Population Growth
- **note**: PHost `Target_temperature = 50` для всех, кроме Crystal с `CrystalsPreferDeserts` (там 100) — поэтому исключение `race == 7`.

### PB-GEN-ECO-007 — В начале игры вкладываться в двигатели и грузоподъёмность
`[ECON]` · confidence **medium** · status **probable** · mechanics: **yes**
- **when**: `in_early`
- **unless**: —
- **then**: `tech.bias = engines`
- **expected**: `tech_avg >= 3` к 15-му ходу
- **priority/scope**: 118 / global
- **source**: VGAPHINT.TXT §I.C
- **provenance**: 1994, medium, probable, checked: PHost Movement
- **note**: «максимизировать производственную мощность» = разведка + грузопоток; максимально доступный engine tech и hull tech под большие фрахтеры.

### Counters/overrides A
- **C-GEN-01** (`threat_level >= 4`, priority 350): `fleet.doctrine = defend`, `defense.mine_policy = chokepoints`, `economy.build_priority = [defense, warship, factories]`, action `mission.lay_mines`. Source: VGAPHINT §I.C («если соседи враждебны, локальная оборона становится главным приоритетом»).
- **OV-GEN-01** (`host_is_phost`, priority 450, `applies_to: rule:PB-GEN-DEF-001`, mode `replace`): `defense.dp_mode = max`. Source: PHost formulas §Ground Combat. В PHost брейкпоинты HOST не действуют.

## 3. Плейбук B: `fed-torp-refit-v0` (Федерация, раса 1)

Доктрина: **torp-refit-attrition** — экономика двойного налога и Super Refit,
конвейер корпусов, Loki против клоакеров, торпеды против тяжёлых целей,
осторожная дипломатия и недопущение двух фронтов.

Факты расы (`RACE_01.TXT §Федерация`, учитываются правилами):
200% налогов; 70% добычи; нет нейтронного танкера; торпедный флот;
Super Refit; Loki (антиклок 10 ly); терраформеры; клонирование;
Fed Crew Bonus (+3 люка носителям, +25 защиты, всё оружие при повреждениях).

Покрытие: 20 правил, early (13) + mid (7), late — заглушка.

### PB-FED-ECO-001 — Налоги: 25% на первом ходу, дальше держать ~60–65 счастья
`[ECON]` · confidence **medium** · status **probable** · mechanics: **yes** (happiness)
- **when**: `in_early and has_base`
- **unless**: —
- **then**: `economy.happy_target = 62`, `economy.tax_policy = balanced`
- **expected**: probe `tax_happiness_margin >= 0` (planned)
- **priority/scope**: 210 / global
- **source**: FEDS.DOC §Playing The Feds
- **provenance**: 1996 HOST 3.2, medium, probable, checked: PHost Happiness/Taxation
- **note**: эвристика «60–65 happy points» выведена для HOST; в PHost пороги 30/70 из формул, цель 62 консервативна и требует калибровки.

### PB-FED-ECO-002 — Базы на лучшей планете кластера, ~200 св. лет между ними
`[ECON]` · confidence **high** · status **confirmed** · mechanics: **yes**
- **when**: `in_early and bases < 2`
- **unless**: `money < 500`
- **then**: `economy.base_priority = high` → action `build.base`
- **expected**: `bases >= 2` к 20-му ходу
- **priority/scope**: 200 / global
- **source**: FEDS.DOC §Playing The Feds; RACE_01.TXT §Федерация
- **provenance**: 1996+PHost, high, confirmed, checked: RACE_01
- **note**: 200% налогов дают двойной доход с тех же кланов; база на Humanoid-планете даёт tech 10 hull.

### PB-FED-ECO-003 — Конвейер Super Refit к лимиту 500 кораблей
`[ECON]` · confidence **high** · status **confirmed** · mechanics: **yes** (Super Refit)
- **when**: `ship_limit_pct >= 0.8`
- **unless**: —
- **then**: `economy.build_priority = [warship, base, tech]` → actions `mission.super_refit`, `base.dump_parts`
- **expected**: probe `ship_limit_refit_queue >= 1` (planned)
- **priority/scope**: 300 / global
- **source**: FEDS.DOC §Playing The Feds; Shaskov fed.html §Solar Federation; RACE_01.TXT §Федерация
- **provenance**: 1996+PHost, high, confirmed, checked: RACE_01 + PHost Super Refit
- **note**: строить дешёвые корпуса с tech-1 двигателями/оружием, к лимиту модернизировать; FC `dmp` возвращает минералы старых деталей. **Конфликт** с PB-GEN-ECO-001 (общий build_priority) разрешается приоритетом 300 > 130.

### PB-FED-MIL-001 — Loki прикрывает ключевые планеты и ходит с тяжёлым кораблём
`[TACT]` · confidence **high** · status **confirmed** · mechanics: **yes** (anti-cloak)
- **when**: `threat_level >= 2 and fleet_escort_count < 2`
- **unless**: `neighbor_race == 2`
- **then**: `fleet.roles.escort = 2`, `fleet.doctrine = hunt` → actions `mission.patrol.loki`, `build.ship_role`
- **expected**: `fleet_escort_count >= 2` к 10-му ходу; probe `role_mismatch_pct`
- **priority/scope**: 230 / fleet
- **source**: FEDS.DOC §Playing The Feds; VGAPHINT.TXT §V.A; RACE_01.TXT §Федерация
- **provenance**: 1994+1996+PHost, high, confirmed, checked: RACE_01
- **note**: Loki не действует на лизардов и саму Федерацию; нужен ≥1 kt топлива и <80% повреждений.

### PB-FED-EXP-001 — Nocturne: разведка и захват планет одним кланом
`[STRAT]` · confidence **medium** · status **probable** · mechanics: no
- **when**: `in_early and fleet_scout_count < 3`
- **unless**: —
- **then**: `fleet.roles.scout = 3` → action `build.ship_role`
- **expected**: `fleet_scout_count >= 3` к 10-му ходу; probe `first_wave_empty_cargo_count`
- **priority/scope**: 215 / fleet
- **source**: FEDS.DOC §Ship notes
- **provenance**: 1996, medium, probable
- **note**: Nocturne дёшев, хорош в раннем бою и для «застолбить» планету одним кланом; следом идёт Nebula с колонистами.

### PB-FED-ECO-004 — Терраформить богатые аборигенами/минералами планеты в тылу
`[ECON]` · confidence **high** · status **probable** · mechanics: **yes** (growth)
- **when**: `planet_owned and (planet_has_natives or planet_mineral_total >= 500) and planet_climate != 50 and fleet_terraform_count >= 2`
- **unless**: `threat_level >= 3 or neighbor_race == 2`
- **then**: action `terraform.assign`
- **expected**: probe `terraform_climate_avg <= 10` (planned)
- **priority/scope**: 220 / planet
- **source**: FEDS.DOC §Ship notes; VGAPHINT.TXT §V.A
- **provenance**: 1996, high, probable, checked: PHost Population Growth
- **note**: пары Bohemian+Eros, подальше от боя (иначе захватят), под Loki. Двойной доход Федерации окупает климат и аборигенов.

### PB-FED-MIL-002 — Против клоакеров: много маленьких мин, край поля вне радиуса лучей врага
`[TACT]` · confidence **high** · status **probable** · mechanics: **yes**
- **when**: `neighbor_race in [3, 4, 5, 7]`
- **unless**: —
- **then**: `defense.mine_policy = edge_management`, `fleet.roles.minelayer = 1` → action `mission.lay_mines`
- **expected**: probe `minefield_coverage_pct >= 50` (planned)
- **priority/scope**: 240 / global
- **source**: FEDS.DOC §Playing The Feds
- **provenance**: 1996, high, probable, checked: PHost Mine Hits
- **note**: держать край поля чуть вне дальности лучей; при приближении врага досыпать поле у него под носом, чтобы он промахнулся тралением.

### PB-FED-MIL-003 — Не ввязываться в бой с носителями, пока нельзя убить носитель
`[TACT]` · confidence **high** · status **probable** · mechanics: **yes** (combat)
- **when**: `neighbor_race in [6, 8] and enemy_fleet_ratio < 1.2`
- **unless**: —
- **then**: `fleet.doctrine = defend`
- **expected**: — (проверяется сценарным тестом)
- **priority/scope**: 245 / global
- **source**: FEDS.DOC §Playing The Feds
- **provenance**: 1996, high, probable, checked: PHost Combat
- **note**: против «строящих в космосе» носителей нельзя легко слить их истребители; лучше отходить с деньгами/supplies и ставить мелкие мины.

### PB-FED-MIL-004 — Thor: операция против носителей, не против базы
`[TACT]` · confidence **high** · status **probable** · mechanics: **yes** (combat/ESB)
- **when**: `enemy_carrier_detected and enemy_fleet_ratio < 1.0`
- **unless**: `threat_level >= 4`
- **then**: `fleet.roles.cruiser = 2`, `fleet.roles.carrier = 1` → action `build.ship_role`
- **expected**: `fleet_cruiser_count >= 2` к 10-му ходу
- **priority/scope**: 250 / fleet
- **source**: FEDS.DOC §Thor; FEDS.DOC §Playing The Feds
- **provenance**: 1996, high, probable, checked: PHost Combat
- **note**: Thor-Thor-Kitty убивает суперноситель; Thor с 1 лучом бесполезен против базы, у которой нет кораблей на орбите. E-S Bonus должен быть включён.

### PB-FED-MIL-005 — ESB включён: Diplomacy как основной военный корабль
`[STRAT]` · confidence **medium** · status **disputed** · mechanics: **yes** (ESB)
- **when**: `esb >= 50`
- **unless**: —
- **then**: `fleet.preferred_warship = diplomacy`, `fleet.roles.cruiser = 3` → action `build.ship_role`
- **expected**: —
- **priority/scope**: 225 / fleet
- **source**: FEDS.DOC §Playing The Feds; FEDS.DOC §Ship notes
- **provenance**: 1996, medium, disputed, checked: PHost Combat
- **note**: при ESB < 50 Missouri лучше (override OV-FED-01). FEDS.DOC прямо оговаривает зависимость от Engine Shield Bonus.

### PB-FED-MIL-006 — Против лизардов: 1500 кланов на ключевых планетах и максимум DP
`[TACT]` · confidence **high** · status **confirmed** · mechanics: **yes** (ground combat)
- **when**: `neighbor_race == 2`
- **unless**: —
- **then**: `planet.garrison_min_clans = 1500`, `defense.dp_mode = max` → actions `planet.set_garrison`, `defense.build_to_breakpoint`
- **expected**: — (проверяется по RST в сценарном тесте)
- **priority/scope**: 260 / global
- **source**: FEDS.DOC §Anti-Lizards; VGAPHINT.TXT §VII.B
- **provenance**: 1994+1996, high, confirmed, checked: PHost Ground Combat
- **note**: при 0 постах 1 лизардский клан убивает 30 кланов, при 100 постах — ~5. Без базы с истребителями DP не спасает, но снижает GA-ratio.

### PB-FED-MIL-007 — Против лизардов: FC базы не совпадает с кораблями, база не на Force Surrender
`[TACT]` · confidence **high** · status **confirmed** · mechanics: **yes** (force surrender)
- **when**: `neighbor_race == 2 and planet_has_base`
- **unless**: `fleet_capital_count >= 1`
- **then**: `defense.base_fc_policy = distinct_from_ships` → action `base.no_force_surrender`
- **expected**: —
- **priority/scope**: 265 / planet
- **source**: FEDS.DOC §Anti-Lizards
- **provenance**: 1996, high, confirmed, checked: PHost Ground Combat
- **note**: иначе лизард забирает базу и все корабли на орбите. ATT на планете допустим только при сильном военном корабле на орбите.

### PB-FED-LOG-001 — Outrider как топливный танкер вместо отсутствующего нейтронного carrier
`[STRAT]` · confidence **high** · status **probable** · mechanics: **yes** (tow)
- **when**: `fleet_fuel_ratio < 0.5 and fleet_tanker_count < 1`
- **unless**: —
- **then**: `fleet.roles.tanker = 1` → actions `build.ship_role`, `mission.tow.low_engine_ship`
- **expected**: probe `dry_fleet_pct <= 20`
- **priority/scope**: 235 / fleet
- **source**: FEDS.DOC §Ship notes; VGAPHINT.TXT §V.A
- **provenance**: 1994+1996, high, probable, checked: PHost Towing
- **note**: у Федерации нет Neutronic Fuel Carrier; Outrider буксируется большим кораблём и отдаёт топливо, при 20 kt отпускается домой.

### PB-FED-ECO-005 — Нейтронный refinery и алхимический корабль в ранней фазе
`[ECON]` · confidence **high** · status **probable** · mechanics: **yes** (alchemy)
- **when**: `in_early and fleet_refinery_count < 1`
- **unless**: —
- **then**: `economy.alchemy_priority = early` → actions `build.refinery_ship`, `build.alchemy_ship`
- **expected**: `fleet_refinery_count >= 1` к 20-му ходу
- **priority/scope**: 210 / global
- **source**: VGAPHINT.TXT §V.A; FEDS.DOC §Playing The Feds
- **provenance**: 1994+1996, high, probable, checked: PHost Alchemy
- **note**: сначала Merlin, потом refinery; держать Merlin дома, пока Nebula/Missouri не отэскортируют его к Bovinoid-планете.

### PB-FED-EXP-002 — Бонус аборигенов и бовиноидов важнее голых минералов (70% добычи)
`[STRAT]` · confidence **high** · status **confirmed** · mechanics: **yes** (mining rate)
- **when**: `planet_has_natives`
- **unless**: —
- **then**: `expansion.target_bias = natives` → action `expansion.colonize.best_utility`
- **expected**: —
- **priority/scope**: 205 / target
- **source**: RACE_01.TXT §Федерация; FEDS.DOC §Playing The Feds
- **provenance**: PHost+1996, high, confirmed, checked: RACE_01
- **note**: 70% добычи компенсируются 200% налогов и аборигенами; источники кредитов важнее шахт.

### PB-FED-MIL-008 — Терраформеры прикрывать Loki, но не на границе с лизардами
`[TACT]` · confidence **high** · status **probable** · mechanics: **yes**
- **when**: `fleet_terraform_count >= 1`
- **unless**: `neighbor_race == 2`
- **then**: `fleet.roles.escort = 1` → action `mission.patrol.loki`
- **expected**: probe `loki_escort_pct >= 50` (planned)
- **priority/scope**: 225 / fleet
- **source**: FEDS.DOC §Ship notes
- **provenance**: 1996, high, probable, checked: RACE_01
- **note**: лизарды имунны к Loki, поэтому там эскорт бесполезен и терраформеры держатся в тылу.

### PB-FED-DIP-001 — Выбирать друзей: рефит/Loki/терраформеры нужны всем; избегать двух фронтов
`[DIP]` · confidence **medium** · status **probable** · mechanics: no
- **when**: `in_early or in_mid`
- **unless**: `neighbor_race in [2, 4]`
- **then**: `diplomacy.stance = friendly` → action `diplomacy.offer.refit`
- **expected**: —
- **priority/scope**: 200 / diplomacy
- **source**: VP_ST01.M01 §Федерация; FEDS.DOC §Playing The Feds
- **provenance**: 1996+1999, medium, probable
- **note**: Федерация может позволить себе выбирать друзей: её дружба нужна всем. Лизарду от Феда ничего не нужно, с фашистом сложнее договориться.

### PB-FED-MIL-009 — Против птиц: Loki под эскортом и мелкие минные поля
`[TACT]` · confidence **high** · status **probable** · mechanics: **yes**
- **when**: `neighbor_race == 3`
- **unless**: —
- **then**: `fleet.roles.escort = 2`, `defense.mine_policy = chokepoints` → actions `mission.patrol.loki`, `mission.lay_mines`
- **expected**: probe `loki_escort_pct` (planned)
- **priority/scope**: 255 / global
- **source**: FEDS.DOC §Anti-Birds; VGAPHINT.TXT §V.C
- **provenance**: 1994+1996, high, probable, checked: PHost Mine Hits
- **note**: птицы клоачат почти всё; Loki деклоачит в 10 ly; мелкие поля ловят неожиданно.

### PB-FED-MIL-010 — Бить Борга рано: он зависим от tech 10 hull и минералов
`[TACT]` · confidence **medium** · status **probable** · mechanics: **yes** (combat)
- **when**: `neighbor_race == 6 and turn <= 30`
- **unless**: — (при threat_level >= 4 отключается override OV-FED-02)
- **then**: `fleet.doctrine = raid` → action `build.ship_role`
- **expected**: — (успех измеряется партией)
- **priority/scope**: 250 / global
- **source**: FEDS.DOC §Anti-Borg
- **provenance**: 1996, medium, probable, checked: PHost Combat
- **note**: ранние Ark/Diplo могут брать FireCloud и планеты; Bio опасен в позднем тоннельном бою.

### PB-FED-MIL-011 — При атаке двигаться по своим минным полям и сначала разведать
`[TACT]` · confidence **medium** · status **probable** · mechanics: **yes** (mine hits)
- **when**: `doctrine_is_offensive and own_minefield_near_path`
- **unless**: —
- **then**: action `movement.via_own_mines`
- **expected**: —
- **priority/scope**: 180 / ship
- **source**: VP_ST01.M01 §Федерация
- **provenance**: 1999, medium, probable, checked: PHost Mine Hits
- **note**: подрыв на мине для Федерации фатален: «по дороге» не отремонтироваться; без разведки не соваться.

### Counters/overrides B
- **C-FED-01** (`neighbor_race == 2`, priority 350): `fleet.doctrine = defend`, `defense.mine_policy = chokepoints`, `fleet.roles.minelayer = 2`, action `mission.lay_mines`. Source: FEDS.DOC §Anti-Lizards, VGAPHINT §VII.B.
- **C-FED-02** (`ship_limit_pct >= 0.9`, priority 360): `fleet.doctrine = siege`, `economy.build_priority = [warship, tech, base]`, action `mission.super_refit`. Source: FEDS.DOC §Playing The Feds.
- **OV-FED-01** (`esb < 50`, priority 450, `applies_to: rule:PB-FED-MIL-005`, mode `replace`): `fleet.preferred_warship = missouri`, `fleet.roles.capital = 2`, action `build.ship_role`. Source: FEDS.DOC.
- **OV-FED-02** (`threat_level >= 4`, priority 460, `applies_to: rule:PB-FED-MIL-010`, mode `disable`): отключает раннюю агрессию против Борга. Source: FEDS.DOC §Playing The Feds.

## 4. Сводка, противоречия и пробелы

### 4.1. Состав
| Плейбук | Правил | Раса/фаза | Статусы | Механика-зависимых |
|---|---:|---|---|---:|
| `gen-early-econ-v0` | 20 | general, early+mid | 8 confirmed, 10 probable, 1 disputed, 1 obsolete | 16 |
| `fed-torp-refit-v0` | 20 | race 1, early+mid | 6 confirmed, 13 probable, 1 disputed | 18 |
| **Итого** | **40** | 2 плейбука | — | **34** |

Покрытие целей: `economy` 21, `expand` 14, `defend` 11, `fleet` 6, `deny` 3,
`survive` 3, `diplomacy` 1. Поздняя фаза (`late`) правилами не покрыта.

### 4.2. Противоречия источников
1. **Число шахт**: 50 (VP_STRAT) vs 75–100 (VGAPHINT) vs 100+ (STRATEGY-EARLY-GAME). Причина: разные оценки налогового штрафа; в PHost счастье зависит от `(Mines+Factories)/300`. Статус: `disputed`, нужна симуляция.
2. **Налоги**: FEDS.DOC «25% → 60–65 счастья» vs VP_STRAT «6–8% с аборигенов» vs STRATEGY-EARLY-GAME «колонистам только >1 млн». Не обязательно противоречат (разные популяции и расы), но их нужно свести в один расчёт налога.
3. **Двигатели**: VGAPHINT «менее Transwarp ничего не стоит» vs STRATEGY-EARLY-GAME «скаутам двигатель 7». Верно для разных классов кораблей.
4. **Федерация**: VGAPHINT (1994) «в долгую Федерация проигрывает без топливных носителей» vs FEDS.DOC (1996) «при ESB Federation сильна». Зависит от версии HOST и настроек.
5. **Птицы**: VGAPHINT «самая сильная раса» vs FEDS.DOC «птицы не серьёзная угроза Феду, если не халатность». Матчап и эпоха.
6. **DP-брейкпоинты**: HOST-специфичны; в PHost `Planet_defense/20` непрерывно → `obsolete`.
7. **Терраформ 50°**: верно для обычных рас; Crystal целится в 100° при `CrystalsPreferDeserts`.
8. **Super Refit vs обычная стройка**: FEDS.DOC оптимизирует лимит 500 кораблей; в играх с меньшим лимитом ценность ниже.

### 4.3. Пробелы
- Правил для `late`-фазы нет (заглушка), как и для фаз дипломатии/победы.
- 34 из 40 правил механика-зависимы; большинство проверено только по наличию формулы, а не по численному эффекту.
- Нет проб для экономики, обороны, терраформа, рефита, гарнизона: предложены `probe_gaps` в `playbooks-v0.json` (10 новых проб).
- Не использованы: FIDO echo (128 МБ, самый глубокий слой), The Planeteer 1–8 (нужен WinHelp-декодер), OTC-отчёты, полные VPL3-секции 01–11 из эхи. v0 собран из «быстрого слоя».
- Почти нет правил про бой на уровне конкретных кораблей (какой корпус против кого) — это отдельный большой плейбук.
- `RACE_02..11.TXT` не разобраны в правила; для Федерации взяты только факты `RACE_01`.

## 5. Что нужно для Stage 3 (реализация слоя)

1. **`vgap_bot/playbook.py`**: dataclass-модель (Playbook/Rule/Counter/Effect/Binding/Feature), строгий загрузчик в стиле `strategy.py`, JSON Schema (`strategy-playbook.schema.json`) и ошибка на неизвестное поле, как `StrategyError`.
2. **FeatureProvider**: вычисление расширенных features из `World`/RST/TRN/decision-лога; object-scope (`planet_*`, `ship_*`, `target_*`) через явный итератор объектов; реестр типов и источников.
3. **RuleEngine**: переиспользовать `parse_expression`; добавить state book (`for_turns`, `cooldown`), сортировку по `(priority, scope_rank, specificity, id)`, `emitted_by`-трассировку в `Decision.rule_ref`, запись проигравших правил и причины.
4. **Compiler** `playbook → StrategyProfile`: маппинг policy targets на `economy/fleet/diplomacy` фазы, counters → profile counters; `planned`-эффекты не компилируются, а перечисляются в отчёте.
5. **Validator CLI** `python -m vgap_bot.playbook validate <file> --fuzz --seed N --samples M --report out.json`: L0–L4 из `PLAYBOOK-SCHEMA.md §10`, детерминированный fuzz и пороги приёмки.
6. **Новые пробы** в `bots/tools/pattern_probes.py` (и `MEASUREMENT.md`): `planet_factories_avg`, `tax_happiness_margin`, `dp_breakpoint_waste`, `minefield_coverage_pct`, `terraform_climate_avg`, `ship_limit_refit_queue`, `fuel_margin_violations`, `loki_escort_pct`, `base_idle_turns`, `colony_kit_shortfall`.
7. **Golden-фикстуры**: один early-Fed RST-архив и один general mid, ожидаемые срабатывания/политики, прогон в арене.
8. **Кросс-плейбучная валидация конфликтов**: `conflicts_with` может ссылаться на правило из общего плейбука (например PB-FED-ECO-003 ↔ PB-GEN-ECO-001); нужен слой «general + race» и явный порядок.
9. **Решение спорных мест**: шахты (50/75/100), налоговая эвристика Федерации, DP-режим HOST/PHost, ценность Super Refit при малом лимите кораблей — через формулы PHost и симуляции, а не вкус.
10. **Расширение корпуса**: FIDO echo → FTS5, The Planeteer 1–8 после декодера, OTC-отчёты; каждая выжимка проходит `provenance` и L2.
