# PLAYBOOK-V1-DRAFT (Stage 4G)

Дата: 2026-12-16. Статус: **draft / candidate** (НЕ заменяет `playbooks-v0.json` до shadow на архиве/golden и enforce A/B).

Артефакт: `arena/analysis/strategy-sources/playbooks-v1-draft.json`
Основа: копия v0 (`gen-early-econ-v0` + `fed-torp-refit-v0`) + отобранные кандидаты из `corpus-rules-v1.json` / `CORPUS-RULES-v1.md` (§3).

## Что включено

Всего в draft: **6 playbook, 57 правил** (v0: 2 playbook, 40 правил; добавлено 17).

### В `gen-early-econ-v0` (+10 правил)
Из §3.1 (готовые на существующих фичах), кроме PB-GEN-LOG-101:
- `PB-GEN-MIN-101` (global, strategic) — перекрывающиеся минные поля.
- `PB-GEN-CLK-101` (global, mechanic) — уязвимости клокера / анти-клок доктрина.
- `PB-GEN-NAT-101` (target, economic) — ценность bovinoid/reptilian.
- `PB-GEN-EXP-101` (fleet, strategic) — двухсредний колонизационный конвейер.
- `PB-GEN-ECO-101` (global, mechanic) — лимит шахт/фабрик vs налоговое счастье.
- `PB-GEN-CLK-102` (global, tactical) — web mines ловят клокеров 5%/ly.

Формализованные NAT (из §3.2, но feature `planet_native_type` уже ready в Stage 4F):
- `PB-GEN-NAT-102` (planet, economic) — avian: `planet_native_type == "avian"` + happiness>=70.
- `PB-GEN-NAT-103` (planet, pitfall) — amorphous: `planet_native_type == "amorphous"` + population>0, налог 0.
- `PB-GEN-NAT-104` (planet, economic) — insectoid: `planet_native_type == "insectoid"` + happiness>=70.
- `PB-GEN-NAT-105` (planet, strategic) — tech10 natives: `planet_native_type in ["humanoid", "amphibian", "ghipsoldal", "silicoid"]` + база.

### Новые минимальные race-playbook (draft)
- `borg-early-econ-v1-draft` (race 6, balanced, 2 правила): `PB-BRG-ECO-101`, `PB-BRG-MIL-101`.
- `cry-web-defense-v1-draft` (race 7, defensive, 2): `PB-CRY-DEF-101`, `PB-CRY-MIL-101`.
- `rob-econ-minelayer-v1-draft` (race 8, economic, 2): `PB-ROB-ECO-101`, `PB-ROB-MIL-101`.
- `emp-early-econ-v1-draft` (race 9, economic, 1): `PB-EMP-ECO-101`.

Расовые playbook минимальны (phases/policies/doctrine заглушечные, без counters/overrides, `extends_profile=null`) — только чтобы правила жили в корректном race-контейнере и проходили валидатор.

## Что исключено и почему

- `PB-GEN-LOG-101` (§3.1 в .md, но `provenance.status=disputed` в .md и .json): исключён по инструкции («не включать ... если ... спорный»). Требует отдельного решения после проверки PHOST towing.
- Весь §3.2 кроме NAT-102..105: `PB-LIZ-GRD-101`, `PB-LIZ-MIL-101`, `PB-BRD-INT-101`, `PB-GEN-DEF-101`, `PB-FAS-MIL-101`, `PB-FAS-MIL-103`, `PB-PRV-MIL-101`, `PB-PRV-LOG-101`, `PB-EMP-MIL-101`, `PB-GEN-MIL-101` — требуют новых race-specific missions/actions/features (не только native type).
- Весь §3.3: `PB-GEN-MIN-102` (disputed, host-specific), `PB-LIZ-DEF-101` (hypothesis), `PB-FAS-MIL-102` (disputed).

## Расхождения классификаций / ограничения

- **.md §3.1 vs provenance**: `PB-GEN-LOG-101` стоит в §3.1 «готовые на существующих фичах», но его статус `disputed` (и в .md, и в .json) — классификация «готовности фич» и «уверенности» расходятся. Приоритет по инструкции отдан .md/осторожности → исключён.
- **Грамматика выражений (string literals)**: парсер (`vgap_bot.strategy` / `playbook._FeatureParser`) теперь поддерживает строковые литералы в двойных и одинарных кавычках (`planet_native_type == "avian"`, `planet_native_type in ["humanoid", "silicoid"]`). Constant-token workaround (`avian`/... в `feature_vocabulary.extended`) удалён: NAT-102..105 резолвятся FeatureProvider'ом в runtime (см. shadow). Имена features по-прежнему должны быть идентификаторами `[A-Za-z_][A-Za-z0-9_]*`; строки допустимы как значения сравнения.
- **NAT-101** (не формализованный, но включён как есть из §3.1): остаётся на `planet_has_natives` без проверки типа; в shadow на G1 даёт `unresolved` на части объектов (нет подтверждённого контекста/значения для target-scope проверки в этом прогоне).
- **Race-playbook не оценивались на G1/Fed**: rule engine выбирает playbook по race; для G1 player1 (Fed, race 1) применялись general+fed, поэтому BRG/CRY/ROB/EMP правила не появлялись в trace (это ожидаемо, не ошибка).

