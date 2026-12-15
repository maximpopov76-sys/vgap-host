# Decision Log: отчёт о реализации

Дата: 2026-12-12. Спецификация: `bots/DECISION-LOG.md`.
Требование пользователя: каждая команда, ушедшая в TRN, должна иметь
объяснение, почему она отдана.

## 1. Что сделано

### `vgap_bot/decisions.py` (новый модуль)

- `Decision` — dataclass с полями `turn`, `race`, `timestamp`, `actor`,
  `command`, `summary`, `reason`, `rule_ref`, `inputs`, `alternatives`,
  `confidence`.
  - `actor` = `{"kind": "ship"|"planet"|"base"|"empire", "id": n}`;
  - `command` = `{"code": int, "name": str, "value": ...}`;
  - `rule_ref` принимает строку или список и нормализуется в список;
  - `validate()` проверяет обязательные поля (`turn`, `race`, `actor`,
    `command`, `reason`, `rule_ref`), диапазоны (`race` 0..11,
    `confidence` 0..1) и формат каждой ссылки на правило;
  - `to_dict()` валидирует запись и возвращает её в порядке полей
    спецификации (готово для JSONL).
- `DecisionError` — ошибка неполной или некорректной записи.
- `Rule sources`: `expert:`, `mined:`, `bot:`, `race:`, `mech:`,
  `heuristic:`; `validate_rule_ref()` отвергает неизвестный префикс,
  пустую деталь и строку без `:`.
- `decision_for_command()` — единая точка создания записи из
  `TrnCommand`: сам определяет actor по коду команды и подставляет
  читаемое имя команды.
- `DecisionLog`:
  - буфер записей по ходу и расе;
  - запись `bot-logs/<game>/turnNNN/raceN.jsonl`, `raceN.md` и
    `turnNNN/index.md`;
  - создание каталогов, нумерация хода `turnNNN` (3 цифры);
  - `enabled=False` или `directory=None` полностью отключает лог:
    `record()` ничего не хранит, `write()` не создаёт каталогов;
  - `records()`, `count`, `turns`, `clear()` для анализа.

### Встраивание в планировщики

| Файл | Что добавлено |
|---|---|
| `economy.py` | `PlanetPlan.reason_refs`, `BasePlan.reasons/reason_refs`; причины для построек, налогов, обороны, базы, cargo и технологий базы |
| `military.py` | `task_rule_refs()` (миссия/движение/топливо/Hisss/колонизация/бой); `task_commands`, `build_commands`, `refuel_commands`, `military_commands` получили необязательный `decisions=[...]`, `turn`, `race` и пишут по одной записи на каждую TRN-команду |
| `strategy.py` | `StrategyState.decision()` — запись о выбранной фазе, доктрине и налоговой политике со ссылкой `race:<profile-id>` |
| `player.py` | `TurnPlan.decisions/decision_log`; `planet_commands`/`ship_commands`/`build_commands` пишут решения для каждой команды; `ensure_command_decisions()` — страховка «каждая команда имеет запись»; `PlayerBot(decisions_dir=...)`, `write_decisions()`, запись лога в `play_file()` |

### CLI и игнор

- `python -m vgap_bot play ... --decisions-dir DIR` (по умолчанию
  `bot-logs`), плюс `--no-decisions`.
- `bot-logs/` добавлен в `.gitignore` проекта.

## 2. Какие источники используются в rule_ref

| Префикс | Пример в логе | Где |
|---|---|---|
| `expert:E0` | `expert:E0` | рост фабрик (экономика уже работает) |
| `expert:E1` | `expert:E1` | топливо/движение, заправка, сбор топлива |
| `expert:E2` | `expert:E2` | лимит кораблей, постройка на базе, база на планете |
| `expert:E3` | `expert:E3` | Hissssss ящеров |
| `expert:E4` | `expert:E4` | колонизация |
| `race:<id>` | `race:liz-aggressive-v1`, `race:fed-economic-v1` | стратегический контекст; Hisss |
| `mech:<formula>` | `mech:fuel`, `mech:chappy`, `mech:nhappy`, `mech:build-cost`, `mech:combat` | формулы PHost и механики |
| `bot:<source>#<fun>` | `bot:romulus#fuelCheck` | резерв топлива в духе Romulus |
| `heuristic:<name>` | `heuristic:factory-first`, `heuristic:tax-policy`, `heuristic:campaign` | собственные эвристики |

`mined:<card>#<n>` поддерживается валидацией и тестами, но пока не
эмитится: планировщики ещё не потребляют правила из
`bots/rules/cards/*.json`. Это честное ограничение, а не тишина: там, где
внешнего источника нет, ставится `heuristic:` с описанием.

## 3. Покрытие команд (песочница)

Песочница: `/tmp/opencode/decisions_test/G1` (копия `games/G1`;
исходный каталог только читался). 10 рас, два хода: бот пишет TRN, затем
PHost отыгрывает ход, затем бот играет второй ход.

| Ход | TRN-команд | Decision-записей | Команд без причины |
|---|---:|---:|---:|
| 1 (расы 1–10) | 229 | 239 | 0 |
| 2 (расы 1–10) | 246 | 256 | 0 |

Разница 10 записей на ход — это по одной стратегической записи
(`command.code = 0`, `name = "strategy"`) на расу; она не является
TRN-командой, но объясняет настройки планировщиков. Для хода 2 проверка
сопоставлением мультимножеств `(код команды, id цели)` дала `missing 0`
для всех 10 рас.

### Пример JSONL (фрагмент)

```json
{"turn": 2, "race": 2, "timestamp": "2026-12-12T02:12:36", "actor": {"kind": "planet", "id": 348}, "command": {"code": 23, "name": "factories", "value": 201}, "summary": "planet 348: factories = 201", "reason": "grow industry: factories 200 -> 201; factories are built before mines and defences", "rule_ref": ["expert:E0", "heuristic:factory-first"], "inputs": {"target": 201, "current": 200}, "alternatives": [], "confidence": 0.6}
```

### Пример Markdown

```markdown
## 3. planet #348 · factories (`0x17`)

**Summary:** planet 348: factories = 201

**Why:** grow industry: factories 200 -> 201; factories are built before
mines and defences

**Rules:** `expert:E0`, `heuristic:factory-first`

**Confidence:** 0.60

**Inputs:** `current=200`, `target=201`
```

## 4. Тесты

- `tests/test_decisions.py` — 22 теста: схема и порядок полей, валидация
  обязательных полей, `rule_ref` из разрешённых источников, запись
  JSONL/MD/index, фильтрация записей, отключение лога, покрытие команд на
  всех RST из `games/G1`, ключевые решения (фабрики, налоги, топливо,
  Hisss, стратегия), CLI-опция, запись лога через `play_file`.
- Полный набор: `610 tests ... OK (skipped=3)`.

## 5. Ограничения

- `mined:` пока только принимается, но не используется: нет подключения
  карточных правил к планировщикам.
- `DecisionLog` копит записи в памяти и пишется явно (`write()`), а
  `PlayerBot` делает это в `play_file()`; `plan()` файлов не создаёт.
- Имя игры берётся из каталога RST (`G1`), иначе `game`.
- Ротации логов нет: спека говорит о росте, сейчас это просто
  каталог-на-ход.
- Причина не делает решение правильным: запись фиксирует гипотезу,
  которую можно сверить с результатом следующего RST.
