# Инвентаризация источников стратегий для `StrategyPlaybook`

Дата: 2026-12-15. Автор: исследовательский субагент (ветка `arena/analysis/strategy-sources`).
Область: `/home/max/DOS_F` (read-only) + web. Матчи/JEV не запускались.
Связанный документ: `arena/analysis/STRATEGY-KNOWLEDGE-BASE.md`.

Задача: найти и оценить источники правил/доктрин верхнего абстрактного уровня бота,
отделить стратегию от механики/мусора, оценить объём извлечения и права.

## 1. Краткий итог (топ-5)

| # | Источник | Почему |
|---|---|---|
| 1 | `FAQ&DOC/VGAPHINT.TXT` | Готовый англоязычный свод советов Usenet: все 11 рас, anti-race warfare, мины, базы, экономика, типичные ошибки. 123 КБ чистого текста. |
| 2 | `FAQ&DOC/vf120305.rar` / `vf190604.rar` (VPL3 FAQ, 76 док.) | Русский курируемый FAQ-корпус: стратегии по всем расам (`VP_ST01..09`), общая стратегия (`VP_STRAT`), дипломатия, бой, мины, аборигены, PBP, обзоры кораблей (`VPLITER*`). ~784 КБ текста. |
| 3 | `FAQ&DOC/FIDO_ECH/*.RAR` (VGA.PLANETS echo) | 76 771 сообщение, 128 МБ текста 1995–2006. Содержит полный 47-серийный `VPL3 FAQ`, «трактат о птицах», тысячные ветки по усилению рас, реальные разборы партий и ошибок. Шумно, но это самый глубокий слой. |
| 4 | `FAQ&DOC/sites/Shaskov.rar` | Зеркало старого фан-сайта: FAQ по всем 11 расам, beginner FAQ, tactics, special ships, friendly codes, host order, tip8 (Klingon, 33 КБ). ~150 КБ стратегически релевантного текста из 1.46 МБ всех страниц. |
| 5 | `FAQ&DOC/PLN09P.ZIP`, `PLN10P.ZIP` + `PLN01H..05H`, `PLNTR7-8`, `PLANET06` | Журнал The Planeteer, выпуски 1–10: «Master at Arms», «So You Wanna Be a Privateer», Birdmen, Host Sequence и др. 9/10 уже извлекаются в текст (148+173 КБ символов). |

Близко к топу: `FEDS.DOC` (полный гайд по Федерации, Word 6), `PIRATE.TXT` (гайд по
Приватерам), `STRAT.RAR` (ру-стратегии Фашистов/Приватеров), `ARCHIV/BASES/REPORTS`
(отчёты игроков о партиях).

## 2. Полная таблица источников

