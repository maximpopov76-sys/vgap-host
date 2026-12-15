# CORPUS-RULES-v1: кандидаты правил из корпуса DOS_F

Дата: 2026-12-15. Статус: **draft / Stage 3F** (кандидаты, не включены в `playbooks-v0.json`).
Автор: исследовательский субагент (ветка `feature/jev-0.2`, без push).

Связанные документы: `SOURCE-INVENTORY.md`, `PLAYBOOK-SCHEMA.md`, `DERIVED-RULES-v0.md`, `playbooks-v0.json`, `PLAYBOOK-SHADOW-SURVEY.md`, `PLAYBOOK-CODE-AUDIT.md`, `PLAYBOOK-OBJECT-TARGETS.md`, `PLAYBOOK-POLICY-FIELDS.md`, `../STRATEGY-KNOWLEDGE-BASE.md`.
Машиночитаемая версия: `corpus-rules-v1.json` (31 кандидат, формат `corpus-rules-candidates/1`).

## 1. Метод и ограничения

- Сырьё читалось из `/home/max/DOS_F` только через уже распакованные/подготовленные копии в `/tmp/opencode/strategy-sources/` (`vf_utf8/`, `otc/`, `shaskov/`, `pln*`, `feds/` и др.). В репозиторий ничего не копировалось.
- Матчи PHost/JEV не запускались. Код/тесты/`playbooks-v0.json` не менялись.
- FIDO-эхи (128 МБ, 76771 сообщений JAM 1995–2006) **не читались** целиком: для полноценной выборки нужен тематический парсер по JAM/subject (в инвентаре уже есть указание на `parse_jam.py` в `/tmp`; в этой сессии не использовался). Это главный незакрытый объём.
- Planeteer PDF/TXT (PLN09/10) и большинство Shaskov HTML-страниц в этой сессии глубоко не разобраны (Shaskov `tactics.html` открыт как индекс ссылок). OTC-отчёты просмотрены только поверхностно (keyword scan; BORG длинный и плохо пригоден для быстрого извлечения без чистки).
- Правила — **краткие пересказы** с атрибуцией (файл/секция/автор/год где виден). Длинные цитаты не копировались.

## 2. Что реально прочитано (покрытие)

| Источник | Объём | Что извлечено |
|---|---:|---|
| `vf_utf8/VP_STRAT.txt` | 235 строк | налоговый цикл 97% (exploit), начальная колонизация 2 медиума, налоговые нюансы по расам/аборигенам, tow ID/PHOST замечание, боевые нюансы |
| `vf_utf8/VP_MINES.txt` | 206 строк | вероятность подрыва по ly, перекрытие полей, web 5%, шторм скрывает/блокирует свип (HOST), выкладка в центр поля |
| `vf_utf8/VP_CLOAC.txt` | 131 строк | условия срыва cloak, Loki 10ly (Fed/Lizard иммунны), анти-клок меры, web против клокеров |
| `vf_utf8/VP_BATTL.txt` | 116 строк | порядок боя FC/AV, XA intercept-attack, left-win syndrome (HOST), отличия PHOST |
| `vf_utf8/VP_NATIV.txt` | 141 строк | типы аборигенов/правительств, бонусы (supplies/mining/tax/tech10), формулы роста/счастья |
| `vf_utf8/VP_ALLIA.txt` | 296 строк (skim) | ffX/eeX, PHOST allies levels/commands |
| `vf_utf8/VP_ORDER.FAQ.txt` | 193 строки (skim) | порядок фаз HOST/PHOST |
| `vf_utf8/VP_ST02A.txt` (Lizard) | 71 строка | LCC ground assault/cloak, hiss+Eros+bases, mine tricks, anti-Gorbie |
| `vf_utf8/VP_ST03A.txt` (Bird) | 49 строк | Super Spy кража ресурсов/FC, bum |
| `vf_utf8/VP_ST04A.txt` (Fascist) | 211 строк | pillage тактика/ограничения, GD trap, рейдовая дисциплина |
| `vf_utf8/VP_ST05A.txt` (Privateer) | 223 строки | rob+tow захват, анти-privateer манёвры, ловушки |
| `vf_utf8/VP_ST06A.txt` (Borg) | 71 строка | Biocide приоритет, не строить Annihilation, Merlin/Refinery, Firecloud tow/chunnel |
| `vf_utf8/VP_ST07A.txt` (Crystal) | 87 строк | web-подступы, 1-torp web, ловушка/взрыв, web drain 25kt |
| `vf_utf8/VP_ST08.M01.txt` (Robot) | 224 строки (частично) | Cat's Paw минёр/тягач, Merlin+Refinery, экономика |
| `vf_utf8/VP_ST09.M01.txt` (Empire) | ~300 строк просмотрено | нет блицкрига SSD, экономика, Gorbie+supplies против мин, dark sense |
| `shaskov/tactics.html` | индекс | только ссылки (Donovan Fed guide, Bird guide, Crystal guide и т.д., не скачаны в этой сессии) |
| `otc/BORG.txt` | keyword scan | полезных формализуемых правил быстро не извлечено |

Итого: **14 текстовых VPL3-файлов прочитано/просмотрено** (плюс 2 skim + индекс Shaskov + поверхностный OTC scan). FIDO JAM/Planeteer/остальной Shaskov — не покрыты.

## 3. Сводка кандидатов

- Всего кандидатов: **31** (IDs `PB-*-*-101+`, коллизий с v0 нет).
- Готовы на существующих features/targets/actions (можно формализовать почти сразу): **14**.
- Требуют новых features/targets/actions/probes: **14** (включая race-specific миссии).
- Гипотезы/низкая уверенность/host-specific/disputed: **3**.

