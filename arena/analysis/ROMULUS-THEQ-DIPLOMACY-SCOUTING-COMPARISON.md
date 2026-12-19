# Дипломатия, разведка/исследование и расовые профили: Romulus vs The Q

Дата: 2026-12-19. Модуль 5 (завершающий анализ) цели «RomQ_bot».
Источники: `ROMULUS-DIPLOMACY-SCOUTING-RACES.md`,
`THEQ-DIPLOMACY-SCOUTING-RACES.md`, `THEQ-MILITARY-LOGIC.md`,
`THEQ-MOVEMENT-LOGIC.md`, `THEQ-ECONOMY-LOGIC.md`, `19_dec_PROBES.md`.

## 1. Дипломатия

| Аспект | Romulus (`diplo/messages`) | The Q (`0x1b6/GREY`, msg builtins) | Решение |
|---|---|---|---|
| Модель отношений | `dipstate` 0..3 (нет контакта/ceasefire/peace/war), `attitude` 0..1000; `isEnemy` — 0 или 3; динамика каждый ход: контакт по target/дистанции <300 ly, атака VCR → attitude=1500/war, ceasefire +10/ход, `borderBalance` (FP в 200 ly + мины) `attitude += rBFP/10`, территория/кластер/вторжение, `warready`, `rBFP/rMFI`, сила расы | Битовая маска `0x1b6+race*2` (self/0 → дружественный, иначе бит), init из GREY.HST (`0x71e`), set_relation пишет 22 байта в GREY; `race_relation` 0=враг/1=друг; режимные флаги `0x1ce/0x1cf`; нет модели attitude/war exhaustion | **Romulus** как динамическая модель; **The Q** — простая явная маска/`GREY` и relation-фильтры |
| Решения/протокол | Реальные сообщения $3C: `WAR/OFFER CEASE/OFFER PEACE/ACCEPT CEASE/ACCEPT PEACE/ASSIST x/HELP`; парсит ROMU/HELP; cease-fire при `warready<35`, мир при `attitude<300`, война при `>650` и `rBFP>30`, помощь союзнику при `attitude<25`; `setLimits(0..4)` переключает `sLimits` (defenders/minelayers/transports/sweepers) | `Alliance Status Check` (условный, в пробах не наблюдался): при конфликте relation+ATT/NUK или `memo[50]` → break-alliance сообщение + `set_relation(race,0)`; иначе reminder; новые альянсы The Q не создаёт (Q.DOC); сообщения первого хода «The Q has assumed control…»/«Greetings Ally!…»; входящие не парсятся | **Romulus** (полноценнее протокол/динамика); **The Q** — идея явного разрыва альянса при агрессии и relation-ориентированных фильтров |
| Слабые места/баги | `aggressive` объявлен, но нигде не присваивается → planet-attack ветки мертвы; пассивная разведка; `ch>1` пустая ветка; `setLimits` многократно в цикле; сброс/реконструкция dip-состояния каждый ход; нет полноценного alliance-объекта | Нет переговоров/парсинга входящих; `Alliance Status Check` не наблюдался; привязка к GREY/HOST; host-side omniscience | Исправить `aggressive`/лимиты Romulus; Q-идеи брать точечно |

**Вывод по дипломатии:** базой остаётся **Romulus** (динамическая модель
отношений + реальные предложения/сообщения/лимиты). Из The Q берём:
relation-маску как дополнительный явный фильтр/состояние, идею разрыва
альянса при агрессии (ATT/NUK), «первое объявление» и проверку
подтверждения альянса; не заменяем динамику attitude/war готовностью
The Q (у него её нет).

## 2. Разведка/исследование