| Источник | Путь / размер | Что внутри | Польза | Сложность | Следующие шаги |
|---|---|---|---|---|---|
| VGAPHINT | `FAQ&DOC/VGAPHINT.TXT`, 123 813 Б, 2060 строк | Usenet hints v9 (ноя 1994): general/hosting, планеты/базы, корабли, минные поля, расы A–K, аборигены, anti-xxx warfare A–K | **high** | низкая (plain text) | нормализовать, разбить по разделам, извлечь правила |
| RACE_01..11 | `FAQ&DOC/RACE_*.TXT` + `RACES.TXT`, 80 967 Б | Способности рас, host-опции, таблицы кораблей (механика PHost/HOST), не доктрина | medium (правила/`action_bindings`) | низкая | вытянуть race abilities как факты; см. PH_DOCS1 |
| STRAT.RAR | `FAQ&DOC/STRAT.RAR`, 15 940 Б → 34 303 Б | `VP_ST04A` (Фашисты), `VP_ST05A/B` (Приватеры, включая разбор партии GameA) | **high** | низкая | это подмножество vf-пака — дедуп по тексту |
| VPL3 FAQ pack | `FAQ&DOC/vf120305.rar` 261 489 Б, `vf190604.rar` 255 472 Б → 76 файлов, ~784 КБ | `VP_ST01..09`, `VP_STRAT`, `abc*.faq`, `begin*.faq`, `VP_ALLIA/BATTL/CLOAC/MINES/NATIV/FOLK/FORML/HISTR/ORDER`, `VPLITER1/3/5.FAQ`, `RACE_PM`, `pbp`, `plist22.*` | **high** | низкая | взять 2005-ю версию за канон, 2004-ю — для diff |
| SUNTZI | `FAQ&DOC/SUNTZI.ZIP`, 20 564 Б → 56 125 Б, 1961 строка | «Сунь-Цзы», перевод на русский; общая военная доктрина, не VGA-специфика | medium (doctrine) | низкая | использовать как общий слой принципов, не как правила |
| Shaskov site | `FAQ&DOC/sites/Shaskov.rar`, 4 088 366 Б → 1168 файлов, 9.27 МБ | 359 HTML-страниц (11 race FAQ, beginner FAQ, tactics, tips, special, FC, order, battles, VPA FAQ), 29 `tip*.txt`, `tppmsgs` — лог Teleport Pro | **high** | низкая-средняя (HTML→text, cp1251) | отобрать ~21 страницу (151 497 символов), нормализовать |
| FIDO echo (JAM) | `FAQ&DOC/FIDO_ECH/*.RAR` + `VGAP19~1.RAR`, 16 архивов, ~59 МБ сжатых | VGA.PLANETS echo: 76 771 сообщение, 128.1 МБ текста, 1995–2006; JDT/JDX/JHR/JLR | **high** (но шумно) | средняя: JAM-парсер уже написан; нужна фильтрация/суммаризация | см. §3.6 |
| VGA2000–2003 text dumps | `FIDO_ECH/VGA2000.RAR` … | Текстовые экспорты эхи (CP866), напр. VGA2000: 21 077 163 Б, «Сооб : 1 из 11388», узел 2:5031/21 | medium | низкая | использовать для сверки/дедупа с JAM, не хранить дважды |
| OTC reports | `ARCHIV/BASES/REPORTS/VVHOST~1..7.OTC`, `BORG`, `G04P04~1`, `GAM6TXT.RAR` | 7 отчётов игроков + большие нарративы (VVHOST~3 = 166 КБ, BORG = 297 КБ, G04 = 39 КБ), UTF-8 с участками mojibake | medium (кейсы, ошибки, реальные партии) | низкая-средняя (чистка кодировки) | нормализовать, нарезать по игрокам/ходам |
| The Planeteer 1–10 | `FAQ&DOC/PLN01H..05H.ZIP`, `PLANET06.ZIP`, `PLNTR7-8.ZIP`, `PLN09P.ZIP`, `PLN10P.ZIP` | Журнал: статьи по тактике, обзоры кораблей, host sequence | **high** | средняя: 9/10 → pdftotext уже работает; 1–8 = WinHelp (.HLP), нужен helpdeco/декодер | извлечь 9/10 сейчас; 1–8 отложить до инструмента |
| FEDS.DOC | `FAQ&DOC/FEDS.ZIP` → `FEDS.DOC`, 57 344 Б (Word 6) | Гайд по Федерации для HOST 3.2+: анализ каждого корабля, матчапы со всеми расами, экономика, тактика | **high** | низкая (`catdoc` уже даёт 37 430 символов) | извлечь catdoc → md, почистить таблицы |
| PIRATE.TXT | `FAQ&DOC/PIRATE.ZIP`, 20 508 Б | «Personal Logs of Buck-da-Buccaneer»: полноценный гайд по Приватерам | **high** | низкая | конвертировать, выделить правила |
| QREF2 | `FAQ&DOC/QREF200.ZIP`, 38 926 Б | Quick reference sheet 29.03.95 | low-medium (справочник) | низкая | использовать как глоссарий |
| PLN_FAQ | `FAQ&DOC/PLN_FAQ1.ZIP`, 8 665 Б | Механика работы с RST/TRN/PL10 | low (механика) | низкая | в слой механик, не в доктрину |
| HITTABLE | `FAQ&DOC/HITTABLE.ZIP`, 47 949 Б | Таблицы урона оружия/щитов (c) AVI 1995 | medium (тесты/бой) | низкая | парсить в таблицы для тестов боевой модели |
| PH docs | `PH_DOCS1.RAR` 158 322 Б; `DOCS.RAR` 180 468 Б; `DOCS.ZIP` 264 355 Б | PHost: formulas, missions, commands, config, FAQ, wormhole, alliance, PVCR, OOB | low для доктрины, **high** для `action_bindings`/`rules` | низкая | индексировать как механику |
| Host rules | `RULES.RAR` 47 173 Б; `HOSTLIST.ZIP`; `FORMATS.RAR` 58 999 Б; `MOVEMENT.ZIP` 80 946 Б | `.RUL` рас, форматы файлов, формулы движения | low-medium (механика) | низкая | в механику; движение полезно для action-модели |
| BOTS docs | `BOTS/ADM112/ADMIRAL.TXT`, `TACTICAL.PKG`, `s_lord/SPACELRD.TXT`, `Q/Q.DOC`, `ACP422/*.DOC` | Поведение готовых AI/флот-менеджеров: scoring, tactical package, приоритеты | medium (идеи для policies) | низкая | прочитать, выделить эвристики |
| Web: starworlds | `https://starworlds.narod.ru/Game/VGAPlanet/rules.htm`, 45 915 Б → 24 399 символов | Обзор механики и пошаговой игры по-русски | low-medium | низкая (curl -k: у сертификата не то имя) | не хранить в репо; ссылка в manifest |
| Web: внешние FAQ | ukrfaq.narod.ru, faqs.org.ru, firedrake.org, planets.nu | Копии/переводы старых FAQ, канонический английский alt.games FAQ, документация planets.nu | medium (сверка) | низкая | использовать для проверки версий, не дублировать корпус |

