# PLAYBOOK-SHADOW-V1: широкий shadow-прогон v1-draft (Stage R2)

Дата: 2026-12-16. Архив: `arena/matches/s6004-t50-self-r1-11-std`.
Bundle: `arena/analysis/strategy-sources/playbooks-v1-draft.json`
(6 playbook, 57 правил; валидатор: 0 errors / 20 warnings).
PHost/JEV не запускались; прогон — `bot_replay` по архивным RST, режим shadow.

## Команда

```bash
VGAP_PLAYBOOK_MODE=shadow \
VGAP_PLAYBOOK_BUNDLE="$PWD/arena/analysis/strategy-sources/playbooks-v1-draft.json" \
VGAP_PLAYBOOK_CONTEXT_JSON= VGAP_PLAYBOOK_HOST_IS_PHOST= \
VGAP_PLAYBOOK_HOST_TYPE= VGAP_PLAYBOOK_ESB= \
PYTHONPATH=. .venv/bin/python -m bots.tools.bot_replay \
  --match arena/matches/s6004-t50-self-r1-11-std \
  --from-turn 1 --to-turn 10 \
  --out /tmp/opencode/shadow-v1-wide-r1-11-t1-10 --scratch /tmp/opencode
# wall time: 33.6 s, exit 0

PYTHONPATH=. .venv/bin/python -m bots.tools.playbook_shadow_report \
  /tmp/opencode/shadow-v1-wide-r1-11-t1-10 \
  --json /tmp/opencode/shadow-v1-wide-report.json \
  --md /tmp/opencode/shadow-v1-wide-report.md --top 100
```

`pconfig.src` архива даёт `host_is_phost`/`esb` (остальные playbook-env пустые,
как в golden-тесте). Для честного сравнения v0 тем же кодом сегодня сделан
второй прогон с `playbooks-v0.json` (32.4 s, `--out /tmp/opencode/shadow-v0-wide-r1-11-t1-10`).

## Итоги v1

- 110 replay-записей (расы 1–11 × ходы 1–10); **110 shadow-записей** в логе;
- **39 уникальных правил** из 57 сработали, всего **2653 срабатывания**
  (`counts.fired` по записям; уникальных пар правило×ход/раса — 1563);
- shadow-ошибок: **0**; replay-ошибок: **0** (`replay.json: errors=[]`);
  parse-ошибок отчёта: **0**; команд TRN: 5227, decisions: 4588;
- **команды TRN бит-в-бит совпадают с v0-shadow прогоном на тех же кодах**
  (`commands_sha256` равны по всем 110 ходам/расам) — shadow по-прежнему
  не меняет приказы;
- конфликтов: **191 запись**, все `kind=declared`, разрешены приоритетом
  (см. ниже); equal-key неразрешённых конфликтов нет.

### Сравнение с v0

| Прогон | Shadow в логе | Уникальных правил | Срабатываний | Конфликтов | Ошибок |
|---|---:|---:|---:|---:|---:|
| v0 survey 2026-12-15 (`PLAYBOOK-SHADOW-SURVEY.md`) | 106 | 26/40 | 2085 | 30 (`LOG-001/002`, equal-key) | 0 |
| v0 тем же кодом 2026-12-16 | 106 | 26/40 | 2085 | **0** | 0 |
| **v1 2026-12-16** | **110** | **39/57** | **2653** | **191 declared** | **0** |

Отличия, которые важно не перепутать:

1. **106 vs 110 — артефакт лога, а не оценки.** `DecisionLog` с `RepeatBook`
   (`vgap_bot/decisions.py`) схлопывает bookkeeping-запись, если actor/command/
   reason совпал с предыдущим ходом; reason shadow-записи — только счётчики
   (`N fired, M unresolved, K conflicts`). У v0 на этом окне записи нет на
   4 ходах: (раса 2, ход 8), (4, 8), (8, 6), (10, 9) — отсюда ровно +4 у старых
   правил v1 (`PB-GEN-DEF-003`, `PB-GEN-ECO-001/004/007`, `PB-GEN-EXP-003`,
   `PB-GEN-LOG-001/003/005` 106→110, `PB-GEN-DEF-004` 51→55 и т.д.).
   У v1 в этом окне подавленных записей не оказалось (110/110), но метод
   подсчёта по логу в принципе может терять ходы — для enforce A/B это учитывать.
