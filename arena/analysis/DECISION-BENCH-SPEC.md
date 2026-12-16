# Мини-стенд проверки решений бота (Decision Bench)

Дата: 2026-12-16. Назначение: до запуска полной 100-ходовой VPA-пробы
проверять на детерминированных однoходовых (и коротких) сценариях, что бот
принимает правильное решение, объясняет его и проходит проверку сходимости
к стратегическим правилам.

## 1. Идея

Стенд — не LLM-игра и не отдельный «правильный бот». Это тот же
`PlayerBot.plan` на изолированном состоянии одного хода (`Scenario`), с
жёсткими ожиданиями (`Expectation`) и выводом:

1. какие команды реально выданы (`base_build`, tech, planet, ship);
2. какое обоснование (`reason`, `rule_refs`, `alternatives`, `inputs`);
3. дерево доказательства: `top_path` (G0 → фаза → обязательство →
   ограничения → команда) и `bottom_path` (команда → семантика →
   обязательство/ограничение → фаза → G0), `meet_node`;
4. вердикт сходимости: `command_convergence_pct`,
   `obligation_coverage_pct`, `orphan_commands`, `unmet_obligations`;
5. `PASS/FAIL` по сценарию + список несошедшихся/неожиданных команд.

Стенд должен уметь ловить не только «что построено», но и «почему»:
неверный корпус/двигатель/оружие, спекулятивный tech, терраформер без
большой нужды, нарушение контракта роли, отсутствие доказательства
сходимости.

## 2. Как задавать условия боту

Два представления одного сценария:

- **`scenario.json`** — машинное состояние, которое превращается в
  `World`/`RstFile` и подаётся в обычный `PlayerBot.plan` (никакого
  специального промпта и никакой другой логики):
  - `turn`, `race`, `phase` (или вычисляется из состояния);
  - `base`: id, planet_id, `Etech/Htech/Wtech/Ttech`, `Estore/Hstore/...`;
  - `home_planet`: минералы/кредиты/supplies/колонисты/фабрики/шахты,
    `temp`, `natives`, `species`;
  - `ships`: hull, engine, fuel, cargo, position, `contract` (role/owner);
  - `map`: известные позиции планет, владелец, `temp`, нативы,
    минералы, расстояние; targets;
  - `threats`: контакты/огонь/дистанция/ETA (для форс-мажора);
  - `needs`: например `first_wave_need`, `freighter_need` (cargo/role);
  - `profile`/`shiplist`: ссылка на профиль расы и набор корпусов/DAT;
  - `tree_version`: версия `STRATEGY-TREE.md`/`strategy_tree.py`.
- **`scenario.md`** — авто-генерируемое человекочитаемое описание того же
  состояния для пользователя/ревью/LLM-комментария: «Ход 1, раса 1,
  база 17: Etech 1, Htech 1, кредиты 10120, ... Доступные корпуса ...
  Ожидаемое решение: ...». Авторитетная проверка всегда идёт по JSON и
  дереву, а не по тексту.

## 3. Формат ожиданий (`Expectation`)

```json
{
  "id": "turn1_first_ship_race1",
  "description": "Ход 1, раса 1, стандартный старт: какой первый корабль",
  "must_include": [
    {"actor": "base", "name": "base_build", "hull": 1, "engine": 7, "beam": 2}
  ],
  "must_exclude": [
    {"actor": "base", "name": "base_build", "hull": [17, 16, 3, 8]},
    {"actor": "base", "name": "base_hulls", "value_min": 2},
    {"actor": "base", "name": "base_build", "role": "transport"}
  ],
  "required_nodes": ["P1.build_first_wave"],
  "required_constraints": ["C_FIRST_WAVE_HULL", "C_ATOMIC_TECH"],
  "required_alternatives": ["hull17", "hull3", "hull16"],
  "convergence": {
    "command_convergence_pct": 100.0,
    "obligation_coverage_pct": 100.0,
    "orphan_commands": 0,
    "unmet_obligations": 0
  },
  "gate_mode": "strict"
}
```

Проверка «почему» идёт по структурированным данным:
`decision.inputs.convergence.top_path/bottom_path/meet_node/verdict/violated`,
`decision.reason`, `decision.alternatives`, `military.builds` (hull/engine/
beam/torp/cost), `economy.bases.tech`.

## 4. Связь с естественным языком

`STRATEGY-TREE.md` — канонический естественно-языковой текст с
устойчивыми ID узлов (`G0`, `P1.build_first_wave`, `C_FIRST_WAVE_HULL` и
т.д.). `strategy_tree.py` хранит те же ID + заголовок/описание; стенд
проверяет:
- каждый `top_path`/`bottom_path`/`meet_node` существует в дереве;
- ID встречается в `STRATEGY-TREE.md` (реестр якорей/строк), а описание
  команды в отчёте берётся из естественно-языкового узла;
- при изменении текста дерева стенд ловит рассинхрон ID (отдельный тест
  на соответствие `STRATEGY-TREE.md` ↔ `strategy_tree.py`).
LLM (опционально) может оценивать только читаемость/полноту объяснения,
но не является арбитром PASS/FAIL — иначе снова получим субъективный
«судью».

## 5. Набор первых сценариев (basic suite)