Мусор/битые: `HHH11.RAR`, `HHHDMB.RAR`, `G9TXT.RAR` (0 файлов, ошибки 7z);
`DNEPR.ZIP` (шутка с JPEG), `FWBMP.ZIP`/`*.JPG`/`*.GIF`, `1` (usage unrar),
`PDK/*.CPP` (исходники хоста), `SUPLY`, `MAP.MK`, `Ph3`, клиенты VPA.

## 3. Детали по источникам

### 3.1. VGAPHINT.TXT — высокоценный, чистый

`HINTS begun by Roger Burton-West ... Continued by Gordy Pine` (v9, ноя 1994).
Структура: I. General playing/hosting; II. Planet-side/starbase; III. Ships;
IV. Mine fields; V. Race specific (Federation, Lizard, Birdmen, Fascist,
Privateer, Cyborg, Crystal, Evil Empire, Robot, Rebel, Colony);
VI. Natives; VII. Anti-xxx warfare по всем 11 расам.
Это почти готовый набор `doctrine`/`policies`/`common pitfalls`, но 1994 года:
нужны проверка на актуальность (PHost/Host 3.x) и разметка версии.

### 3.2. RACE_01..11 — это правила, не стратегия

Каждый файл: способности расы, host-опции (`AllowSuperRefit`, `RaceTaxRate`,
`MaxPlanetaryIncome` и т.п.), таблицы кораблей. Полезно для `rules` и
`action_bindings` (что раса может/не может), но не даёт доктрины «что делать».
Дублируется/дополняется `PH_DOCS1.RAR` и `RULES.RAR`.

### 3.3. vf FAQ pack / STRAT.RAR

`vf120305.rar` (2005) и `vf190604.rar` (2004) — архив FAQ-документации
конференции VGA.PLANETS, собирался на 2:5062/1, 2:5062/3, 2:5070/666,
официально обработан в 2:5030/1198 (`FILE_ID.DIZ`: «VPL3 FAQ by 2:5030/1198»).
76 файлов в каждой версии, в 2005-й — обновления. Внутри смешаны:
- стратегии по расам: `VP_ST01` … `VP_ST09` (9 файлов, в т.ч. проверенные `VP_ST04A/B` — Фашисты и `VP_ST05A/B` — Приватеры);
- общая стратегия и тактика: `VP_STRAT`, `VP_BATTL`, `VP_MINES`, `VP_CLOAC`;
- дипломатия: `VP_ALLIA`; аборигены: `VP_NATIV`; PBP: `pbp`;
- обзоры кораблей: `VPLITER1/3/5.FAQ`;
- новичкам: `BEGIN.FAQ`, `begin2.faq`;
- Q&A: `abc1..3.faq`, `other666.faq`, `RACE_PM`.

Это самый удобный для извлечения корпус: текст уже курирован, авторы указаны
в шапках («From : … 2:xxxx/yy»), кодировка CP866.

### 3.4. SUNTZI.TXT