## Валидация

Команда:
`PYTHONPATH=. .venv/bin/python -m vgap_bot.playbook validate arena/analysis/strategy-sources/playbooks-v1-draft.json`

Результат: **OK: 0 error(s), 20 warning(s)** (`6 playbook(s), 57 rule(s), 66 feature(s), 33 policy target(s), 24 action(s), 39 probe(s)`).

Предупреждения (не ошибки, часть унаследована от v0):
- L0 action `build.cheapest_useful`: economy has no settings field `build_queue` (optimistic) — унаследовано.
- L0 action `build.alchemy_ship`: military has no settings field `alchemy_goal` (optimistic) — унаследовано.
- L3 late phase stub в gen/fed/4 новых playbook — унаследовано/ожидаемо для draft.
- L1 fed `PB-FED-LOG-001`: fleet role `tanker` not in `FLEET_ROLES` (not compilable) — унаследовано из v0.
- L3 coverage status `draft-candidate` у новых race playbook — ожидаемо.
- L3 cross-playbook conflict `PB-FED-ECO-003 <-> PB-GEN-ECO-001` (layering general+race not defined) — унаследовано из v0.
- L2 unused action `mission.mine_sweep` / 21 unused probes — унаследовано из v0.

## Shadow-прогон (RuleEngine)

Команда:
`PYTHONPATH=. .venv/bin/python -m vgap_bot.rule_engine --bundle arena/analysis/strategy-sources/playbooks-v1-draft.json --rst games/G1/player1.rst --json`

Результат: **exit 0, падений нет**.
- turn 65, race 1 (Fed), phase late: fired: 27, trace: 50, unresolved: 26, conflicts: 3.
- NAT-102..105 больше не unresolved (по 7 объектов, `unresolved: 0`):
  - `PB-GEN-NAT-102` (avian), `PB-GEN-NAT-103` (amorphous), `PB-GEN-NAT-104` (insectoid) — matched/fired по 1 на реальном G1;
  - `PB-GEN-NAT-105` (tech-native набор) — resolved на 7 объектах, matched 0 (на G1 нет подходящей планеты с базой/ранней фазой).
- `PB-GEN-NAT-101` остаётся unresolved (2 target-объекта: «no planet record for this object») — не связано со строковой грамматикой.
- 3 conflicts — объявленные `PB-GEN-ECO-004` vs NAT-102/103/104 на `economy.native_tax_target`, разрешены приоритетом (NAT выше); это следствие того, что правила начали резолвиться.
- BRG/CRY/ROB/EMP не в trace для G1/Fed (race mismatch) — ожидаемо.

## Тесты / ruff

- `tests/test_playbook_v1_draft.py`: 7 тестов, включая runtime-резолв NAT-102..105 через FeatureProvider на синтетическом мире (и отрицательные кейсы для чужого native type).
- `tests/test_playbook.py`: string literals (двойные/одинарные кавычки), `in [...]`, escape, ошибка незакрытой строки, specificity.
- `tests/test_playbook_features.py`: `planet_native_type == "avian"` резолвится FeatureProvider'ом.
- Targeted: `PYTHONPATH=. .venv/bin/python -m unittest tests.test_playbook tests.test_playbook_features tests.test_rule_engine tests.test_playbook_v1_draft` → **130 tests OK**.
- Shadow/golden: `tests.test_playbook_shadow tests.test_playbook_golden` → **31 tests OK**.
- Fuzz 500: `validate ... --fuzz --samples 500` → **0 conflicts, 0 unbound actions, 0 out-of-scope**; 4 never-fired (NAT-102..105: fuzzer даёт generic string `"value"`, а не native type).
- `ruff check` изменённых py-файлов → см. отчёт субагента.

## Изменённые файлы

- `arena/analysis/strategy-sources/playbooks-v1-draft.json` (NAT-102..105 на string literals, constant-token workaround удалён).
- `vgap_bot/strategy.py` (токенизатор/парсер: строковые литералы).
- `vgap_bot/playbook.py` (identifier-скан не смотрит внутрь строк).
- `tests/test_playbook.py`, `tests/test_playbook_features.py`, `tests/test_playbook_v1_draft.py`.
- `arena/analysis/strategy-sources/PLAYBOOK-V1-DRAFT.md` (этот отчёт).

Не менялись: `playbooks-v0.json`, `corpus-rules-v1.json`, golden/архивы.

## Следующий шаг

1. Shadow на архиве/golden для v1 draft (не только G1/Fed): проверить trace/unresolved на BRG/CRY/ROB/EMP и на планетах с нативами.
2. После shadow — enforce A/B (отдельный этап), только потом замена v0.