2. **Конфликты v0 survey устарели.** Сегодняшний v0-прогон даёт 0 конфликтов:
   `PB-GEN-LOG-001/002` переведены на `target_scope: object`, глобального
   equal-key конфликта больше нет. Все 191 конфликт v1 — новые declared-пары
   от новых правил (см. ниже), приоритет разрешает детерминированно.
3. Сопоставимые приросты именно от бандла v1 — новые правила в таблице ниже
   плюс сдвиги policy-победителей (NAT-налоги, `happy_target`,
   `fleet.roles.escort` у Fed, `mine_policy`).

## По расам

Срабатывания — сумма `counts.fired`; уникальных — число rule_id, встреченных
хоть раз на расе за ходы 1–10. Конфликты — число записей в сводке.

| Раса | Уникальных правил | Срабатываний | Конфликтов | Новое расовое правило |
|---:|---:|---:|---:|---|
| 1 (Fed) | 32 | 313 | 27 | — (generic+NAT) |
| 2 (Liz) | 23 | 224 | 28 | — |
| 3 (Bird) | 19 | 200 | 19 | — |
| 4 (Fas) | 21 | 229 | 11 | — |
| 5 (Pri) | 19 | 212 | 10 | — |
| 6 (Borg) | 22 | 290 | 17 | `PB-BRG-ECO-101` 10/10 |
| 7 (Cry) | 22 | 254 | 16 | `PB-CRY-DEF-101` 5/10 (ходы 6–10) |
| 8 (Rob) | 22 | 265 | 20 | `PB-ROB-ECO-101` 10/10 |
| 9 (Emp) | 23 | 228 | 15 | `PB-EMP-ECO-101` 7/10 (ходы 1–7) |
| 10 (Reb) | 18 | 221 | 17 | — |
| 11 (Pir) | 21 | 217 | 11 | — |

Расовые playbook выбираются по расе игрока, как и ожидалось: BRG/CRY/ROB/EMP
срабатывают только на своих расах (6/7/8/9), на остальных их нет в trace.

## Новые правила (17)

«Ходов» — число записей ход/раса (из 110), где правило в fired.
«Побед» — число ходов, где правило назван winner в `totals.policy`
(по одному глобальному победителю на target/ход, поэтому fired ≠ побед).

