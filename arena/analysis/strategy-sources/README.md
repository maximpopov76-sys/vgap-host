# strategy-sources: корпус знаний для `StrategyPlaybook`

Каталог собственных (не чужих) материалов по стратегиям VGA Planets: схемы,
выжимки правил и пилотные плейбуки. Сырьё корпуса лежит локально в
`data/strategy-sources/` и в git не попадает.

## Файлы

| Файл | Что это |
|---|---|
| `SOURCE-INVENTORY.md` | Инвентаризация источников DOS_F/web: что есть, ценность, права, объём. |
| `PLAYBOOK-SCHEMA.md` | Схема `StrategyPlaybook`: поля, словари, семантика, приоритеты, валидация L0–L5, компиляция в `StrategyProfile`. |
| `DERIVED-RULES-v0.md` | Читаемая выжимка 40 пилотных правил с provenance, уверенностью и пометками `[MECH]`/`disputed`/`obsolete`. |
| `playbooks-v0.json` | Машиночитаемая версия тех же правил (валидный JSON), два плейбука: `gen-early-econ-v0`, `fed-torp-refit-v0`. |

## Правила пополнения

1. **Сырьё не коммитить.** Архивы, распакованные тексты, FIDO-эхо, PDF журналов,
   индексы и эмбеддинги держать в `data/strategy-sources/` (gitignored).
2. **В git только собственные выжимки.** Короткий пересказ + точная ссылка
   (файл/раздел/автор/год) + `provenance` в `playbooks-v0.json`.
3. **Не копировать длинные чужие тексты.** Цитата допустима только короткая и с
   атрибуцией; полный текст остаётся локально.
4. **Права.** FIDO_ECH и The Planeteer не публиковать; приватный репозиторий —
   максимум для внутреннего корпуса. При подготовке публичного релиза
   спорные материалы исключаются отдельной проверкой.
5. **Каждое правило проверяемо.** У правила есть `expected`/`probes` или
   `no_probe_reason`; если пробы нет — добавить её в `probe_gaps` и, в Stage 3,
   в `bots/tools/pattern_probes.py`.
6. **Механика отдельно от стратегии.** Если правило верно только для HOST,
   PHost или конкретной host-опции — `mechanics_dependent: true` и
   `checked_against: ["PHost formulas.html §..."]`.
7. **Противоречия не сглаживать.** Два источника расходятся → `status:
   disputed` + описание обоих вариантов; решает эксперт или JEV-тест.
8. **Новые плейбуки** добавлять в `playbooks-v0.json` (или отдельный
   `playbooks-<тема>.json`) и прогонять валидатор:

   ```bash
   python -m json.tool arena/analysis/strategy-sources/playbooks-v0.json >/dev/null
   # Stage 3:
   python -m vgap_bot.playbook validate arena/analysis/strategy-sources/playbooks-v0.json \
       --fuzz --seed 20261215 --samples 500 --report /tmp/opencode/playbook-report.json
   ```

## Связь с остальным проектом

- `bots/STRATEGY-PROFILE.md`, `vgap_bot/strategy.py` — исполнимый слой профилей.
- `bots/STRATEGY-EARLY-GAME.md` — проектная спецификация ранней стратегии.
- `arena/analysis/patterns.json` + `bots/tools/pattern_probes.py` +
  `arena/analysis/MEASUREMENT.md` — наблюдаемые дефекты, пробы и пороги.
- `bots/rules/SUMMARY.md`, `bots/rules/cards/*.json` — статистические
  draft-профили из реальных игр (свидетельство, не истина).
- `arena/analysis/STRATEGY-KNOWLEDGE-BASE.md` — решение «markdown/JSON как
  источник правды, поиск по корпусу как вспомогательный слой».