### 3.1 Готовые на существующих фичах
- `PB-GEN-MIN-101` [strategic/global] Перекрывающиеся минные поля эффективнее одного большого (conf=high, probable)
- `PB-GEN-CLK-101` [mechanic/global] Клокер уязвим: урон >1%, нет топлива, Loki в 10 ly (кроме Fed/Lizard), ионный шторм (conf=high, confirmed)
- `PB-GEN-NAT-101` [economic/target] Бовиноидов и рептилоидов на ценной планете ценить выше: supplies/двойная добыча (conf=high, confirmed)
- `PB-GEN-EXP-101` [strategic/fleet] Двухсредний колонизационный конвейер: кланы первым, supplies+MC вторым (conf=medium, probable)
- `PB-GEN-LOG-101` [pitfall/fleet] Не рассчитывать на tow-победу по ID без учёта PHOST правил тяги (conf=medium, disputed)
- `PB-BRG-ECO-101` [economic/global] Борг: ранний Merlin и Refinery из-за нехватки дюраниума/нейтрония (conf=high, probable)
- `PB-BRG-MIL-101` [strategic/fleet] Борг: Biocide — основной боевой корабль; не строить Annihilation (conf=medium, probable)
- `PB-CRY-DEF-101` [tactical/global] Кристалл: минировать дальние подступы малыми web-полями (1 торпеда) (conf=high, probable)
- `PB-CRY-MIL-101` [pitfall/global] Кристалл: цель web — урон/остановка при взрыве, а не вечное удержание корабля (conf=medium, probable)
- `PB-ROB-ECO-101` [economic/global] Робот: Merlin+Refinery и непрерывный рост экономики; топливо/дюраний в дефиците (conf=high, probable)
- `PB-ROB-MIL-101` [strategic/fleet] Робот: Cat's Paw — минёр/буксир, не основной боевой корабль (conf=high, probable)
- `PB-EMP-ECO-101` [economic/global] Империя: не делать ранний SSD-блиц, сначала экономика и базы (conf=medium, probable)
- `PB-GEN-ECO-101` [mechanic/global] Не строить шахты/фабрики выше налогово-безопасного лимита без запаса счастья (conf=medium, probable)
- `PB-GEN-CLK-102` [tactical/global] Web mines ловят клокеры с шансом 5%/ly независимо от cloak (conf=high, confirmed)

### 3.2 Требуют новых features/targets/actions
- `PB-GEN-NAT-102` [economic/planet] Авиане позволяют сверхналог: +10 к счастью аборигенов каждый ход — feature `planet_native_type` ready (Stage 4F); правило остаётся кандидатом
- `PB-GEN-NAT-103` [pitfall/planet] Аморфных не облагать налогом: они не платят и едят колонистов — feature `planet_native_type` ready (Stage 4F); правило остаётся кандидатом
- `PB-GEN-NAT-104` [economic/planet] Инсектоиды платят двойной налог — можно повышать налоговый доход осторожно — feature `planet_native_type` ready (Stage 4F); правило остаётся кандидатом
- `PB-GEN-NAT-105` [strategic/planet] Планета с tech-дающими аборигенами приоритетна под базу — feature `planet_native_type` ready (Stage 4F); правило остаётся кандидатом
- `PB-LIZ-GRD-101` [tactical/fleet] Лизард: LCC с кланами в клоке захватывает слабые планеты (30:1 ground bonus) — new action/feature
- `PB-LIZ-MIL-101` [economic/global] Лизард: строить базы и Eros для hiss дохода — new action/feature
- `PB-BRD-INT-101` [strategic/fleet] Птицы: Super Spy ворует ресурсы с незащищённой планеты при известном FC — new action/feature
- `PB-GEN-DEF-101` [pitfall/planet] Менять FC планет при угрозе Super Spy/bum-кражи — new action/feature
- `PB-FAS-MIL-101` [strategic/fleet] Фашист: pillage богатые тыловые планеты, не добивая население до нуля — new action/feature
- `PB-FAS-MIL-103` [pitfall/fleet] Фашист: не показывать один и тот же клоачник два хода подряд; не ходить одним кораблём — new action/feature
- `PB-PRV-MIL-101` [tactical/fleet] Приватир: rob+ tow — один грабит топливо, второй уводит цель — new action/feature
- `PB-PRV-LOG-101` [pitfall/ship] Против приватиров не ходить предсказуемым прямым маршрутом к планете — new action/feature
- `PB-EMP-MIL-101` [tactical/fleet] Империя: Gorbie идёт с запасом supplies для прохода по минным полям — new action/feature
- `PB-GEN-MIL-101` [pitfall/fleet] После боя у повреждённого победителя пушки могут быть разряжены — new action/feature

### 3.3 Гипотезы / спорные / host-specific
- `PB-GEN-MIN-102` — В ионном шторме минные поля не видны и не свипаются (кроме колонистов) (disputed, medium)
- `PB-LIZ-DEF-101` — Лизард: против минных полей использовать RD blink (cloak/sweep) на буксире (hypothesis, low)
- `PB-FAS-MIL-102` — Фашист: Glory Device ловушка с 1kt топлива, warp9, intercept, FC pop (disputed, medium)

## 4. Кандидаты (кратко)