| Правило | Ходов | Расы | Побед / ключевой target | Комментарий |
|---|---:|---|---:|---|
| `PB-GEN-ECO-101` | 110 | все | 110 (`factory_target=max`, `mine_target=50`), 100 (`happy_target=60`) | дублирует `PB-GEN-ECO-001` каждый ход (declared-конфликт 110×), значения общие те же, новое — только `happy_target` |
| `PB-GEN-MIN-101` | 55 | все | 15 (`mine_policy=chokepoints`), 30 (`roles.minelayer=1`) | значение то же, что у `PB-GEN-DEF-004`; winner сместился с DEF-004 |
| `PB-GEN-CLK-101` | 40 | все, кроме 6 | 40 (`roles.escort=1`) | на Fed (раса 1, ходы 7–10) тихо перекрывает `PB-FED-MIL-001`: escort 2→1 без declared-конфликта (235 > 230) |
| `PB-GEN-EXP-101` | 36 | все (раса 1 дважды дольше) | 36 (`roles.supply_freighter=1`) | `colony_freighter=2` перекрыт `PB-GEN-EXP-001` (=4) |
| `PB-GEN-NAT-105` | 32 | 1,2,4,5,6,7,8,9,10,11 | 29 (`base_priority=high`) | строковый литерал резолвится на реальных планетах |
| `PB-GEN-NAT-102` (avian) | 31 | 1,2,6,7,8,9 | 20 (`native_tax_target=11`) | выигрывает у `PB-GEN-ECO-004` (=6) по declared-конфликту |
| `PB-GEN-NAT-104` (insectoid) | 31 | 2,3,6,8,9,10 | 16 (`native_tax_target=8`) | то же, приоритет всего +1 (141 vs 140) |
| `PB-GEN-CLK-102` | 25 | 1,2,4,5,7,8,11 | 11 (`mine_policy`), 21 (`minelayer=1`) | значение `chokepoints` — как раньше |
| `PB-GEN-NAT-103` (amorphous) | 19 | 1,2,3,4,6,8,9,11 | 19 (`native_tax_target=0`) | выигрывает у `PB-GEN-ECO-004` |
| `PB-BRG-ECO-101` | 10 | 6 | 10 (`alchemy_priority=early`) | все ходы 1–10 расы 6 |
| `PB-ROB-ECO-101` | 10 | 8 | 10 (`alchemy_priority`), 8 (`build_priority`) | все ходы 1–10 расы 8 |
| `PB-EMP-ECO-101` | 7 | 9 | 7 (`base_priority`, `build_priority`) | ходы 1–7; дальше `bases>=2 and planets>=8` |
| `PB-CRY-DEF-101` | 5 | 7 | 0 глобальных побед | ходы 6–10 (threat≥2); `mine_policy` на этих ходах выигрывает counter `C-GEN-01`/другие — значение то же |
| `PB-BRG-MIL-101` | 0 | — | — | `when: in_mid …` — окно 1–10 целиком early, правило не упражнялось |
| `PB-ROB-MIL-101` | 0 | — | — | `when: in_mid …` — то же |
| `PB-CRY-MIL-101` | 0 | — | — | `when: neighbor_race == 7` в playbook расы 7: `neighbor_race` — раса сильнейшей угрозы; для самого Кристалла свое-имя угрозой быть не может. Условие выглядит мёртвым — пересмотреть до enforce |
| `PB-GEN-NAT-101` | 0 | — | — | scope `target`: `planet_has_natives` unresolved на 55 записях (см. ниже); не срабатывает |

Главный результат этапа: **NAT-102..105 на строковых литералах резолвятся
на реальном архиве** — 31/19/31/32 ходов, и ни одного unresolved по
`planet_native_type` (в unresolved только 6 правил, NAT-102..105 среди них нет).

## Unresolved

| Фича | Записей ход/раса | Правила |
|---|---:|---|
| `base_idle_turns` | 110 | `PB-GEN-ECO-005` |
| `target_has_fuel` | 99 | `PB-GEN-LOG-001`, `PB-GEN-LOG-002` |
| `target_is_planet` | 99 | `PB-GEN-LOG-001`, `PB-GEN-LOG-002` |
| `planet_has_natives` | 55 | `PB-GEN-NAT-101` (55), `PB-FED-EXP-002` (4, раса 1) |
| `own_minefield_near_path` | 9 | `PB-FED-MIL-011` |

Новое против v0 — только строка `PB-GEN-NAT-101`: на planet-scope та же фича
резолвится (`PB-GEN-ECO-004` и NAT-102..105 работают), на target-scope
объекты без записи планеты остаются unresolved.

Не сработали вовсе (18 из 57): старые 14 из v0 survey
(`PB-GEN-ECO-005`, `PB-GEN-ECO-006`, `PB-GEN-DEF-001`, `PB-GEN-LOG-004`,
`PB-FED-ECO-003`, `PB-FED-MIL-003…007`, `PB-FED-MIL-009…011`, `PB-FED-EXP-002`)
плюс 4 новых выше (`PB-BRG-MIL-101`, `PB-CRY-MIL-101`, `PB-ROB-MIL-101`,
`PB-GEN-NAT-101`).

## Конфликты

Все 191 — `kind=declared`, `resolved_by=priority`, target в trace не записан
(`target: None` — формат declared-пары, не значение):

