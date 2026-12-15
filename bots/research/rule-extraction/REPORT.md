# D3b. Извлечение правил из нормализованных данных (State, Action) → StrategyProfile

**Источник данных:** нормализованные JSONL из D3a
(`/tmp/opencode/vpanorm/out/*.jsonl`, 5 баз, 320 ходов).
**Нормализатор:** `bots/tools/vpa_normalize.py`.
**Методика:** `bots/research/RULE-DISTILLATION.md`.
**Схема профиля:** `bots/STRATEGY-PROFILE.md`.
**Инструмент:** `bots/tools/rule_extract.py` (стандартная библиотека).
**Дата:** 2026-12-11.

---

## 1. Краткий итог

* Написан `bots/tools/rule_extract.py`: загружает JSONL, считает признаки
  по ходу и по игре, кластеризует игры по стилю, ищет n-граммы действий и
  ассоциации «A → B за N ходов» отдельно по расе, фазе и кластеру и выдаёт
  отчёт (JSON + Markdown) и черновые `StrategyProfile`-карточки.
* Прогон на 5 базах (320 ходов, 39 193 действия, из них 30 984 действия
  игрока и 8 209 исходов/наблюдений): **2 630 паттернов** (1 743 n-граммы,
  887 ассоциаций), **4 кластера стиля**, **8 карточек** (4 по кластерам,
  4 по расам, по 15 правил в каждой).
* Самые устойчивые паттерны ожидаемы и тривиальны: связка
  `move_ship → fuel_change` (5 игр). Более интересные ассоциации:
  `build_defense → build_base` у птиц (conf 1.0, lift 27.5, 2 игры),
  `set_base_order → build_fighters` в агрессивном кластере (conf 0.89,
  lift 68), `transfer_cargo → set_planet_build` (conf 1.0, lift 29).
* Тесты: `tests/test_rule_extract.py` — **26 тестов, OK**. Точечный прогон
  `test_vpadb + test_vpa_normalize + test_rule_extract` — **84 теста, OK**
  (skipped=2). Полный набор проекта: 437 тестов, 6 ошибок в
  `tests/test_map_selection.py` из-за отсутствующих опциональных web-зависимостей
  (`fastapi`), к этой задаче отношения не имеют (см. §8).
* Главное ограничение: выборка мала (5 игр, 4 расы), клиентский взгляд,
  `move_ship`/`fuel_change` доминируют в последовательностях, а метки
  кластеров эвристичны. Правила — **кандидаты для турнира PHost**, а не
  готовые стратегии.

---

## 2. Что создано

| Файл | Назначение |
|---|---|
| `bots/tools/rule_extract.py` | признаки, кластеризация, n-граммы, ассоциации, отчёт и карточки; CLI |
| `tests/test_rule_extract.py` | 26 юнит-тестов на синтетических JSONL |
| `bots/research/rule-extraction/REPORT.md` | этот отчёт |

Рабочий прогон: `/tmp/opencode/rule-extract/{report.json,cards.json,report.md}`.

Запрещённые каталоги (`vgap_bot/`, `vgap_host/`, `games/`, `clients/`,
`assets/`, `DOS_F`) не затрагивались; новых зависимостей нет.

---

## 3. Конвейер

```
JSONL (meta/state/actions)
   │
   ├─► признаки по ходу:  частоты действий, постройки, экспансия, флот,
   │                      планеты/базы, кредиты, контакты, налог, фаза
   │
   ├─► признаки по игре:  темпы, приоритеты построек, рост флота,
   │                      боевые/потерянные действия, tax_policy,
   │                      сигналы aggressive/economic/defensive/capture
   │
   ├─► кластеризация:     k-means (чистый Python, farthest-first) или пороги
   │
   ├─► паттерны:          n-граммы действий (n=1..3, max_gap=1 ход)
   │                      ассоциации «A в ход t → B за N ходов» (N=5)
   │                      × overall / by_race / by_phase / by_cluster
   │
   └─► отчёт JSON + Markdown + карточки StrategyProfile (JSON)
```

### 3.1. Фильтрация исходов

`lose_*` — это не решения игрока (структуры рухнули из-за голода, боя или
устаревших данных клиента). В последовательности действий они не попадают.
Туда же отнесены `foreign_owner_change` (наблюдение), `*_lost` и
`base_tech_down`:

