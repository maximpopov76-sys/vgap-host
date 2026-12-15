# Playbook policy fields: factory/mine/happy targets (Stage 4D)

Дата: 2026-12-15. Статус: реализовано, default `off`/`shadow` поведение не меняется.

## Что добавлено

Три policy target'а из playbooks подключены end-to-end (RuleEngine policy -> enforce whitelist -> `EconomySettings` -> planner):

| Policy target | Поле `EconomySettings` | Значения | Семантика |
|---|---|---:|---|
| `economy.factory_target` | `factory_target: int \| None = None` | `"max"` -> `None`, `"none"` -> `0`, `int >= 0` -> cap | `None` = классический cap по населению. Иначе `factory_cap = min(population_cap, target)`. Bootstrap-фабрики тоже ограничиваются. Текущие фабрики выше target не сносятся (`_pay_for_builds` только строит). |
| `economy.mine_target` | `mine_target: int \| None = None` | `int >= 0` -> cap (также принимаются `"max"`/`"none"` по той же схеме) | `None` = классический cap по населению. Иначе `mine_cap = min(population_cap, target)`, включая bootstrap-шахты. Это **потолок**, а не квота: cap по населению может быть ниже, а существующие шахты выше target не сносятся (`_pay_for_builds` только строит). |
| `economy.happy_target` | `happy_target: int = TAX_MARGIN_MAX_HAPPINESS` (60) | `int 0..100` | Порог для `max` tax margin: отрицательный margin (`-1.0`) разрешён только при `happiness > happy_target`; иначе margin `0.0`. Default 60 сохраняет прежнее поведение. |

## R4 (2026-12-16): tax targets и preferred warship

| Policy target | Поле настроек | Значения | Семантика |
|---|---|---:|---|
| `economy.colonist_tax_target` | `EconomySettings.colonist_tax_target: int \| None = None` | `int 0..100` | Guard **только для малых колоний**: применяется ниже классического порога 1 млн колонистов (`MIN_TAXABLE_COLONIST_CLANS`), где налог и так 0. На крупных колониях цель игнорируется и не может обнулить их налог. `None` (default) не меняет поведение. Это семантика `PB-GEN-ECO-003` (`scope: planet`, население < 1 млн), а не глобальный рычаг дохода. |
| `economy.native_tax_target` | `EconomySettings.native_tax_target: int \| None = None` | `int 0..100` | Верхняя граница налога аборигенов: cap поверх happiness/income-политики, только понижает и никогда не повышает. Аморфы, отсутствие аборигенов, порог счастья 30 и `MaxPlanetaryIncome` вычисляются до cap и сохраняются. |
| `fleet.preferred_warship` | `MilitarySettings.preferred_warship: str = ""` | непустая строка | Имя корпуса (регистронезависимая подстрока `HullSpec.name`, например `diplomacy`, `missouri`). Корпус ставится первым среди вооружённых кандидатов `plan_builds`; если раса не может его строить, эффекта нет. Пустая строка (default) сохраняет классический порядок. |

Выбор cap-семантики для налогов: правило ECO-003 задаёт `0`, ECO-004 — `6`, то есть
значения читаются как «не выше», а не «ровно». Для `native_tax_target` cap безопасен
(не может увеличить налог) и сохраняет уже существующие причины выбрать меньшую
ставку (счастье, потолок дохода); он проверяется граничными тестами `0`, `1`, `base`,
`100`.

Для `colonist_tax_target` A/B 07 (R5) показал, что глобальный cap неверен:
`PB-GEN-ECO-003` имеет `scope: planet` и условие «население < 1 млн», но скаляр в
`EconomySettings` обнулял налог на **всех** планетах империи (кредиты −90%,
warships −91.5%). Поэтому target применяется только ниже порога
`MIN_TAXABLE_COLONIST_CLANS`, где базовое поведение и так 0; на крупных колониях он
игнорируется. Это честная семантика правила-стража, а не рычага дохода.

## Изменённые файлы