Полный русский перевод «Искусства войны» (1961 строка). К VGA не привязан,
но полезен как верхний слой `doctrine` (темп, информация, экономика усилий,
избегание истощения). Автор перевода не указан — правовой статус перевода
неопределён, хранить только внутри.

### 3.5. Shaskov.rar

Зеркало старого фан-сайта (Teleport Pro, ~2000 г.). 1168 файлов: 359
HTML-страниц, 29 `tip*.txt`, остальное — картинки/навигация/лог ошибок
`tppmsgs`. Релевантные страницы (21 шт., 151 497 символов):
`fed/lizard/bird/fascist/privateer/cyborg/crystal/evil/robotic/rebel/colonies.html`,
`begin.html`, `begin-1.html`, `tactics.html`, `tips.html`, `special.html`,
`fc.html`, `order.html`, `battles.html`, `tip8.html` (большой гайд по Klingon),
`tip24.html`. Язык смешанный: русские FAQ + английские статьи (например,
Donovan's Federation Guide в `tactics.html`). Авторство страниц почти не
указано — provenance восстанавливается только по сайту-источнику.

### 3.6. FIDO_ECH: формат, объём, темы

Архивы: JAM message base (`JDT` текст, `JDX` индекс, `JHR` заголовки, `JLR` last-read).
JAM-парсер написан мной в `/tmp/opencode/strategy-sources/parse_jam.py`
(фикс. заголовок 76 байт, subfields: `LoID ushort, HiID ushort, datlen ulong`,
JDX — записи по 8 байт: CRC32 + offset в JHR). Текст — CP866, CRLF.
Прогнаны все базы 1995–2006:

| Год | Сообщений |
|---|---|
| 1995 | 67 |
| 1996 | 1577 |
| 1997 | 10 359 |
| 1998 | 15 652 |
| 1999 | 11 431 |
| 2000 | 11 372 |
| 2001 | 8 206 |
| 2002 | 5 009 |
| 2003 | 4 572 |
| 2004 | 4 272 |
| 2005 | 2 286 |
| 2006 | 1 968 |
| **Итого** | **76 771** (128.1 МБ текста) |

Есть готовый текстовый экспорт `VGA2000` (21 МБ; заголовок «Сооб : 1 из 11388»,
узел 2:5031/21) и аналогичные VGA2001–2003 — почти тот же контент, что и JAM
(11388 против 11372 сообщений за 2000), т.е. это дубликаты-снимки; хранить JAM
+ один слой дедупликации.

Классификация объёма (грубые фильтры):
- 12 499 сообщений (47.1 МБ) содержат слова стратегия/тактика/совет/гайд/hint/FAQ/новичок;
- 8 204 — более узкий фильтр (стратег/тактик/совет/подсказка/гайд/hint/tip/новичок);
- 26 383 упоминают расу; разбивка по темам: Privateer 1199, Robot 862, Colony 781,
  Lizard 748, Bird 731, Borg 684, Crystal 678, Federation 586, Rebel 570,
  Fascist 419, Empire 282;
- 332 сообщения длиннее 15 КБ (крупные статьи, FAQ, разборы);
- 240 сообщений с UUE-вложениями (документы/шаблоны VPA);
- ~1354 сообщения-анонса новых игр, ~4119 «отчёт/результат/рейтинг»;
- одна ветка «усиление фаша» — **1493** сообщения.

Примеры тем (реальные Subject): `чего боится фаш?`, `усиление фаша`,
`falcon hyp и gravity well`, `kr2 лизард. 2/2`, `1+2 vs 5+7`,
`b-host: game f - game over`, `вопpос новичка.`,
`трактат о птицах... [n/N]`, `VPL3 FAQ [05/47]: стратегия игры - фашисты (4)`.

Главный готовый артефакт: полный комплект **VPL3 FAQ** (47 секций, 533 107 Б),
собранный из VGAP2001: секции 01–11 «Стратегия игры» (Федерация, Лизард, Птицы,
Фашисты ×2, Приватер, Борг, Кристалл, Имперец, Робот, общая), далее дипломатия,
бой, мины/штормы, формулы, аборигены, описания рас, история, азбука.
Каждая секция атрибутирована цитируемым авторам (`От: Dmitriy Romanov 2:463/246.21`
и т.п.). Это, по сути, россыпь `doctrine`+`policies`+`pitfalls` по всем расам.

Чего в FIDO много и это надо резать: анонсы игр, r-list/рейтинги, UUE,
технические разборы хоста/клиентов, личные перепалки.

### 3.7. OTC-отчёты

`VVHOST~1..7.OTC` (264 811 Б суммарно, один файл 166 КБ) + `BORG` 297 062 Б +
`G04P04~1` 38 865 Б + `GAM6TXT.RAR` (8 файлов отчётов игр: `.BRD/.EVL/.FAS/.GM/.PR1/.PR3/.RE1/.REB`).
Сюжеты: игровые отчёты участников Game A (Cyborg, Birdman, «Крис», Evil,
Colonies, финал), в формате «ход → мысли → что сработало/нет». Ценность:
реальные `common pitfalls`, примеры тайминга, оценки рас в живой партии;
против механики хост-отчётов (GAM6TXT) — только нарративы.
Проблема: файлы UTF-8, но `BORG` и часть `G04P04~1` — двойная кодировка
(mojibake), нужно чинить; отчёты длинные, без структуры.

### 3.8. The Planeteer (журнал)

Выпуски 1–10: `PLN01H..05H.ZIP`, `PLANET06.ZIP`, `PLNTR7-8.ZIP` (WinHelp),
`PLN09P.ZIP`, `PLN10P.ZIP` (PDF+TXT). Тексты 9/10 уже извлекаются
(`pdftotext`: 148 470 и 172 790 символов). Примеры статей: «Master at Arms»,
«So You Wanna Be a Privateer», «The Birdmen: Not Just Sneaking Around»,
«Host Sequence», «The Privateer's Need for a Loki», «Glossary».
Выпуски 1–8 упакованы в WinHelp `.HLP`; 7z их не читает, нужен `helpdeco`
или иной декодер. Это самая ценная «журнальная» часть корпуса и главный
кандидат на ручное извлечение после 9/10.

### 3.9. Прочие текстовые документы

- `FEDS.DOC` (Word 6, 57 КБ): разбор кораблей Федерации, матчапы со всеми
  расами, экономика, советы по Super Refit и т.п. `catdoc` работает.
- `PIRATE.TXT` (20 КБ): гайд по Приватерам (rob, tow, метеоры, экономика).
- `QREF2.TXT`: справочник/шпаргалка, не стратегия.
- `HITTABLE` (48 КБ): таблица «weapon/shield power/damage» (c) AVI 1995 —
  полезно для тестов боевой модели.
- `PLN_FAQ`: работа с RST/TRN.

### 3.10. Хост-документация (не доктрина, но `rules`/`action_bindings`)

`PH_DOCS1.RAR`: CONFIG, FORMULAS, MISSIONS, COMMANDS, ALLIANCE, WORMHOLE, PVCR,
OOB, FAQ и др. `DOCS.RAR/ZIP`: HOST320.DOC, PLANETS.DOC, REPORTS.DOC, VPA.FAQ.
`FORMATS.RAR`: форматы файлов. `MOVEMENT.ZIP`: формулы движения (нормальный и
гравитационный колодец, исходник на Pascal + готовые txt-таблицы).
`RULES.RAR`/`HOSTLIST.ZIP`: `.RUL` файлы рас/хостов. Всё это нужно для
семантики действий, но не отвечает «что делать».

### 3.11. BOTS

`ADMIRAL.TXT` (Kenneth A. Strom): флот-менеджер, tactical package, scoring.
`SPACELRD.TXT` (Soeren Andersen и др., freeware): AI-игрок.
`Q.DOC` (The Q, shareware): AI-игрок «как человек».
`ACP422/ACP.DOC`, `Cplayer`, `dPlayer`, `vpc`: документация компьютерных игроков.
Ценность средняя: готовые эвристики приоритетов/оценки флота, которые можно
сравнить с нашими `policies`, но это не правила VGA и не проверенные стратегии.

### 3.12. Web

`https://starworlds.narod.ru/Game/VGAPlanet/rules.htm` доступен (45 915 Б,
24 399 символов текста), но только с `curl -k`: сертификат выписан на другое
имя. Содержимое — обзор механики и пошаговой игры для начинающих (планеты,
базы, корабли, миссии, мины, расы), стратегии мало.
Поиск также дал внешние точки сверки: `ukrfaq.narod.ru` (копия русского FAQ),
`faqs.org.ru` (перевод старого FAQ), `firedrake.org/roger/vgap/faq.html`
(канонический alt.games.vga-planets FAQ), `planets.nu` docs и `zxpress.ru`.
Их стоит использовать для проверки версий/цитат, не дублируя в корпус.

## 4. Оценка объёма работ по извлечению

### 4.1. Объём материала

| Слой | Объём | Что это |
|---|---|---|
| Курированные документы (VGAPHINT, vf-пак, Shaskov-страницы, FEDS, PIRATE, SUNTZI, Planeteer 9/10) | ~2–2.5 МБ текста (30–40 документов) | авто-извлекаемо уже сейчас |
| The Planeteer 1–8 | ~0.8–1.5 МБ (оценка) | нужен WinHelp-декодер |
| FIDO echo | 128.1 МБ; 47.1 МБ в стратегических кандидатах; после дедупа/шума ~25–35 МБ | JAM-парсер готов |
| OTC-отчёты | ~0.65 МБ | авто + чистка кодировки |
| Хост-доки/форматы | ~1–2 МБ | авто, это механика |
| Web | ~0.1 МБ | разово |

### 4.2. Что автоматизируется

Уже автоматизировано в этой сессии:
- распаковка RAR/ZIP/ARJ (`7z`), в т.ч. вложенных;
- JAM → JSONL (`parse_jam.py`), 76 771 сообщение;
- CP866 → UTF-8 (Python);
- PDF → text (`pdftotext`, The Planeteer 9/10);
- DOC → text (`catdoc`, FEDS.DOC).

Автоматизируемо дальше:
- HTML → text, снятие mojibake, чистка телеграфных артефактов;
- дедуп: SHA-256 нормализованного текста, сверка VPL3 FAQ из FIDO с vf-паком,
  сверка VGA2000-текста с JAM;
- фильтр шума: UUE (`^begin [0-9]{3}`), анонсы, r-list, служебные сообщения;
- группировка в ветки по `ReplyTo`/`MSGID`;
- SQLite FTS5 индекс с `chunk_id`, `source_path`, `author`, `date`;
- разбиение на секции по маркерам (`########`, `────────`, `Subj :`).

### 4.3. Что требует LLM/человека

- Классификация каждого сообщения/страницы: раса, фаза игры (early/mid/late),
  тема (economy/defense/aggression/diplomacy/anti-race/pitfall), тезис.
- Суммаризация веток (например, 1493 сообщения «усиление фаша» — это
  многомесячный спор; нужна сводка «аргумент → контраргумент → вывод»).
- Извлечение правил в схему `when/then/unless/expected` + ссылка на цитату.
- Разрешение противоречий между 1994, 1997, 2001 и 2005 годами и между
  HOST и PHost; проверка на устаревшие host-опции.
- Ручной аудит: всё, что попадёт в `StrategyPlaybook` и тем более в тесты.

### 4.4. Приоритетный план

1. **Быстрый слой (1–2 итерации):** VGAPHINT, vf120305 (76 док.), STRAT,
   PIRATE, FEDS.DOC, Shaskov 21 страница, VPL3 FAQ 47 секций.
   Это ~1.5–2 МБ, все читаемы уже сейчас.
2. **FIDO-слой:** загрузить JSONL в FTS5; выкинуть UUE/анонсы/отчёты;
   сгруппировать ветки; отобрать топ-ветки по размеру и плотности
   стратегических терминов; суммаризировать по 10 расам + темам.
3. **The Planeteer:** 9/10 сразу; 1–8 после установки WinHelp-декодера.
4. **OTC:** нормализовать кодировку, извлечь нарративы по игрокам/ходам.
5. **Проверка/консолидация:** сопоставить тезисы с `RACE_*.TXT`,
   `PH_DOCS1`, `HITTABLE`; противоречия пометить `conflict` и решать
   экспертом или симуляцией.

## 5. Структура корпуса

Сырьё и индексы — локально, в gitignore (`data/` уже игнорируется):

```
data/strategy-sources/            # локально, НЕ коммитить
  raw/                            # оригиналы как распакованы (read-only)
    dos_f/...
    fido/...
    reports/...
  normalized/                     # UTF-8 текст по документам
    vgaphint.txt
    vpl3-faq-ru.txt
    fido/VGAP2001.jsonl
    ...
  manifest.json                   # см. ниже
  chunks/                         # JSONL: chunk_id, text, source, author, date, topic
  summaries/                      # LLM/ручные выжимки с цитатами
  index.sqlite                    # FTS5
```

В git — только собственные материалы:

```
arena/analysis/strategy-sources/
  SOURCE-INVENTORY.md             # этот файл
  manifest.schema.json            # схема (потом)
  summaries/                      # только собственные выжимки с атрибуцией
```

Предлагаемая схема `manifest.json` (по одному объекту на источник):

```json
{
  "id": "vgaphint-v9",
  "kind": "faq|guide|echo|report|magazine|host-doc",
  "path": "/home/max/DOS_F/FAQ&DOC/VGAPHINT.TXT",
  "sha256": "...",
  "size": 123813,
  "encoding": "latin1",
  "language": "en",
  "authors": ["Roger Burton-West", "Gary Grothman", "Gordy Pine"],
  "date": "1994-11",
  "version": "9",
  "topics": ["race", "anti-race", "economy", "defense", "pitfalls"],
  "value": "high",
  "extraction": "done|todo|manual",
  "rights": "third-party; internal only",
  "derived": ["normalized/vgaphint.txt"]
}
```

## 6. Права, provenance и режим хранения

| Источник | Автор/владелец | Режим |
|---|---|---|
| VGAPHINT | Roger Burton-West, Gary Grothman, Gordy Pine + контрибьюторы Usenet | Внутренний корпус; цитировать коротко с атрибуцией |
| SUNTZI | Сунь-Цзы; переводчик не указан | Внутренний; правовой статус перевода неясен, не публиковать |
| RACE_*.TXT / PH docs | Команда PHost | Механика; можно ссылаться, тексты не публиковать без нужды |
| vf-пак / STRAT / VPL3 FAQ | VPL3 FAQ by 2:5030/1198, цитаты авторов (D. Romanov, E. Pukhov и др.) | Внутренний; сохранять шапки авторства |
| FIDO_ECH | Тысячи индивидуальных авторов, 1995–2006 | **Только внутренний/приватный архив**; не публиковать полные тексты и не индексировать публично |
| OTC reports | A. Chernov, Max Popov и др. игроки | Внутренний; атрибуция в manifest |
| Shaskov site | Зеркало фан-сайта (kudesniki.ru / te.net.ua), авторы страниц часто не указаны | Внутренний; provenance = URL сайта + страница |
| The Planeteer | Редактор The Undead HedgeHog, авторы статей | Внутренний; журнал защищён авторским правом |
| FEDS.DOC / PIRATE / HITTABLE | Rufus Aurand / Joseph Harris / AVI | Внутренний; краткие цитаты с атрибуцией |
| BOTS docs | Kenneth A. Strom, Soeren Andersen, The Q (shareware) | Читать; shareware-части не распространять |

Общая рекомендация: репозиторий приватный; полные чужие тексты, JAM-архивы,
PDF журнала и FTS/эмбеддинги держать в `data/` (gitignored). В публичный git
выкладывать только собственные структурированные правила/выжимки с
provenance и короткими цитатами. Echo-архивы не публиковать никогда.

## 7. Следующие шаги

1. Утвердить структуру `data/strategy-sources/` и схему `manifest.json`;
   заполнить manifest для всех перечисленных источников (sha256 + rights).
2. Нормализовать «быстрый слой» (§4.4) в `normalized/`, собрать FTS5 индекс.
3. Дозапустить JAM-парсер на `VGAP19~1.RAR`-версиях (2006, обновлённый 1997) и
   зафиксировать дедуп с VGA2000–2003.
4. Собрать все серии FAQ из эхи (VPL3 и др.), сравнить с vf-паком.
5. Написать `strategy_search.py` (FTS5 CLI) и начать извлечение правил по
   расам: сначала Federation/Lizard/Bird, затем остальные.
6. Отдельно решить вопрос WinHelp-декодера для The Planeteer 1–8.
7. Перед любым JEV/бот-анализом прогнать правила через `RACE_*.TXT`/`PH_DOCS1`
   и пометить устаревшие host-опции.
