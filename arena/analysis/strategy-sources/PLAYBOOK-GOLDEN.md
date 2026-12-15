# PLAYBOOK-GOLDEN: golden shadow-прогон StrategyPlaybook

Дата: 2026-12-15. Фикстура: `arena/golden/playbook-shadow-s6004-r1-t1-5/`.
Тест: `tests/test_playbook_golden.py`. Инструмент сводки:
`bots/tools/playbook_shadow_report.py` (`tests/test_playbook_shadow_report.py`).

**v1-фикстура (2026-12-16, этап R2):** `arena/golden/playbook-shadow-v1-s6004-r1-t1-5/`,
тест `tests/test_playbook_v1_golden.py` — та же нормализованная сводка
(раса 1, ходы 1–5, warm-up), но bundle `playbooks-v1-draft.json` и отдельный
update-env `VGAP_PLAYBOOK_V1_GOLDEN_UPDATE=1`. V0-фикстура этим не меняется;
широкий shadow v1 на всех расах — в `PLAYBOOK-SHADOW-V1.md`.

## Что закреплено

Golden фиксирует **нормализованный shadow-результат** `StrategyPlaybook` на
архиве `arena/matches/s6004-t50-self-r1-11-std`: раса 1, ходы 1–5, warm-up с
хода 1, `VGAP_PLAYBOOK_MODE=shadow`, bundle по умолчанию
`arena/analysis/strategy-sources/playbooks-v0.json`, `intent_mode=off`.

По каждому ходу в `expected.json` хранятся только стабильные поля
bookkeeping-записи `playbook-shadow`:

- `fired` — уникальные rule_id (отсортированы);
- `unresolved` — rule_id -> имена неразрешённых features;
- `conflicts`;
- `policy` — target -> победившее значение;
- `targets` — target -> `{value, winner}`;
- `object_targets` — object key -> target -> `{value, winner}` (эффекты
  правил с `target_scope: object`, см. `PLAYBOOK-OBJECT-TARGETS.md`);
- `counts` (fired/entries, unresolved, targets, object_targets, objects,
  actions, skipped, planned, …) и `errors` (сейчас пусто).

Абсолютные пути, `state_path`, bundle-путь, timestamp и прочие
недетерминированные поля не сохраняются. `manifest.json` описывает матч,
расу, окно ходов, warm-up, режим shadow, относительный путь bundle и
политику сравнения; формат совместим с `arena/golden/README.md`, но
`bot_replay --check` для этой фикстуры не используется (её `expected.json` —
не hashes/счётчики replay, а shadow-сводка).

## Как запускать

```bash
# только golden-тесты (архивный тест скипается, если архива нет)
PYTHONPATH=. .venv/bin/python -m unittest tests.test_playbook_golden -q

# v1 golden (bundle playbooks-v1-draft.json, отдельная фикстура)
PYTHONPATH=. .venv/bin/python -m unittest tests.test_playbook_v1_golden -q

# сводка по готовому replay/shadow-каталогу
PYTHONPATH=. .venv/bin/python -m bots.tools.playbook_shadow_report \
    /tmp/opencode/shadow-replay --md shadow.md --json shadow.json --top 10

# сам shadow-replay (без PHost)
VGAP_PLAYBOOK_MODE=shadow \
VGAP_PLAYBOOK_BUNDLE="$PWD/arena/analysis/strategy-sources/playbooks-v0.json" \
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
  --match arena/matches/s6004-t50-self-r1-11-std \
  --race 1 --from-turn 1 --to-turn 5 \
  --out /tmp/opencode/shadow-replay --scratch /tmp/opencode
```

Тест делает два независимых replay (~2.5 с) и проверяет, что сводки совпадают
(детерминизм) и TRN-команды обоих прогонов идентичны (shadow не меняет
приказы), затем сравнивает первую сводку с `expected.json`.

## Как обновлять expected

Только после осознанного изменения (новые правила/фичи, Stage-изменения
shadow-слоя), предварительно прочитав diff сводки:

```bash
VGAP_PLAYBOOK_GOLDEN_UPDATE=1 PYTHONPATH=. .venv/bin/python \
    -m unittest tests.test_playbook_golden -q

# v1-фикстура обновляется только своим env (v0 не затрагивает):
VGAP_PLAYBOOK_V1_GOLDEN_UPDATE=1 PYTHONPATH=. .venv/bin/python \
    -m unittest tests.test_playbook_v1_golden -q
```

Тест перезапишет `expected.json` и завершится успешно; дальше обычный прогон
должен быть зелёным. Обновление без просмотра изменений скрывает регрессию,
которую фикстура должна ловить.

## Инструмент сводки

`python -m bots.tools.playbook_shadow_report <paths...> [--json PATH]
[--md PATH] [--top N]` принимает decisions-каталог, replay-каталог
(`decisions/` имеет приоритет над `raw-decisions/`, чтобы не считать записи
дважды), каталог архива или один JSONL-файл. Выбираются только
`kind=bookkeeping` записи с `command.name=playbook-shadow` (или
`inputs.mode == "shadow"`). Агрегируются fired (уникальные/всего),
распределение правил по ходам, unresolved features/rules, конфликты,
policy/targets winners и ошибки shadow. Выход детерминирован (JSON с
сортированными ключами). Старые логи без shadow дают пустую сводку и код 0;
несуществующий путь или каталог без `*.jsonl` — код 2.

## Ограничения

- Обе фикстуры (v0 и v1) покрывают один архив, одну расу и 5 ранних ходов;
  поздняя игра, другие расы и реальные конфликты правил не закреплены
  (для v1 широкий прогон — `PLAYBOOK-SHADOW-V1.md`, не golden).
- Сравнивается shadow-сводка, а не поведение приказов: неизменность TRN
  проверяется внутри теста (равенство двух shadow-прогонов), но не против
  `off`-прогона.
- `pconfig.src` из архива определяет `host_is_phost`/`esb`; при его изменении
  в архиве ожидания нужно обновлять.
- Внешние значения вроде `base_idle_turns`/`own_minefield_near_path` в тесте
  не передаются и остаются unresolved — это и закреплено.