| ID | Race/общ | Фаза | Что делает | Готовность | Источник |
|---|---|---|---|---|---|
| `PB-GEN-MIN-101` | GEN | early/mid | Перекрывающиеся минные поля эффективнее одного большого | ready | VP_MINES.txt (VPL3 FAQ, FIDO echo) §перекрытие полей/сетки; Alex Ivlev 2:5002/2, 1998; VGA |
| `PB-GEN-MIN-102` | GEN | mid | В ионном шторме минные поля не видны и не свипаются (кроме колонистов) | hypothesis | VP_MINES.txt §ion storm (John Matvievsky 2:5040/15, FIDO VGA.PLANETS); VP_CLOAC.txt упомин |
| `PB-GEN-CLK-101` | GEN | mid/late | Клокер уязвим: урон >1%, нет топлива, Loki в 10 ly (кроме Fed/Lizard), ионный шторм | ready | VP_CLOAC.txt (VPL3 FAQ, date 15.04.99) §§Корабли-невидимки/Борьба с клокерами |
| `PB-GEN-NAT-101` | GEN | early/mid | Бовиноидов и рептилоидов на ценной планете ценить выше: supplies/двойная добыча | ready | VP_NATIV.txt (VPL3 FAQ, date 25.11.97) §§Bovinoid/Reptilian; RACE_01.TXT Fed 70% mining ко |
| `PB-GEN-NAT-102` | GEN | mid/late | Авиане позволяют сверхналог: +10 к счастью аборигенов каждый ход | feature ready, rule candidate | VP_NATIV.txt §Avian; VP_STRAT.txt (Edward Pukhov 2:5070/666) о налогах по типам аборигенов |
| `PB-GEN-NAT-103` | GEN | mid/late | Аморфных не облагать налогом: они не платят и едят колонистов | feature ready, rule candidate | VP_NATIV.txt §Amorphous; VP_STRAT.txt (Edward Pukhov) налоговые рекомендации |
| `PB-GEN-NAT-104` | GEN | mid/late | Инсектоиды платят двойной налог — можно повышать налоговый доход осторожно | feature ready, rule candidate | VP_NATIV.txt §Insectoid (двойная сумма налога на процент); VP_STRAT.txt налоговые советы |
| `PB-GEN-NAT-105` | GEN | early/mid | Планета с tech-дающими аборигенами приоритетна под базу | feature ready, rule candidate | VP_NATIV.txt §§Humanoid/Amphibian/Ghipsoldal/Siliconoid (tech 10 hull/beam/engine/torp при |
| `PB-GEN-EXP-101` | GEN | early/mid | Двухсредний колонизационный конвейер: кланы первым, supplies+MC вторым | ready | VP_STRAT.txt (Tim Palamarchuk 2:5040/36) §начальная колонизация: два медиума с разницей в  |
| `PB-GEN-LOG-101` | GEN | mid/late | Не рассчитывать на tow-победу по ID без учёта PHOST правил тяги | ready | VP_STRAT.txt (Dmitry Subbotin 2:5020/308.28) §tow; PHost formulas doc mention in source co |
| `PB-LIZ-GRD-101` | LIZ | early/mid | Лизард: LCC с кланами в клоке захватывает слабые планеты (30:1 ground bonus) | new feature/action | VP_ST02A.txt (VPL3 FAQ: Max Masyutin 2:469/38.12, Alexander Sessa 2:464/36, Vladimir Posdn |
| `PB-LIZ-MIL-101` | LIZ | early/mid | Лизард: строить базы и Eros для hiss дохода | new feature/action | VP_ST02A.txt (Max Masyutin): 'Строй как можно больше баз, на базах строй Eros Researcher'ы |
| `PB-LIZ-DEF-101` | LIZ | mid/late | Лизард: против минных полей использовать RD blink (cloak/sweep) на буксире | hypothesis | VP_ST02A.txt (Max Masyutin) про Reptile Destroyer warp2 + тяжелые лучи, tow LCC, cloak/min |
| `PB-BRD-INT-101` | BRD | mid | Птицы: Super Spy ворует ресурсы с незащищённой планеты при известном FC | new feature/action | VP_ST03A.txt (Mike Ipatow 2:5080/12) про Super Spy/beam up/bum код; Shaskov bird.html/tact |
| `PB-GEN-DEF-101` | GEN | mid/late | Менять FC планет при угрозе Super Spy/bum-кражи | new feature/action | VP_ST03A.txt (Mike Ipatow): после первого случая противник привыкает менять FC; Super Spy  |
| `PB-FAS-MIL-101` | FAS | mid | Фашист: pillage богатые тыловые планеты, не добивая население до нуля | new feature/action | VP_ST04A.txt (Edward Pukhov 2:5070/666) §Действия фашистов/пиладж; советы по выбору густон |
| `PB-FAS-MIL-102` | FAS | mid/late | Фашист: Glory Device ловушка с 1kt топлива, warp9, intercept, FC pop | hypothesis | VP_ST04A.txt (Alexander Rybak 2:5020/791) §Glory; обсуждение pop/intercept/1kt/warp9 |
| `PB-FAS-MIL-103` | FAS | mid | Фашист: не показывать один и тот же клоачник два хода подряд; не ходить одним кораблём | new feature/action | VP_ST04A.txt (Edward Pukhov) §Способы противодействия фашистов на рейде: не показывать кло |
| `PB-PRV-MIL-101` | PRV | mid | Приватир: rob+ tow — один грабит топливо, второй уводит цель | new feature/action | VP_ST05A.txt (Edward Pukhov 2:5070/666) §Подготовка/Обезоруживание и захват; rob+отход+tow |
| `PB-PRV-LOG-101` | PRV | early/mid | Против приватиров не ходить предсказуемым прямым маршрутом к планете | new feature/action | VP_ST05A.txt (Edward Pukhov) §Противодействия: не ходить предсказуемыми маршрутами, не зах |
| `PB-BRG-ECO-101` | BRG | early/mid | Борг: ранний Merlin и Refinery из-за нехватки дюраниума/нейтрония | ready | VP_ST06A.txt (Michael Sakai 2:5020/868) §Borg: Merlin нужен, Refinery тоже; нехватка нейтр |
| `PB-BRG-MIL-101` | BRG | mid | Борг: Biocide — основной боевой корабль; не строить Annihilation | ready | VP_ST06A.txt (Michael Sakai) 'Annihilation ... не использовать. ... Biocide - главный и ед |
| `PB-CRY-DEF-101` | CRY | early/mid | Кристалл: минировать дальние подступы малыми web-полями (1 торпеда) | ready | VP_ST07A.txt (John Matvievsky 2:5040/6.25; Vano Opulsky 2:463/246) о дальних подступах, 10 |
| `PB-CRY-MIL-101` | CRY | mid/late | Кристалл: цель web — урон/остановка при взрыве, а не вечное удержание корабля | ready | VP_ST07A.txt (John Matvievsky): 'Страшен _взрыв_ вражеского корабля в вебах, а не нахожден |
| `PB-ROB-ECO-101` | ROB | early/mid | Робот: Merlin+Refinery и непрерывный рост экономики; топливо/дюраний в дефиците | ready | VP_ST08.M01.txt (Mikhail Markeev, michael@opsb.ru) стратегия Робота: Merlin нужен, Refiner |
| `PB-ROB-MIL-101` | ROB | mid | Робот: Cat's Paw — минёр/буксир, не основной боевой корабль | ready | VP_ST08.M01.txt (Mikhail Markeev): Cat's Paw — только миноукладчик и тягач, не боец |
| `PB-EMP-ECO-101` | EMP | early/mid | Империя: не делать ранний SSD-блиц, сначала экономика и базы | ready | VP_ST09.M01.txt (Igor Shashkov, трактат об Эвилах) §§Блицкриги противопоказаны/Правильное  |
| `PB-EMP-MIL-101` | EMP | mid | Империя: Gorbie идёт с запасом supplies для прохода по минным полям | new feature/action | VP_ST09.M01.txt (Igor Shashkov): Gorbie получает не более 10% за подрыв, иметь supplies на |
| `PB-GEN-ECO-101` | GEN | early/mid | Не строить шахты/фабрики выше налогово-безопасного лимита без запаса счастья | ready | VP_NATIV.txt: 'Каждые 170 шахт и/или фабрик для аборигенов и 240 для колонистов снижают на |
| `PB-GEN-MIL-101` | GEN | mid | После боя у повреждённого победителя пушки могут быть разряжены | new feature/action | VP_STRAT.txt (Michael Sakai 2:5020/868): после победы при защите <100% пушки разряжены и д |
| `PB-GEN-CLK-102` | GEN | mid/late | Web mines ловят клокеры с шансом 5%/ly независимо от cloak | ready | VP_CLOAC.txt §§Web Mines; VP_MINES.txt §web probability 5% |

## 5. Детали по важным кандидатам (provenance/риски)

### PB-GEN-MIN-101 — Перекрывающиеся минные поля эффективнее одного большого
- kind/scope/priority: `strategic` / `global` / `165`
- when: `(in_early or in_mid) and threat_level >= 2`
- unless: `None`
- then.set: `{"defense.mine_policy": "chokepoints", "fleet.roles.minelayer": 1}`
- then.actions: `['mission.lay_mines']`
- expected: `[{"probe": "minefield_coverage_pct", "op": ">=", "value": 50}]`
- source: VP_MINES.txt (VPL3 FAQ, FIDO echo) §перекрытие полей/сетки; Alex Ivlev 2:5002/2, 1998; VGAPHINT.TXT §III.B/IV
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['PHost Mine Hits']
- notes: Уточняет PB-GEN-DEF-004: вероятность подрыва считается отдельно по каждому полю за каждый пройденный ly, поэтому несколько малых/перекрывающихся полей дают больше попыток подрыва чем одно большое; web=5%/ly. Не копируем расчёты дословно.

### PB-GEN-MIN-102 — В ионном шторме минные поля не видны и не свипаются (кроме колонистов)
- kind/scope/priority: `pitfall` / `global` / `155`
- when: `in_mid and threat_level >= 2`
- unless: `None`
- then.set: `{"defense.mine_policy": "chokepoints"}`
- then.actions: `['mission.lay_mines']`
- expected: `[{"probe": "minefield_coverage_pct", "op": ">=", "value": 50}]`
- source: VP_MINES.txt §ion storm (John Matvievsky 2:5040/15, FIDO VGA.PLANETS); VP_CLOAC.txt упоминание шторма
- provenance: confidence=medium, status=disputed, mechanics_dependent=True, checked_against=['HOST behavior note in VP_MINES']
- notes: HOST: при storm hide mines=yes поля невидимы/несвипаемы; колонисты могут свипать файтерами в шторме, но web в шторме обычно не свипается. В PHost поведение может отличаться — нужна проверка настроек матча. Правило скорее как предостережение/доктрина, не прямой action.

### PB-GEN-CLK-101 — Клокер уязвим: урон >1%, нет топлива, Loki в 10 ly (кроме Fed/Lizard), ионный шторм
- kind/scope/priority: `mechanic` / `global` / `235`
- when: `neighbor_race in [3,4,5,7,10] or threat_level >= 3`
- unless: `None`
- then.set: `{"defense.mine_policy": "chokepoints", "fleet.roles.escort": 1}`
- then.actions: `['mission.lay_mines', 'mission.patrol.loki']`
- expected: `[{"probe": "loki_escort_pct", "op": ">=", "value": 50}]`
- source: VP_CLOAC.txt (VPL3 FAQ, date 15.04.99) §§Корабли-невидимки/Борьба с клокерами
- provenance: confidence=high, status=confirmed, mechanics_dependent=True, checked_against=['PHost cloak/Loki rules, RACE_01 notes']
- notes: Уточняет анти-клок доктрину: Loki действует в радиусе 10 ly до и после движения; Fed (1) и Lizard (2) иммунны. GD по клокеру в той же точке; web ловит клокеров (5%). Для бота это прежде всего стимул держать Loki/mines против cloaker-рас.

### PB-GEN-NAT-101 — Бовиноидов и рептилоидов на ценной планете ценить выше: supplies/двойная добыча
- kind/scope/priority: `economic` / `target` / `145`
- when: `planet_has_natives and (in_early or in_mid)`
- unless: `planet_natives_population < 100`
- then.set: `{"expansion.target_bias": "natives"}`
- then.actions: `['expansion.colonize.best_utility']`
- expected: `[]`
- no_probe_reason: Нет пробы ценности/типа аборигенов в owned-planets и привязки к добыче/ supplies; нужен native_type feature.
- source: VP_NATIV.txt (VPL3 FAQ, date 25.11.97) §§Bovinoid/Reptilian; RACE_01.TXT Fed 70% mining контекст
- provenance: confidence=high, status=confirmed, mechanics_dependent=True, checked_against=['PHost formulas/spec behavior implied by native types']
- notes: Bovinoid: 100 кланов дают 1 supply/ход (нужен 1 клан колониста на supply). Reptilian: >=100 кланов удваивают добычу. Это усиливает PB-FED-EXP-002, но применимо и к другим расам.

### PB-GEN-NAT-102 — Авиане позволяют сверхналог: +10 к счастью аборигенов каждый ход
- kind/scope/priority: `economic` / `planet` / `142`
- when: `planet_has_natives and planet_happiness >= 70`
- unless: `None`
- then.set: `{"economy.native_tax_target": 11}`
- then.actions: `['economy.tax.growth']`
- expected: `[{"probe": "tax_happiness_margin", "op": ">=", "value": 0}]`
- source: VP_NATIV.txt §Avian; VP_STRAT.txt (Edward Pukhov 2:5070/666) о налогах по типам аборигенов
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['PHost Happiness/Taxation']
- notes: Нужен native_type feature (avian). Без него правило нельзя безопасно применять ко всем native-планетам; поэтому в текущей модели это кандидат с новой фичей. Число 11% — ориентир из источника, требует калибровки под PHost.

### PB-GEN-NAT-103 — Аморфных не облагать налогом: они не платят и едят колонистов
- kind/scope/priority: `pitfall` / `planet` / `150`
- when: `planet_has_natives and planet_population > 0`
- unless: `None`
- then.set: `{"economy.native_tax_target": 0}`
- expected: `[{"probe": "tax_happiness_margin", "op": ">=", "value": 0}]`
- source: VP_NATIV.txt §Amorphous; VP_STRAT.txt (Edward Pukhov) налоговые рекомендации
- provenance: confidence=high, status=confirmed, mechanics_dependent=True, checked_against=['PHost native mechanics']
- notes: Требует native_type==amorphous. Amorphous съедают колонистов (5/20/40 за ход в зависимости от счастья) и не платят налогов; налог бессмысленен. Нужна feature planet_native_type.

### PB-GEN-NAT-104 — Инсектоиды платят двойной налог — можно повышать налоговый доход осторожно
- kind/scope/priority: `economic` / `planet` / `141`
- when: `planet_has_natives and planet_happiness >= 70`
- unless: `None`
- then.set: `{"economy.native_tax_target": 8}`
- then.actions: `['economy.tax.growth']`
- expected: `[{"probe": "tax_happiness_margin", "op": ">=", "value": 0}]`
- source: VP_NATIV.txt §Insectoid (двойная сумма налога на процент); VP_STRAT.txt налоговые советы
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['PHost Taxation/Happiness']
- notes: Требует native_type==insectoid. Базовая ставка всё равно ограничена счастьем; использовать growth/max с контролем tax_happiness_margin.

### PB-GEN-NAT-105 — Планета с tech-дающими аборигенами приоритетна под базу
- kind/scope/priority: `strategic` / `planet` / `205`
- when: `planet_has_natives and not planet_has_base and (in_early or in_mid)`
- unless: `threat_level >= 4`
- then.set: `{"economy.base_priority": "high"}`
- then.actions: `['build.base']`
- expected: `[{"metric": "bases", "op": ">=", "value": 1, "within_turns": [1, 20]}]`
- no_probe_reason: Нет пробы на native_type планеты и на факт получения tech10-компонента базы от аборигенов.
- source: VP_NATIV.txt §§Humanoid/Amphibian/Ghipsoldal/Siliconoid (tech 10 hull/beam/engine/torp при базе)
- provenance: confidence=high, status=confirmed, mechanics_dependent=True, checked_against=['PHost/host base tech rules']
- notes: Требует native_type feature (humanoid/amphibian/ghipsoldal/siliconoid). Сильное правило: база рядом с такими аборигенами даёт tech 10 компонент автоматически.

### PB-GEN-EXP-101 — Двухсредний колонизационный конвейер: кланы первым, supplies+MC вторым
- kind/scope/priority: `strategic` / `fleet` / `118`
- when: `in_early and fleet_colony_freighter_count < 2`
- unless: `threat_level >= 4`
- then.set: `{"fleet.roles.colony_freighter": 2, "fleet.roles.supply_freighter": 1}`
- then.actions: `['build.ship_role', 'mission.deliver.colony_kit']`
- expected: `[{"metric": "planets_owned", "op": ">=", "value": 6, "within_turns": [1, 12]}]`
- source: VP_STRAT.txt (Tim Palamarchuk 2:5040/36) §начальная колонизация: два медиума с разницей в ход, 20 кланов / 20 supplies+60 MC
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['PHost Population Growth']
- notes: Уточняет PB-GEN-EXP-001/002: первый медиум развозит 20 кланов на планету, второй через ход 20 supplies+60 MC (16sup+48mc минимум). Цель — быстрый старт фабрик. Требует роли supply_freighter/colony_freighter в планировщике.

### PB-GEN-LOG-101 — Не рассчитывать на tow-победу по ID без учёта PHOST правил тяги
- kind/scope/priority: `pitfall` / `fleet` / `172`
- when: `fleet_tanker_count >= 1 and fleet_low_warp_count >= 1`
- unless: `None`
- then.actions: `['mission.tow.low_engine_ship']`
- expected: `[{"probe": "tanker_pair_split_count", "op": "==", "value": 0}]`
- source: VP_STRAT.txt (Dmitry Subbotin 2:5020/308.28) §tow; PHost formulas doc mention in source context
- provenance: confidence=medium, status=disputed, mechanics_dependent=True, checked_against=['PHost towing formulas (source mentions formulas.doc)']
- notes: HOST: при конфликте tow выигрывает меньший ID (после перемещения цели второй не может тянуть). PHOST: учитывает warp/число двигателей/приватирский бонус. Наш бот должен планировать tow детерминированно и не создавать конфликтующих tow.

### PB-LIZ-GRD-101 — Лизард: LCC с кланами в клоке захватывает слабые планеты (30:1 ground bonus)
- kind/scope/priority: `tactical` / `fleet` / `230`
- when: `in_early and fleet_scout_count >= 1 and threat_level <= 3`
- unless: `neighbor_race == 0`
- then.set: `{"fleet.roles.scout": 2, "fleet.doctrine": "raid"}`
- then.actions: `['build.ship_role']`
- expected: `[{"metric": "planets_owned", "op": ">=", "value": 6, "within_turns": [1, 20]}]`
- source: VP_ST02A.txt (VPL3 FAQ: Max Masyutin 2:469/38.12, Alexander Sessa 2:464/36, Vladimir Posdnyakov 2:5075/15.2)
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['Lizard ground attack bonus (race spec)']
- notes: Тактика LCC+колонисты+cloak для захвата планет/фрахтов. Текущая модель не выражает 'load clans and cloak-raid'; нужен action/mission profile для ground-assault raider.

### PB-LIZ-MIL-101 — Лизард: строить базы и Eros для hiss дохода
- kind/scope/priority: `economic` / `global` / `220`
- when: `in_early and bases < 3`
- unless: `money < 500`
- then.set: `{"economy.base_priority": "high"}`
- then.actions: `['build.base', 'build.ship_role']`
- expected: `[{"metric": "bases", "op": ">=", "value": 3, "within_turns": [1, 25]}]`
- no_probe_reason: Нет пробы для hiss income/частоты hiss-миссий; есть только косвенные economy metrics.
- source: VP_ST02A.txt (Max Masyutin): 'Строй как можно больше баз, на базах строй Eros Researcher'ы, и делай hisss'
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['Lizard hiss mission']
- notes: Hiss mission не представлен как action/target в текущем словаре; нужна миссия hiss и feature для hiss-capable ships/income.

### PB-LIZ-DEF-101 — Лизард: против минных полей использовать RD blink (cloak/sweep) на буксире
- kind/scope/priority: `tactical` / `fleet` / `210`
- when: `own_minefield_near_path == False and threat_level >= 2`
- unless: `None`
- then.set: `{"fleet.roles.sweeper": 1}`
- then.actions: `['mission.mine_sweep']`
- expected: `[]`
- no_probe_reason: Нет пробы на blink-sweep (чередование cloak/sweep) и на буксировку свипера через чужое поле.
- source: VP_ST02A.txt (Max Masyutin) про Reptile Destroyer warp2 + тяжелые лучи, tow LCC, cloak/mine sweep чередованием
- provenance: confidence=low, status=hypothesis, mechanics_dependent=True, checked_against=['HOST mine/cloak interaction']
- notes: Специфичная HOST-тактика ('мигалка'); в PHost/наших правилах может не работать. Нужны action/state для чередования миссий и проверки безопасности.

### PB-BRD-INT-101 — Птицы: Super Spy ворует ресурсы с незащищённой планеты при известном FC
- kind/scope/priority: `strategic` / `fleet` / `225`
- when: `in_mid and threat_level <= 3`
- unless: `None`
- then.set: `{"fleet.doctrine": "raid", "fleet.roles.scout": 2}`
- then.actions: `['build.ship_role']`
- expected: `[]`
- no_probe_reason: Нет пробы/фичи для Super Spy кражи ресурсов и знания чужого FC планеты.
- source: VP_ST03A.txt (Mike Ipatow 2:5080/12) про Super Spy/beam up/bum код; Shaskov bird.html/tactics контекст
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['Bird Super Spy mission rules']
- notes: Кандидат на race-specific action mission.super_spy_steal. Без поддержки Super Spy/FC разведки в боте неприменим.

### PB-GEN-DEF-101 — Менять FC планет при угрозе Super Spy/bum-кражи
- kind/scope/priority: `pitfall` / `planet` / `210`
- when: `threat_level >= 2 and planet_has_base`
- unless: `None`
- then.set: `{"defense.base_fc_policy": "distinct_from_ships"}`
- expected: `[]`
- no_probe_reason: Нет пробы на утечку ресурсов через Super Spy/bum и на ротацию FC планет.
- source: VP_ST03A.txt (Mike Ipatow): после первого случая противник привыкает менять FC; Super Spy может использовать известный FC
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['Super Spy / FC mechanics']
- notes: Частично пересекается с PB-FED-MIL-007 (distinct FC при лизардах), но мотив другой (anti Super Spy). Нужна модель FC policy/rotation.

### PB-FAS-MIL-101 — Фашист: pillage богатые тыловые планеты, не добивая население до нуля
- kind/scope/priority: `strategic` / `fleet` / `235`
- when: `in_mid and threat_level <= 3`
- unless: `None`
- then.set: `{"fleet.doctrine": "raid"}`
- then.actions: `['build.ship_role']`
- expected: `[]`
- no_probe_reason: Нет пробы/фичи для pillage mission, дохода от pillage и состояния населения цели.
- source: VP_ST04A.txt (Edward Pukhov 2:5070/666) §Действия фашистов/пиладж; советы по выбору густонаселённых тыловых планет
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['Fascist Pillage mission']
- notes: Ключевая раса-специфика Fascist. Нужны: mission.pillage, target_value по населению/доходу, правило не убивать популяцию в ноль для повторного pillage.

### PB-FAS-MIL-102 — Фашист: Glory Device ловушка с 1kt топлива, warp9, intercept, FC pop
- kind/scope/priority: `tactical` / `fleet` / `240`
- when: `threat_level >= 3 and fleet_escort_count >= 1`
- unless: `None`
- then.set: `{"fleet.doctrine": "defend"}`
- then.actions: `['build.ship_role']`
- expected: `[]`
- no_probe_reason: Нет модели GD-ловушки (pop+intercept+1kt+warp9) и нет безопасного симулятора этого паттерна.
- source: VP_ST04A.txt (Alexander Rybak 2:5020/791) §Glory; обсуждение pop/intercept/1kt/warp9
- provenance: confidence=medium, status=disputed, mechanics_dependent=True, checked_against=["HOST glory device behavior; note in source: 'На хосте GD рвется _без_топлива_'"]
- notes: Источник содержит оговорку о HOST-поведении GD без топлива; на PHost может отличаться. Нужна проверка перед реализацией.

### PB-FAS-MIL-103 — Фашист: не показывать один и тот же клоачник два хода подряд; не ходить одним кораблём
- kind/scope/priority: `pitfall` / `fleet` / `210`
- when: `in_mid and threat_level >= 2`
- unless: `None`
- then.set: `{"fleet.doctrine": "raid"}`
- expected: `[]`
- no_probe_reason: Нет пробы на повторную видимость одного cloaker и на размер рейдовой группы.
- source: VP_ST04A.txt (Edward Pukhov) §Способы противодействия фашистов на рейде: не показывать клоачник два хода подряд, не прорываться одним кораблём
- provenance: confidence=medium, status=probable, mechanics_dependent=False, checked_against=[]
- notes: Тактическая дисциплина рейда; для бота требует истории видимости/миссий cloaker'ов.

### PB-PRV-MIL-101 — Приватир: rob+ tow — один грабит топливо, второй уводит цель
- kind/scope/priority: `tactical` / `fleet` / `240`
- when: `in_mid and neighbor_race != 0`
- unless: `threat_level >= 4`
- then.set: `{"fleet.doctrine": "raid", "fleet.roles.tanker": 1}`
- then.actions: `['mission.tow.low_engine_ship']`
- expected: `[{"probe": "tanker_pair_split_count", "op": "==", "value": 0}]`
- source: VP_ST05A.txt (Edward Pukhov 2:5070/666) §Подготовка/Обезоруживание и захват; rob+отход+tow схема
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['Privateer rob mission, PHost tow rules']
- notes: Нужна явная mission.rob_ship и координация пары (robber+tower). Текущий tow action есть, но нет rob action/target selection.

### PB-PRV-LOG-101 — Против приватиров не ходить предсказуемым прямым маршрутом к планете
- kind/scope/priority: `pitfall` / `ship` / `230`
- when: `neighbor_race == 5 and in_early`
- unless: `None`
- then.set: `{"logistics.fuel_margin_pct": 20}`
- expected: `[{"probe": "fuel_budget_short_pct", "op": "<=", "value": 5}]`
- source: VP_ST05A.txt (Edward Pukhov) §Противодействия: не ходить предсказуемыми маршрутами, не заходить ценными неклоачными кораблями на планеты
- provenance: confidence=medium, status=probable, mechanics_dependent=False, checked_against=[]
- notes: Полноценное выражение требует route randomization/evasion feature. Текущий effect (fuel margin) лишь косвенный; главное — не давать rob+tow setup на предсказуемой точке.

### PB-BRG-ECO-101 — Борг: ранний Merlin и Refinery из-за нехватки дюраниума/нейтрония
- kind/scope/priority: `economic` / `global` / `215`
- when: `in_early and fleet_refinery_count < 1`
- unless: `None`
- then.set: `{"economy.alchemy_priority": "early"}`
- then.actions: `['build.refinery_ship', 'build.alchemy_ship']`
- expected: `[{"metric": "fleet_refinery_count", "op": ">=", "value": 1, "within_turns": [1, 20]}]`
- no_probe_reason: Нет специальной пробы на наличие/использование Merlin/Refinery у Borg; можно косвенно смотреть fleet_refinery_count/fleet_alchemy_count после добавления фичи.
- source: VP_ST06A.txt (Michael Sakai 2:5020/868) §Borg: Merlin нужен, Refinery тоже; нехватка нейтрония/дюраниума
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['PHost Alchemy/Refinery mechanics']
- notes: Сходно с PB-FED-ECO-005/PB-GEN логикой, но для Borg критично из-за Biocide/mineral hunger. На существующих targets/actions.

### PB-BRG-MIL-101 — Борг: Biocide — основной боевой корабль; не строить Annihilation
- kind/scope/priority: `strategic` / `fleet` / `225`
- when: `in_mid and fleet_capital_count < 2`
- unless: `money < 800`
- then.set: `{"fleet.roles.capital": 2, "fleet.doctrine": "siege"}`
- then.actions: `['build.ship_role']`
- expected: `[{"metric": "fleet_capital_count", "op": ">=", "value": 2, "within_turns": [1, 30]}]`
- no_probe_reason: Нет пробы на состав капитальных hull-типов (Biocide vs Annihilation) — только role count.
- source: VP_ST06A.txt (Michael Sakai) 'Annihilation ... не использовать. ... Biocide - главный и единственный боевой корабль Киборгов'
- provenance: confidence=medium, status=probable, mechanics_dependent=False, checked_against=[]
- notes: Нужна привязка роли capital к Biocide для Borg (hull preference). В текущей модели выражается только как bias к capital role.

### PB-CRY-DEF-101 — Кристалл: минировать дальние подступы малыми web-полями (1 торпеда)
- kind/scope/priority: `tactical` / `global` / `235`
- when: `(in_early or in_mid) and threat_level >= 2`
- unless: `None`
- then.set: `{"defense.mine_policy": "chokepoints", "fleet.roles.minelayer": 1}`
- then.actions: `['mission.lay_mines']`
- expected: `[{"probe": "minefield_coverage_pct", "op": ">=", "value": 50}]`
- source: VP_ST07A.txt (John Matvievsky 2:5040/6.25; Vano Opulsky 2:463/246) о дальних подступах, 10 Mk4, mdq/1-торпедные web
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['PHost web mine rules']
- notes: Crystal-специфика: web поля видны/работают иначе; 1 торпеда Mk7 даёт радиус 9 (диаметр 18) — дешёвый барьер. Для общего движка выражается как mine policy+minelayer role.

### PB-CRY-MIL-101 — Кристалл: цель web — урон/остановка при взрыве, а не вечное удержание корабля
- kind/scope/priority: `pitfall` / `global` / `200`
- when: `neighbor_race == 7 and threat_level >= 2`
- unless: `None`
- then.set: `{"defense.mine_policy": "chokepoints"}`
- then.actions: `['mission.lay_mines']`
- expected: `[]`
- no_probe_reason: Нет пробы на эффективность web-ловушек и потери топлива врага в web.
- source: VP_ST07A.txt (John Matvievsky): 'Страшен _взрыв_ вражеского корабля в вебах, а не нахождение его в них'; web drains 25kt/turn
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['PHost web drain/hit']
- notes: Доктринальное ограничение: не тратить ресурсы на удержание крупного корабля в web бесконечно; выгоднее заставлять подрывы/сжигать топливо.

### PB-ROB-ECO-101 — Робот: Merlin+Refinery и непрерывный рост экономики; топливо/дюраний в дефиците
- kind/scope/priority: `economic` / `global` / `215`
- when: `in_early and (fleet_refinery_count < 1 or fleet_alchemy_count < 1)`
- unless: `None`
- then.set: `{"economy.alchemy_priority": "early", "economy.build_priority": ["factories", "mines", "defense", "tech"]}`
- then.actions: `['build.refinery_ship', 'build.alchemy_ship']`
- expected: `[{"metric": "fleet_refinery_count", "op": ">=", "value": 1, "within_turns": [1, 20]}]`
- no_probe_reason: Нет специальной пробы на экономический рост Robot; используем косвенные метрики mines/factories/income.
- source: VP_ST08.M01.txt (Mikhail Markeev, michael@opsb.ru) стратегия Робота: Merlin нужен, Refinery тоже; экономика планомерно и безостановочно
- provenance: confidence=high, status=probable, mechanics_dependent=True, checked_against=['PHost Alchemy/Refinery']
- notes: Совместимо с существующими targets/actions; дополняет общий экономический профиль для Robot.

### PB-ROB-MIL-101 — Робот: Cat's Paw — минёр/буксир, не основной боевой корабль
- kind/scope/priority: `strategic` / `fleet` / `210`
- when: `in_mid and fleet_minelayer_count < 1`
- unless: `None`
- then.set: `{"fleet.roles.minelayer": 1}`
- then.actions: `['build.ship_role', 'mission.lay_mines']`
- expected: `[{"metric": "fleet_minelayer_count", "op": ">=", "value": 1, "within_turns": [1, 20]}]`
- source: VP_ST08.M01.txt (Mikhail Markeev): Cat's Paw — только миноукладчик и тягач, не боец
- provenance: confidence=high, status=probable, mechanics_dependent=False, checked_against=[]
- notes: На существующих features/actions. Помогает не тратить Cat's Paw в роль combat.

### PB-EMP-ECO-101 — Империя: не делать ранний SSD-блиц, сначала экономика и базы
- kind/scope/priority: `economic` / `global` / `225`
- when: `in_early and (bases < 2 or planets_owned < 8)`
- unless: `threat_level >= 4`
- then.set: `{"economy.base_priority": "high", "economy.build_priority": ["factories", "mines", "defense", "tech"]}`
- then.actions: `['build.base']`
- expected: `[{"metric": "bases", "op": ">=", "value": 2, "within_turns": [1, 20]}]`
- no_probe_reason: Нет пробы на "ранний SSD blitz"; можно косвенно проверять рост bases/planets_owned/ship_count.
- source: VP_ST09.M01.txt (Igor Shashkov, трактат об Эвилах) §§Блицкриги противопоказаны/Правильное начало: 2 Larges, база к 4 ходу
- provenance: confidence=medium, status=probable, mechanics_dependent=False, checked_against=[]
- notes: Империя слаба экономически в начале; ранний SSD-блиц обычно злить соседа и не окупается. На существующих targets.

### PB-EMP-MIL-101 — Империя: Gorbie идёт с запасом supplies для прохода по минным полям
- kind/scope/priority: `tactical` / `fleet` / `210`
- when: `in_mid and fleet_capital_count >= 1`
- unless: `None`
- then.set: `{"fleet.doctrine": "siege"}`
- then.actions: `['build.ship_role']`
- expected: `[]`
- no_probe_reason: Нет пробы на запас supplies у атакующего Gorbie и прохождение минных полей.
- source: VP_ST09.M01.txt (Igor Shashkov): Gorbie получает не более 10% за подрыв, иметь supplies на 2 подрыва; стандартный load 20-30 кланов, 120-180 fighters, 100 supplies
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['mine hit damage behavior (source claim)']
- notes: Требует cargo/loadout policy по роли (supplies_for_mine_hits). Сейчас нет target/action для loadout.

### PB-GEN-ECO-101 — Не строить шахты/фабрики выше налогово-безопасного лимита без запаса счастья
- kind/scope/priority: `mechanic` / `global` / `135`
- when: `in_early or in_mid`
- unless: `None`
- then.set: `{"economy.mine_target": 50, "economy.factory_target": "max", "economy.happy_target": 60}`
- expected: `[{"probe": "tax_happiness_margin", "op": ">=", "value": 0}]`
- source: VP_NATIV.txt: 'Каждые 170 шахт и/или фабрик для аборигенов и 240 для колонистов снижают на 1% возможный (безопасный) налог'; VP_STRAT.txt (Edward Pukhov) про 50 шахт
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['PHost Happiness/Taxation formulas']
- notes: Конкретизирует PB-GEN-ECO-001 числом структуры->налоговая пенальта. Числа из VP_NATIV; в PHost точная формула может отличаться, поэтому статус probable.

### PB-GEN-MIL-101 — После боя у повреждённого победителя пушки могут быть разряжены
- kind/scope/priority: `pitfall` / `fleet` / `160`
- when: `in_mid and doctrine_is_offensive`
- unless: `None`
- then.set: `{"fleet.doctrine": "raid"}`
- expected: `[]`
- no_probe_reason: Нет battle-simulator/VCR probe для состояния зарядки орудий после боя.
- source: VP_STRAT.txt (Michael Sakai 2:5020/868): после победы при защите <100% пушки разряжены и должны зарядиться минимум до 60% перед залпом
- provenance: confidence=medium, status=probable, mechanics_dependent=True, checked_against=['HOST/PHost combat behavior (needs confirmation)']
- notes: Важный бойцовый нюанс для цепочек боёв/перехватов. Невыразим напрямую в policy targets; нужен боевой планировщик/симулятор.

### PB-GEN-CLK-102 — Web mines ловят клокеры с шансом 5%/ly независимо от cloak
- kind/scope/priority: `tactical` / `global` / `238`
- when: `neighbor_race in [3,4,5,7,10] and threat_level >= 2`
- unless: `None`
- then.set: `{"defense.mine_policy": "chokepoints", "fleet.roles.minelayer": 1}`
- then.actions: `['mission.lay_mines']`
- expected: `[{"probe": "minefield_coverage_pct", "op": ">=", "value": 50}]`
- source: VP_CLOAC.txt §§Web Mines; VP_MINES.txt §web probability 5%
- provenance: confidence=high, status=confirmed, mechanics_dependent=True, checked_against=['PHost mine/cloak rules']
- notes: Для анти-клокера web полезнее обычного поля: обычные мины дают клокеру сниженный шанс по формулам, web бьёт как по обычному кораблю (5%/ly).

## 6. Противоречия/уточнения к v0

- **PB-GEN-MIN-101** уточняет `PB-GEN-DEF-004`: не просто «малые поля», а явная причина — независимые проверки подрыва по каждому полю/каждый ly; web фиксированно 5%.
- **PB-GEN-ECO-101** уточняет `PB-GEN-ECO-001`: даёт конкретный штраф структуры к безопасному налогу (170/240 на 1%) из VP_NATIV; поддерживает консервативный mine_target=50.
- **PB-GEN-EXP-101** уточняет `PB-GEN-EXP-001`/`PB-GEN-ECO-002`: двухсредний конвейер (кланы первым, supplies+MC вторым через ход).
- **PB-GEN-CLK-101/102** расширяют анти-клок доктрину v0 (Fed Loki/counters): явная механика срыва cloak + web как анти-клок инструмент.
- **PB-GEN-NAT-102..105** конфликтуют/уточняют `PB-GEN-ECO-004` (единая ставка 6–8% для natives): реальная ставка должна зависеть от native_type (Avian/Insectoid/Amorphous). Фича `planet_native_type` готова (Stage 4F); сами правила остаются кандидатами.
- **PB-GEN-LOG-101** уточняет tow-логику: HOST/PHOST различаются; бот не должен опираться на ID-трюки.
- Источник VP_STRAT содержит «97% налоговый цикл» (фактически exploit/абьюз) — **не рекомендовать** в playbook; фиксируем как known pattern/risk, не как правило для бота.

## 7. Пробелы покрытия (что не добрали)

- **FIDO JAM 1995–2006 (главный пробел)**: не извлечены реальные дискуссии/разборы ошибок/патчи правил по расам (кроме уже упакованного VPL3 FAQ). Нужен целевой проход по темам: mine hit, Loki, Super Spy, pillage, rob+tow, ground attack, ship limit, economy, late game, alliances.
- **Planeteer 1–10**: не разобраны (особенно 1–8 в WinHelp). Могут дать англоязычные тактики по Bird/Privateer/Carrier races и host sequence.
- **Shaskov race pages** (lizard/bird/fascist/privateer/robot/crystal/colonies/rebel/evil/cyborg/begin/tips/special/fc/order): не прочитаны, кроме tactics index.
- **OTC отчёты**: не извлечены системно; могут дать pitfall-кейсы (потери из-за топлива/мин/дипломатии), но требуют чистки кодировки/структуры.
- **Не покрыты расово-специфично**: Rebel, Colonial, полный Cyborg (кроме Borg из vf), детальные Bird/Fed из Shaskov/Planeteer, Evil поздняя игра.
- **Late game** почти пустой (как и в v0).

## 8. Новые features/probes/actions, которые стоит добавить первыми

1. ~~`planet_native_type`~~ — готово (Stage 4F, `vgap_bot/playbook_features.py` + vocabulary). Разблокирует формализацию PB-GEN-NAT-102..105 (сами правила ещё кандидаты, не в v0).
2. `mission.pillage` / `mission.rob_ship` / `mission.super_spy_steal` / `mission.hiss` — ключевые race-specific actions (Fascist/Privateer/Bird/Lizard).
3. Пробы: `native_tax_profile_ok`/`native_type_distribution`, `pillage_income`, `rob_capture_success`, `spy_steal_events`, `cloak_visible_repeat_count`.
4. Route-evasion/anti-predictability feature для anti-Privateer (или хотя бы waypoint jitter policy) — PB-PRV-LOG-101.
5. FC policy model (rotation/distinct/anti-spy) — PB-GEN-DEF-101/PB-FED-MIL-007 обобщение.
6. Cargo/loadout policy (supplies for mine hits, assault kit) — PB-EMP-MIL-101, частично PB-LIZ-GRD-101.

## 9. Приоритет внедрения (первые 10)

1. `PB-GEN-CLK-101` — Клокер уязвим: урон >1%, нет топлива, Loki в 10 ly (кроме Fed/Lizard), ионный шторм (ready)
2. `PB-GEN-CLK-102` — Web mines ловят клокеры с шансом 5%/ly независимо от cloak (ready)
3. `PB-GEN-MIN-101` — Перекрывающиеся минные поля эффективнее одного большого (ready)
4. `PB-GEN-ECO-101` — Не строить шахты/фабрики выше налогово-безопасного лимита без запаса счастья (ready)
5. `PB-GEN-EXP-101` — Двухсредний колонизационный конвейер: кланы первым, supplies+MC вторым (ready)
6. `PB-BRG-ECO-101` — Борг: ранний Merlin и Refinery из-за нехватки дюраниума/нейтрония (ready)
7. `PB-ROB-ECO-101` — Робот: Merlin+Refinery и непрерывный рост экономики; топливо/дюраний в дефиците (ready)
8. `PB-EMP-ECO-101` — Империя: не делать ранний SSD-блиц, сначала экономика и базы (ready)
9. `PB-ROB-MIL-101` — Робот: Cat's Paw — минёр/буксир, не основной боевой корабль (ready)
10. `PB-GEN-NAT-101` — Бовиноидов и рептилоидов на ценной планете ценить выше: supplies/двойная добыча (ready)

## 10. Проверка

- JSON валидный (`python3 -m json.tool` / загрузка через json.load).
- Это **не** playbook bundle и не проходит `python -m vgap_bot.playbook validate` как playbook (ожидаемо: другой формат, список кандидатов). Перед включением в playbook нужен маппинг в существующие словари/targets и проверка валидатором.
- `playbooks-v0.json` не изменён.