```python
NON_ACTION_TYPES = {
    "foreign_owner_change", "planet_lost", "ship_lost", "base_lost",
    "base_tech_down",
}
# is_player_action(t) = not t.startswith("lose_") and t not in NON_ACTION_TYPES
```

В признаках эти события всё равно учитываются как `outcomes`/`losses`.

---

## 4. Схема карточки StrategyProfile (черновик)

Карточка совместима по духу с `bots/STRATEGY-PROFILE.md`, но помечена
`draft: true` и содержит извлечённые правила и доказательства:

```json
{
  "id": "cluster-aggressive-v0",
  "version": 0,
  "draft": true,
  "race": null,
  "archetype": "aggressive",
  "description": "Draft profile mined from 2 game(s), 225 turns. Verify in a PHost tournament before use.",
  "scope": {"type": "cluster", "cluster": "aggressive", "races": [1, 3]},
  "support": {"games": 2, "turns": 225, "player_actions": 23510},
  "signals": {"aggressive": 0.5672, "economic": 0.3583,
              "defensive": 0.0361, "capture": 0.0383},
  "objectives": {"expand": 4, "economy": 4, "fleet": 6,
                 "defend": 0, "capture": 0, "tech": 2},
  "priorities": {
    "build": {"build_factories": 0.428, "build_mines": 0.193,
              "set_build_queue": 0.106, "build_defense": 0.08},
    "expansion_per_turn": 1.1111,
    "fleet_growth_per_turn": 0.7511,
    "tax_policy": "growth",
    "combat_actions": 293,
    "losses": 4584
  },
  "phases": {
    "early": {"rules": [
        {"phase": "early", "context": "cluster:aggressive",
         "kind": "association", "support_games": 2, "occurrences": 41,
         "when": "ship_acquired", "then": "build_base",
         "confidence": 0.9091, "lift": 60.6061}
      ], "action_mix": {"move_ship": 1234, "...": 0}},
    "mid": {"rules": ["..."], "action_mix": {"...": 0}},
    "late": {"rules": ["..."], "action_mix": {"...": 0}}
  },
  "evidence": {
    "sources": ["/tmp/opencode/vpanorm/035_G04P01.RAR_/VPA1.DB"],
    "races": [1, 3],
    "top_actions": {"move_ship": 12345, "fuel_change": 12000}
  }
}
```

* `signals` — доли стиля (сумма = 1); они не зависят от абсолютной
  интенсивности игры.
* `objectives` — веса 0..10, полученные из сигналов (не из вручную
  заданных целей).
* `phases[].rules` — до `--card-top` (по умолчанию 5) правил на фазу;
  ассоциации идут раньше n-грамм.
* `priorities.build` — нормированные частоты типов построек.

---

## 5. Выборка и признаки

5 баз, 320 ходов, 4 расы (1, 2, 3, 6):

| База | Раса | Ходов | Кластер | Действий игрока | Исходов | Экспансия | Бой/захват | Рост флота | Налог |
|---|---:|---:|---|---:|---:|---:|---:|---:|---|
| `001_01NOV3-3/VPA3.DB` | 3 | 64 | aggressive | 6 925 | 2 080 | 101 | 131 | +62 | growth |
| `013_CHYDRAM/VPA2.DB` | 2 | 22 | economic-2 | 879 | 191 | 39 | 5 | +25 | balanced |
| `014_CHYDRAS/VPA6.DB` | 6 | 22 | economic | 870 | 258 | 41 | 5 | +23 | growth |
| `035_G04P01/VPA1.DB` | 1 | 161 | aggressive | 16 585 | 3 222 | 149 | 162 | +107 | growth |
| `042_G3P3FLSH/VPA3.DB` | 3 | 51 | aggressive-2 | 5 725 | 2 458 | 118 | 122 | +117 | growth |

Признаки по игре: частоты действий, `build_priority`, `expansion_pace`,
`fleet_growth`, `tax_policy` (`growth` < 4, `balanced` < 8, иначе `max`),
`combat`, `losses`, `mean_credits`, `mean_tax`, `phase_action_counts`.
Фазы: `early/mid/late` по третям диапазона ходов (`--phase-mode turn`) или по
развитию «планеты+базы» (`--phase-mode state`).

Сырые сигналы стиля на ход:

| Сигнал | Из чего считается |
|---|---|
| `aggressive` | `move_ship`, боевые действия ×2, `build_ship`, `build_fighters` |
| `economic` | `build_mines/factories`, `set_build_queue`, `base_tech_up`, логистика |
| `defensive` | `build_defense`, `build_base_defense`, `build_base`, `build_fighters`, `set_tax` |
| `capture` | боевые захваты, `colonize`, `ship_acquired_unconfirmed` |

