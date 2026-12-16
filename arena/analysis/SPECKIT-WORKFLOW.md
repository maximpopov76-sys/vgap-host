# Spec Kit в workflow проекта (установка и использование)

Дата: 2026-12-16. Установлено и подключено к OpenCode в этом репозитории.

## Что установлено

- CLI: `specify-cli 1.5.1` через `uv tool install specify-cli`
  (`~/.local/bin/specify`).
- Интеграция: `opencode` (официальная встроенная интеграция Spec Kit).
- Параметры init: `--configure-ignore-file --events false`.
  - Команды Spec Kit лежат в `.opencode/commands/` и вызываются в чате
    OpenCode через точку: `/speckit.specify`, `/speckit.plan` и т.д.
  - Runtime-event плагин `.opencode/plugin/speckit-events.ts` и локальный
    `opencode.json` не создавались (`--events false`). При необходимости
    события можно включить позже через
    `specify integration upgrade opencode --integration-options="--configure-ignore-file"`.
- Расширения:
  - `bug` (v1.0.2): `/speckit.bug.assess`, `/speckit.bug.fix`,
    `/speckit.bug.test`;
  - `assess` (v1.0.3): `/speckit.assess.intake`, `research`, `define`,
    `shape`, `decide`.
- `--configure-ignore-file` добавил в корневой `.ignore`:
  `!.specify/`, `!.specify/**` и исключения локальных конфигов/workflow-runs,
  чтобы OpenCode/ripgrep видел скрытую `.specify/`.
- `.specify/memory/constitution.md` заменён на рабочую конституцию проекта
  (принципы оркестратора+субагентов, двух деревьев/сходимости, тестов,
  ответственных решений, git-чистоты, отчётности/TTS). Каноническими
  остаются корневые `CONSTITUTION.md`, `PROCESS.md`, `ATTENTION.md`,
  `STRATEGY-TREE.md`.

Важно про git:
- `.specify/` и `.ignore` — отслеживаются в репозитории;
- `.opencode/` в проекте git-ignored (правило «не коммитить `.opencode/`»),
  поэтому `.opencode/commands/speckit.*.md` живут локально в рабочем месте.
  После свежего клона/на другой машине их можно восстановить командой
  `specify integration install opencode` (или повторить `specify init --here
  --force --integration opencode --integration-options="--configure-ignore-file --events false"`).
- `specify integration status` — OK, default integration `opencode`.

## Как использовать в нашем workflow

### 1. Новая ограниченная фича (SDD)

В чате OpenCode (после перезапуска/новой сессии, чтобы команды
зарегистрировались):

1. `/speckit.specify <что сделать и границы совместимости>` — создать
   спецификацию в `.specify/features/<feature>/spec.md`.
2. Обычно: `/speckit.clarify` (спорные требования) и/или
   `/speckit.checklist` (контроль качества спецификации).
3. `/speckit.plan <архитектурные ограничения>` — план против реального
   репозитория и нашей конституции.
4. `/speckit.tasks` — разбить на задачи.
5. `/speckit.analyze` — проверить согласованность spec/plan/tasks.
6. `/speckit.implement` — реализация (в нашем проекте код/тесты пишут
   субагенты по ТЗ оркестратора; Spec Kit-план используется как источник
   задач и критериев).
7. `/speckit.converge` — найти оставшиеся разрывы; добавлять задачи и
   повторять implement/converge до `Converged`.

Для нашего проекта в каждый пункт/ТЗ обязательно включать:
- ссылку на верхнюю рамку (`ATTENTION.md`, `STRATEGY-TREE.md`,
  `RULES-CONSISTENCY-AUDIT.md`), фазу/роль/ограничения;
- критерии проверки: targeted/full unittest, ruff, пробы/replay;
- для решений бота — требование сходимости двух деревьев
  (`command_convergence`/`obligation_coverage`, orphan/unmet = 0);
- обновление HANDOFF/роадмапа и локальный коммит после зелёных тестов.

### 2. Багфикс

```
/speckit.bug.assess "симптом и контекст" slug=<короткий-slug>
/speckit.bug.fix slug=<короткий-slug>
/speckit.bug.test slug=<короткий-slug>
```

Отчёты лежат в `.specify/bugs/<slug>/`; фикс принимается только при
verdict `verified`. Удобно для багов вроде «6 kt топлива на долёт»,
«engine 7 на транспорте», «терраформер не по нужде».

### 3. Оценка идеи до разработки

```
/speckit.assess.intake "<идея>" slug=<slug>
/speckit.assess.research slug=<slug>
/speckit.assess.define slug=<slug>
/speckit.assess.shape slug=<slug>
/speckit.assess.decide slug=<slug>
```

Артефакты в `.specify/assessments/<slug>/`; итог `go` передаётся в
`/speckit.specify`, `kill` — документированный отказ, `needs-clarification`
— вопросы пользователю.

### 4. Когда НЕ использовать Spec Kit

- Не использовать для мелких однострочных правок/рутинных коммитов — это
  лишний оверхед; для них достаточно наших обычных ТЗ/тестов.
- Не дублировать `CONSTITUTION.md`/`PROCESS.md`/`ATTENTION.md` в
  `.specify`: конституция Spec Kit — адаптированная рабочая копия, канон
  остаётся в корне.
- Не давать Spec Kit-командам право менять правила верхнего уровня без
  явного решения пользователя (они — процесс-обёртка, а не высшая власть).
- Не коммитить `.opencode/commands/` (нарушает правило `.opencode/`); при
  желании воспроизводимости на других машинах описать установку в HANDOFF.

## Практический первый пилот

Лучший первый пилот — текущий блок «два сходящихся дерева» или следующий
багфикс ранних фаз: создать короткую спецификацию/план/задачи через
Spec Kit, реализовать через субагентов, проверить `converge` и наши
`command_convergence`/`obligation_coverage`, затем решить, стоит ли
распространять процесс на все крупные фичи.