- `vgap_bot/economy.py` — поля `EconomySettings`, `tax_margin(..., happy_target=None)`, `choose_colonist_tax`/`choose_native_tax` передают `settings.happy_target`, `production_targets` применяет factory/mine cap.
- `vgap_bot/playbook_enforce.py` — whitelist + маппинг/валидация новых targets; `VGAP_PLAYBOOK_TARGETS` фильтр работает как обычно.
- `tests/test_bot_economy.py` — caps (max/none/int/0/bootstrap/no-scrap/default None), happy_target boundary и влияние на colonist/native tax и `plan_economy`.
- `tests/test_playbook_enforce.py` — apply_policy applied/skipped/filter/no-mutation; G1/player1.rst (смоделирован ранний ход для правил early-phase) показывает applied `factory_target max -> None` (changed False), `mine_target 50`, `happy_target 62`; настройки доходят до `plan_economy`; off/shadow команды не меняются.
- R4: `vgap_bot/military.py` (`MilitarySettings.preferred_warship`, `plan_builds(..., preferred_warship=...)`, сортировка armed-кандидатов), `vgap_bot/economy.py` (`_target_cap`, cap в `choose_colonist_tax`/`choose_native_tax`), `vgap_bot/playbook_enforce.py` (три новых whitelist-target).
- R4 tests: `tests/test_bot_economy.py` (cap/never-raise/boundary/порог населения/`plan_economy`), `tests/test_bot_military.py` (`PreferredWarshipTests`: пусто = классический выбор, diplomacy/DIPLOMACY CLASS, неизвестный корпус, `plan_military`), `tests/test_playbook_enforce.py` (apply/invalid/filter; на G1 `native_tax_target 6` теперь applied вместо skipped).

## Проверки

- `PYTHONPATH=. .venv/bin/python -m unittest tests.test_bot_economy tests.test_playbook_enforce -q` — 172 OK.
- `PYTHONPATH=. .venv/bin/python -m unittest tests.test_bot_economy tests.test_playbook_enforce tests.test_playbook_shadow tests.test_playbook_golden tests.test_rule_engine -q` — 238 OK.
- `PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q` — OK (skipped=7).
- `ruff check vgap_bot/economy.py vgap_bot/playbook_enforce.py tests/test_bot_economy.py tests/test_playbook_enforce.py` — All checks passed.

## Проверки R4 (2026-12-16)

- `PYTHONPATH=. .venv/bin/python -m unittest tests.test_bot_economy tests.test_bot_military tests.test_playbook_enforce tests.test_playbook_v1_draft -q` — 568 OK.
- `ruff check` изменённых py-файлов — All checks passed.

## R5 (2026-12-16): исправление после A/B 07

Разбор: `PLAYBOOK-ENFORCE-AB-07.md`. Enforce-панель на seeds 6001–6003 дала
−35.8% MP; главные причины — глобальный `colonist_tax_target=0` и жёсткий
`mine_target=50`.

- `vgap_bot/economy.py`:
  - `choose_colonist_tax` больше не применяет `colonist_tax_target` к
    колониям ≥ 1 млн колонистов. Target действует только в ветке
    «малая колония» (`< MIN_TAXABLE_COLONIST_CLANS`), где ставка и так 0.
    Docstring поля и функции описывают это как guard правила ECO-003.
  - `choose_native_tax` сохраняет `native_tax_target` как обычный cap:
    аморфы/отсутствие аборигенов, порог счастья и `MaxPlanetaryIncome`
    вычисляются раньше и не меняются.
  - `mine_target` задокументирован как потолок, а не квота.
- `arena/analysis/strategy-sources/playbooks-v1-draft.json`: в
  `PB-GEN-ECO-001` (только v1 draft) `economy.mine_target` = 100 (верхняя
  граница источника 50–100). v0 и его golden не меняются.
- Tests: `tests/test_bot_economy.py` (guard ниже/на/выше порога, native
  exemptions/income cap, mine cap 100), `tests/test_playbook_v1_draft.py`
  (v0=50, v1 draft=100).

Проверки:

- `PYTHONPATH=. .venv/bin/python -m unittest tests.test_bot_economy tests.test_playbook_enforce tests.test_playbook_v1_draft -q` — OK.
- `ruff check` изменённых py-файлов — All checks passed.

## Ограничения

- Enforce остаётся opt-in (`off` по умолчанию); A/B/панель не запускались.
- R4: `defense.mine_policy`, `planet.garrison_min_clans`, `economy.base_priority` не реализованы в этом этапе (нужна отдельная логика выбора минных постановок/гарнизона/приоритета баз, а не только plumbing); `fleet.preferred_warship` действует только на уже доступный расе корпус и не форсирует tech.
- `factory_target`/`mine_target` — глобальные настройки экономики (не per-planet). Per-object expansion targets не реализованы.
- `mine_target` остаётся int-потолком; диапазон `[low, high]` не реализован (нижняя граница 50–100 документируется в правиле, cap = high).
- `happy_target` влияет только на политику `max` (как и раньше margin применялся только к max); для `growth`/`balanced` поведение прежнее.
- PB-GEN-ECO-001/PB-FED-ECO-001 срабатывают по своим условиям фаз/правил; на G1 turn 65 (late) они не active, поэтому интеграционный тест моделирует early turn на том же RST.