Затем сигналы нормируются в **доли** (сумма = 1) на игру.

---

## 6. Кластеризация

`k-means` (farthest-first инициализация, без случайности) на векторе долей;
`--cluster-method thresholds` даёт простую альтернативу. Метки кластеров
берутся из доминирующей доли центроида; при совпадении добавляется суффикс
`-2`. На выборке:

| Кластер | Игр | Расы | Средние сигналы |
|---|---:|---|---|
| aggressive | 2 | 1, 3 | agg 0.567, eco 0.358, def 0.036, cap 0.038 |
| aggressive-2 | 1 | 3 | agg 0.478, eco 0.407, def 0.058, cap 0.058 |
| economic | 1 | 6 | agg 0.296, eco 0.610, def 0.026, cap 0.067 |
| economic-2 | 1 | 2 | agg 0.427, eco 0.458, def 0.046, cap 0.069 |

При `k=4` и 5 играх кластеры почти вырождены (1–2 игры); это ожидаемо на
такой выборке. Метки `aggressive-2`/`economic-2` означают «второй кластер с
тем же доминирующим сигналом», а не отдельный архетип.

---

## 7. Паттерны

### 7.1. Числа

| Группа | Всего | n-граммы | ассоциации |
|---|---:|---:|---:|
| overall | 2 630 | 1 743 | 887 |
| early | 785 | 485 | 300 |
| mid | 908 | 643 | 265 |
| late | 937 | 615 | 322 |
| 1:Federation | 1 976 | 1 075 | 901 |
| 2:Lizards | 491 | 253 | 238 |
| 3:Birds | 1 793 | 1 165 | 628 |
| 6:Cyborg | 373 | 238 | 135 |
| aggressive | 2 337 | 1 413 | 924 |
| aggressive-2 | 1 198 | 771 | 427 |
| economic | 373 | 238 | 135 |
| economic-2 | 491 | 253 | 238 |

Группы пересекаются (один паттерн может попасть в расу, фазу и кластер),
поэтому суммы не складываются.

### 7.2. N-граммы (топ)

* `move_ship → fuel_change` — 4 386 (late), 3 326 (mid), 1 205 (early),
  5 игр.
* `fuel_change → move_ship` — 2 680 (late), 1 821 (mid).
* `move_ship → fuel_change → move_ship` — 2 520 (late).
* `fuel_change → unload_cargo` / `move_ship → unload_cargo` — по 734
  вхождений, 5 игр.

Это фон: почти каждое движение корабля сопровождается изменением топлива.
Для правил важнее ассоциации с нетривиальным триггером.

### 7.3. Ассоциации (примеры)

| Контекст | Правило | conf | lift | вхождений | игр |
|---|---|---:|---:|---:|---:|
| overall early | `colonize → build_ship` | 1.00 | 12.07 | 67 | 5 |
| overall mid | `transfer_cargo → set_transfer_order` | 1.00 | 16.37 | 82 | 5 |
| overall late | `set_build_queue → unload_cargo` | 1.00 | 12.91 | 84 | 5 |
| 1:Federation mid | `set_transfer_order → build_base` | 1.00 | 44.81 | 41 | 1 |
| 2:Lizards late | `colonize → build_base` | 1.00 | 118.0 | 6 | 1 |
| 3:Birds late | `build_defense → build_base` | 1.00 | 27.50 | 32 | 2 |
| 6:Cyborg late | `build_defense → set_base_order` | 1.00 | 100.0 | 6 | 1 |
| aggressive mid | `transfer_cargo → set_planet_build` | 1.00 | 29.41 | 59 | 2 |
| aggressive-2 late | `colonize → build_base` | 1.00 | 21.17 | 14 | 1 |
| economic late | `build_defense → set_base_order` | 1.00 | 100.0 | 6 | 1 |
| economic-2 late | `colonize → base_captured` | 1.00 | 118.0 | 6 | 1 |

### 7.4. Как считаются ассоциации

1. Действия хода сворачиваются в множество: занятый ход со 100 действиями
   не раздувает доказательства для каждой пары.
2. Для каждого `(ход, A)` просматривается окно `N` ходов вперёд; каждый
   тип `B` учитывается один раз.