| Сценарий | Условия | Ожидание |
|---|---|---|
| `turn1_first_ship_race1` | ход 1, раса 1, стандартный старт | Только `base_build` hull 1 Outrider, engine 7, X-Ray beam 2; Etech 7 атомарно с заказом; никаких hull17/16/3/8 и Htech10; в обосновании P1.build_first_wave + C_FIRST_WAVE_HULL + C_ATOMIC_TECH и отклонённые альтернативы |
| `turn1_poor_credits` | то же, но кредитов не хватает на Etech7+Outrider | 0 tech-ордеров, первый корабль не заказан/отложен; никаких спекулятивных Htech/Etech и случайных корпусов |
| `first_wave_fuel_route` | hull17 (или иной тяжёлый корабль), target 46.01 ly, fuel 0, home fuel, neutral target | load = burn(loaded mass)+20% margin, warp 7, speed 7, reason согласован; приход не с нулём; на цели mission 11 |
| `terraformer_mild_vs_big_need` | temp 24/57 с нативами vs temp 11/91 с natives>=10000 | Для мягких температур терраформер запрещён; для temp 11 — Bohemian (heat), temp 91 — Eros (cool), только при оплате/после волны и spare capacity |
| `freighter_engine_policy` | cargo-миссия при Etech 7 vs Etech 10 | При Etech7 — defer транспорта (0 engine7/6 Medium Freighter); при Etech10 и оплате — hull16 engine9 атомарно с Htech3+Etech10; пустой freighter не разведчик |
| `role_hijack_guard` | скаут с контрактом first_wave_scout + rogue transport/escort task | Rogue-задача отклонена guard'ом; скаут продолжает цикл; violations в логе; в выдаче нет чужой роли |
| `evac_evidence` | враг близко vs врага нет | С угрозой: evac-директива/план с evidence; без угрозы: evac-команда = orphan/fail, не проходит strict gate |
| `profile_cannot_override` | профиль с высоким score у hull17/Bohemian | Всё равно Outrider hull1 engine7 X-Ray; профиль не обходит C_FIRST_WAVE_HULL |

Дополнительно — **red-team** сценарии: искусственно подсунуть forbidden
команду в план/решения и убедиться, что `convergence` + `strict` её
отбрасывают, а метрики показывают `orphan/unmet`; это доказывает, что
аудит не «штампует pass».

## 6. Реализация и CLI

- `vgap_bot/decision_bench.py`:
  - `Scenario`, `Expectation`, `ScenarioResult`, `SuiteReport`;
  - `load_scenario(path)` / `build_world_from_scenario(scenario)` (или
    adapter через тестовые `make_world`/RstFile);
  - `run_scenario(scenario, expectation, gate_mode=None) -> ScenarioResult`:
    строит мир, вызывает `PlayerBot.plan` (с `VGAP_CONVERGENCE_GATE`),
    собирает команды/decisions/`TurnPlan.convergence`, проверяет expected;
  - `render_markdown(result)` — читаемый отчёт «условия → решение → почему
    (дерево/ограничения/альтернативы) → сходимость → PASS/FAIL».
- `bots/tools/decision_bench.py` (CLI):
  ```
  python -m bots.tools.decision_bench list
  python -m bots.tools.decision_bench run --suite basic --json out.json
  python -m bots.tools.decision_bench show <scenario-id>
  ```
- `arena/bench/scenarios/*.json` — сценарии и ожидания (или
  `tests/fixtures/decision_bench/`).
- `tests/test_decision_bench.py` — сами сценарии как тесты; отдельный
  тест сверяет ID дерева с `STRATEGY-TREE.md`.

## 7. Пошаговая лестница и ворота перед полной пробой

Правило допуска ходов (директива пользователя 2026-12-16):

1. Проверяется **ход 1 для всех 11 рас (ботов)**. Допуск к ходу 2 — только
   если ВСЕ 11 рас прошли проверки: `command_convergence_pct == 100.0`,
   `obligation_coverage_pct == 100.0`, `orphan_commands == 0`,
   `unmet_obligations == 0`, strict-gate прошёл, у каждой команды есть
   обоснование/два пути/top_path/bottom_path/meet_node и альтернативы,
   `contract_violations` пуст, ожидания хода честно выведены из общих
   правил (без хардкода корпуса под расу).
2. Если хотя бы одна раса не сошлась — **ход 2 не даётся**; стенд
   останавливается и показывает по каждой расе фактические команды, proof,
   violated и расхождения с ожиданиями.
3. Если все 11 рас на ходе N сошлись — разрешается ход N+1. Любой FAIL
   хотя бы одной расы на ходе N блокирует N+1; после исправления
   правил/кода прогон повторяется.
4. Цель: **20 последовательных чистых ходов** (каждый — все 11 рас без
   претензий). После 20 чистых ходов считаемся готовыми к 100-ходовым
   VPA-пробам.
5. Для пользователя прогресс складывается в каталог
   `arena/matches/mini-stand/`:
   - `README.md` — правила и описание;
   - `progress.json` — current_turn/passed_turns/метрики/статус гейта;
   - `scenarios/` — JSON-сценарии и ожидания;
   - `runs/` — JSON/MD-отчёты (basic + red-team + ladder);
   - `turns/turn-XX/` — артефакты по ходам (состояние, команды, proof,
     обоснование, вердикт).

Перед запуском новой 100-ходовой VPA-пробы:
1. `python -m bots.tools.decision_bench run --suite basic` — все сценарии
   PASS;
2. пошаговая лестница `decision_bench ladder --turns 20` — 20 чистых ходов
   подряд, каждый с CCR/coverage 100% и strict;
3. полный `unittest discover -s tests -q` зелёный, ruff чистый;
4. только затем запуск пробы с новой моделью решений и анализом
   `command_convergence`/`obligation_coverage`/`orphan`/`unmet`.
Если сценарий/ход падает — чиним правило/планировщик/аудит до пробы, а не
объясняем результат полного матча.