| Пара | Ходов | Победитель | Значения |
|---|---:|---|---|
| `PB-GEN-ECO-001` ↔ `PB-GEN-ECO-101` | 110 | `PB-GEN-ECO-101` (135 > 130) | общие цели одинаковы (`max`/`50`); разница — `happy_target=60` |
| `PB-GEN-ECO-004` ↔ `PB-GEN-NAT-102` | 31 | `PB-GEN-NAT-102` | `native_tax_target` 11 vs 6 |
| `PB-GEN-ECO-004` ↔ `PB-GEN-NAT-104` | 31 | `PB-GEN-NAT-104` | 8 vs 6 |
| `PB-GEN-ECO-004` ↔ `PB-GEN-NAT-103` | 19 | `PB-GEN-NAT-103` | 0 vs 6 |

Дополнительно найдено **необъявленное перекрытие**: `PB-GEN-CLK-101`
(`fleet.roles.escort=1`, приоритет 235) на расе 1 ходах 7–10 сдвигает
победителя с `PB-FED-MIL-001` (`escort=2`, 230) на себя — значение меняется
2→1 без declared-конфликта. В enforce это нужно решать осознанно
(declared-пара или whitelist только по target).

## Golden-фикстура v1

`arena/golden/playbook-shadow-v1-s6004-r1-t1-5/` (`manifest.json` +
`expected.json`), тест `tests/test_playbook_v1_golden.py` — по образцу v0:
два независимых replay расы 1 ходов 1–5 с v1-bundle, сравнение нормализованной
сводки с expected и TRN между прогонами, skip без архива, обновление через
`VGAP_PLAYBOOK_V1_GOLDEN_UPDATE=1`. Существующая v0-фикстура не тронута.
Соло-прогон golden совпал срезом wide-прогона (раса 1, ходы 1–5) бит-в-бит;
против v0 golden разница только добавлениями: `PB-GEN-ECO-101`,
`PB-GEN-EXP-101`, `PB-GEN-NAT-102` (ходы 1–5), `PB-GEN-NAT-103` (ходы 4–5).

## Вердикт готовности к enforce A/B

**Готов к ограниченному enforce A/B (whitelist), не готов к blanket-enforce
всех 57 правил и замене v0.**

За:

- 110/110 shadow, 0 ошибок host/replay/shadow, TRN идентичны v0-shadow
  по всем ходам — shadow-слой с v1 стабилен;
- новые расовые правила срабатывают строго на своих расах; NAT на строковых
  литералах работает на реальных данных (113 ход/раса суммарно по NAT-102..105);
- конфликты детерминированы приоритетом, equal-key тупиков нет.

Против blanket-enforce (решить в whitelist/до enforce):

1. `PB-CRY-MIL-101` — условие, похоже, недостижимо в собственном playbook;
   `PB-BRG-MIL-101`/`PB-ROB-MIL-101` (in_mid) и `PB-GEN-NAT-101` (target-scope
   unresolved) на реальных данных не упражнялись — их в первый whitelist не брать.
2. `PB-GEN-ECO-101` каждый ход declared-конфликтует с `PB-GEN-ECO-001`;
   для enforce нужен один канонический владелец `factory_target`/`mine_target`
   (значения одинаковы, новое только `happy_target=60`).
3. Необъявленное перекрытие `PB-GEN-CLK-101` → `PB-FED-MIL-001` по
   `fleet.roles.escort` (2→1 на Fed ходах 7–10) — осознанное решение или declared.
4. Старые unresolved (`base_idle_turns` 110, `target_*` 99) остаются как есть;
   18 правил в окне не упражнялись (late/situational/mid) — enforce для них
   вслепую.
5. Подсчёт shadow по логу подвержен `RepeatBook`-схлопыванию (v0 потерял
   4 записи из 110) — в A/B сравнивать TRN/команды, а не только число записей.

Рекомендуемый первый whitelist A/B: уже работающие на архиве и однозначные
по значениям правила/targets (ECO-101 только `happy_target` либо пара с
ECO-001 как единое целое, NAT-102/103/104 по `native_tax_target`, NAT-105 по
`base_priority`, BRG/ROB/EMP-ECO по своим расам), с обязательным тестом
«off/shadow не меняют команды вне whitelist» и A/B на панели.