3. `confidence = P(B за окно | A)`, `lift = confidence / P(B)`.
4. Паттерн отбрасывается, если `confidence < --min-confidence`,
   `lift < --min-lift` или триггер `A` встречается более чем в
   `--max-antecedent-rate` (0.8) ходов. Без последнего фильтра
   `move_ship`/`fuel_change` давали тривиальные «A → всё подряд».

---

## 8. Тесты

```bash
python -m unittest tests.test_rule_extract -v
# Ran 26 tests ... OK

python -m unittest tests.test_vpa_normalize tests.test_vpadb tests.test_rule_extract
# Ran 84 tests ... OK (skipped=2)

python -m unittest discover -s tests
# Ran 437 tests ... FAILED (errors=6, skipped=29)
```

6 ошибок — в `tests/test_map_selection.py`: при отсутствии `fastapi`
(опциональная зависимость `web`) `try/except ModuleNotFoundError` оставляет
`mapgen` неопределённым, и тесты падают с `NameError`. Это существовавшая
проблема окружения, не связанная с D3b. Новые тесты покрывают: фильтрацию
исходов, загрузку JSONL/каталогов, группировку игр, фазы (turn/state),
признаки хода и игры, нормировку сигналов, пороговую классификацию, k-means,
n-граммы с `max_gap`, поуровневые ассоциации и дедупликацию, группировку
паттернов, отсутствие `lose_*` в паттернах, форму отчёта, схему карточек,
запись файлов и оба режима CLI (stdout / `--out-dir`).

---

## 9. Ограничения

* **Малая выборка:** 5 игр, 4 расы, 320 ходов. Статистика по расам и
  кластерам опирается на 1–2 игры; это иллюстрация метода, а не вывод о
  расах.
* **Клиентский взгляд VPA:** часть полей `-1`, старые ходы устаревают
  (`when`), ходы могут быть обрезаны. Правила описывают то, что видел игрок.
* **Эвристики нормализатора:** `build_ship`/`build_base` могут быть покупкой
  или обменом; `colonize` может быть захватом; `lose_*` может быть боем.
  Поэтому исходы фильтруются из действий.
* **Доминирование фоновых действий:** `move_ship` и `fuel_change` составляют
  большую часть последовательностей. N-граммы это отражают честно, а фильтр
  `max_antecedent_rate` убирает их из триггеров ассоциаций.
* **Ассоциация ≠ причинность:** `lift` и `confidence` говорят о совместной
  встречаемости за окно, а не о том, что A вызвало B. Окно `N=5` и границы
  фаз влияют на результат.
* **Кластеры эвристичны:** k-means на 5 точках с `k=4` почти вырожден;
  метки берутся из доминирующей доли центроида и могут повторяться
  (`-2`).
* **Фазы относительны:** трети диапазона ходов у разных игр не совпадают по
  абсолютному времени; `--phase-mode state` зависит от полноты данных о
  планетах и базах.
* **Нет валидации правил:** карточки помечены `draft: true`; каждое правило
  нужно проверять в турнире PHost (см. методику, §7).
* **Отчёты AAR не использованы:** `report_raw` отбрасывается при загрузке;
  поток «почему» из `otchet` остаётся отдельной задачей.

---

## 10. Воспроизведение

```bash
# извлечение по 5 нормализованным базам
python -m bots.tools.rule_extract \
  /tmp/opencode/vpanorm/out/001_01NOV3-3.RAR___VPA3.DB.jsonl \
  /tmp/opencode/vpanorm/out/013_CHYDRAM.RAR___VPA2.DB.jsonl \
  /tmp/opencode/vpanorm/out/014_CHYDRAS.RAR___VPA6.DB.jsonl \
  /tmp/opencode/vpanorm/out/035_G04P01.RAR___VPA1.DB.jsonl \
  /tmp/opencode/vpanorm/out/042_G3P3FLSH.RAR___VPA3.DB.jsonl \
  --out-dir /tmp/opencode/rule-extract --top 20

# альтернативы
python -m bots.tools.rule_extract /tmp/opencode/vpanorm/out \
  --cluster-method thresholds --phase-mode state --cards-scope race
```

Ключевые флаги: `--max-n`, `--window`, `--max-gap`, `--min-occurrences`,
`--min-confidence`, `--min-lift`, `--max-antecedent-rate`, `--k`,
`--cluster-method`, `--threshold`, `--phase-mode`, `--top`, `--card-top`,
`--cards-scope`, `--out-dir`.