| Аспект | Romulus | The Q | Решение |
|---|---|---|---|
| Карта/знание | Карта из `xyplan.dat`, статические кластеры (<82 ly, size>3); знание планет из RST/`mapworlds/doworlds`, видимых targets, `planetFound`, VCR; `scouted[1..50]` пишется, но не используется; активного explore-маршрута нет; «scout» фактически beam-фрахтовщик `moneyTransport` | Полное HOST-знание (PDATA/BDATA/SHIP/MINES/XYPLAN) — «Dark Sense»/host-side omniscience; fog-of-war нет. «Разведка» = `Starship Identification` (нормализация, memo[36/49], fcode/имена, Crystal-обход мин) и `Starship Location Identification` (привязка чужих к nearest planet, своих к nearest own/preferred base), глобальные firepower/threat-оценки | **The Q** — идентификация/классификация и глобальная оценка угроз/сил; **Romulus** — реальная карта/кластеры/targetdb для агентской игры; omniscience The Q в RST-арене нечестна и не берётся |
| Целеуказание/угрозы | `targdb` до 500 целей (confirmed/guess), warshipFP/count для дипломатии; атака enemy/intendWar, контроль переназначения FP, перехват через планету при выгоде; planet-target по ближайшему enemy/кластеру | `Planetary Firepower Check` (rating по colonists/база/owner/relation, радиусы 3600/850/1650/3400), threat mark ≤830, enemy Set ≤870, `memo[49]` позиции, координация целей | **Гибрид:** Romulus targetdb/исполнение + Q-оценка угроз/рейтингов/радиусов (уже включено в военный/движный модули) |
| Активное исследование | Отсутствует (scouted не используется) | Отсутствует (всё известно) | **Синтез/потенциал:** активировать `scouted`/разведочные задачи на базе Romulus (не из The Q) — отдельный кандидат, не обязателен для RomQ v1 |

**Вывод:** фактической логики активной разведки нет ни у кого; у Romulus
есть карта/кластеры/targetdb, у The Q — глобальная идентификация и
оценка угроз. Для RomQ_bot берём Q-идентификацию/угрозы (уже в списке
улучшений), а разведочный контур — синтез на базе Romulus (кандидат).

## 3. Расовые профили

| Аспект | Romulus | The Q | Решение |
|---|---|---|---|
| Формализация | Точечные ветки в коде: Fed refit/Thor/Missouri/терраформеры, Lizard transport/наземка, Privateer kill-beams/rob/tow/43/45, Borg self-repair/гуманоиды, Crystal web/temp/Onyx, Empire SSD, Robots/Colonies carrier/factory, Kling/Rom special | Единая таблица `var1..var14` для 11 рас + race-branches: Fed var7 gate/crew, Lizard tax+mission9/ground/warp damage -50/hull24, Fascist hull39/ammo, Privateer rob/tow/random, Cyborg taxN formula, Crystal temp tax/terraform64/mines, Robot/Colony hull100/101/72/82, Empire большие var, etc. | **The Q** по системности профилей/параметризации; **Romulus** по реализованным боевым/экономическим веткам |
| Применение | Уже влияет на экономику/колонии/флот/дипломатию (частично) | Явные policy-параметры в фазах; часть семантики var — гипотезы, host-side | **Гибрид:** сохранить рабочие ветки Romulus; Q-таблицу `var1..var14` использовать как policy-слой/чек-лист для расовых порогов (после валидации) |
| Слабые места | Нет единой таблицы расовых весов; часть возможностей (Fed refit/Thor) завязана на tech/условия; дипломатия почти без расовых различий | Часть var/веток непроверена/hypothesis; нет модели динамической дипломатии; host-side | Не заменять Ромулус-ветки «слепо»; брать конкретные подтверждённые правила |

**Вывод по расам:** The Q сильнее как **система параметризации**
(таблица var1..var14 и явные расовые пороги), Romulus — как набор
исполнимых веток. В RomQ_bot переносим только подтверждённые/полезные
правила (Cyborg tax, Crystals/Crystal temp, race hull/terraform policies,
Fed/Lizard/Privateer/…) и сохраняем существующие рабочие ветки Romulus.

## 4. Итог модуля

1. **Дипломатия:** база — Romulus; добавить Q-идеи явного разрыва
   альянса/relation-фильтра и первого объявления (без замены attitude/
   переговорного протокола).
2. **Разведка/целеуказание:** база — Romulus (карта/кластеры/targetdb);
   добавить Q-оценку firepower/threat (радиусы/relation) и идентификацию;
   активное исследование — отдельный синтез-кандидат.
3. **Расовые профили:** Q-таблица `var1..var14` и подтверждённые
   race-правила — как policy-слой поверх Romulus-веток.
4. **Баги Romulus к исправлению в RomQ:** мёртвый `aggressive`, слабая
   разведка/`scouted`, `ch>1`, повторный `setLimits`, сброс dip каждый ход,
   quirk `attackShip`.
