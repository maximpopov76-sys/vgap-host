# Playbook policy fields: factory/mine/happy targets (Stage 4D)

Дата: 2026-12-15. Статус: реализовано, default `off`/`shadow` поведение не меняется.

## Что добавлено

Три policy target'а из playbooks подключены end-to-end (RuleEngine policy -> enforce whitelist -> `EconomySettings` -> planner):

| Policy target | Поле `EconomySettings` | Значения | Семантика |
|---|---|---:|---|
| `economy.factory_target` | `factory_target: int \| None = None` | `"max"` -> `None`, `"none"` -> `0`, `int >= 0` -> cap | `None` = классический cap по населению. Иначе `factory_cap = min(population_cap, target)`. Bootstrap-фабрики тоже ограничиваются. Текущие фабрики выше target не сносятся (`_pay_for_builds` только строит). |
| `economy.mine_target` | `mine_target: int \| None = None` | `int >= 0` -> cap (также принимаются `"max"`/`"none"` по той же схеме) | `None` = классический cap по населению. Иначе `mine_cap = min(population_cap, target)`, включая bootstrap-шахты. Существующие шахты выше target не сносятся. |
| `economy.happy_target` | `happy_target: int = TAX_MARGIN_MAX_HAPPINESS` (60) | `int 0..100` | Порог для `max` tax margin: отрицательный margin (`-1.0`) разрешён только при `happiness > happy_target`; иначе margin `0.0`. Default 60 сохраняет прежнее поведение. |

## Изменённые файлы

- `vgap_bot/economy.py` — поля `EconomySettings`, `tax_margin(..., happy_target=None)`, `choose_colonist_tax`/`choose_native_tax` передают `settings.happy_target`, `production_targets` применяет factory/mine cap.
- `vgap_bot/playbook_enforce.py` — whitelist + маппинг/валидация новых targets; `VGAP_PLAYBOOK_TARGETS` фильтр работает как обычно.
- `tests/test_bot_economy.py` — caps (max/none/int/0/bootstrap/no-scrap/default None), happy_target boundary и влияние на colonist/native tax и `plan_economy`.
- `tests/test_playbook_enforce.py` — apply_policy applied/skipped/filter/no-mutation; G1/player1.rst (смоделирован ранний ход для правил early-phase) показывает applied `factory_target max -> None` (changed False), `mine_target 50`, `happy_target 62`; настройки доходят до `plan_economy`; off/shadow команды не меняются.

## Проверки

- `PYTHONPATH=. .venv/bin/python -m unittest tests.test_bot_economy tests.test_playbook_enforce -q` — 172 OK.
- `PYTHONPATH=. .venv/bin/python -m unittest tests.test_bot_economy tests.test_playbook_enforce tests.test_playbook_shadow tests.test_playbook_golden tests.test_rule_engine -q` — 238 OK.
- `PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -q` — OK (skipped=7).
- `ruff check vgap_bot/economy.py vgap_bot/playbook_enforce.py tests/test_bot_economy.py tests/test_playbook_enforce.py` — All checks passed.

## Ограничения

- Enforce остаётся opt-in (`off` по умолчанию); A/B/панель не запускались.
- `factory_target`/`mine_target` — глобальные настройки экономики (не per-planet). Per-object expansion targets не реализованы.
- `happy_target` влияет только на политику `max` (как и раньше margin применялся только к max); для `growth`/`balanced` поведение прежнее.
- PB-GEN-ECO-001/PB-FED-ECO-001 срабатывают по своим условиям фаз/правил; на G1 turn 65 (late) они не active, поэтому интеграционный тест моделирует early turn на том же RST.
