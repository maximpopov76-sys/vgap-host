# VPA-Linux 3.67.6: патч «не спрашивать пароль» для пустого поля

Дата: 2026-12-19. Локальная установка VPA: `/home/max/Coding/VPA/test_host/VPA/`
(каталог в `.gitignore`, проприетарные файлы в git не коммитятся). Патч
исходника сохранён как `scripts/patches/vpa-linux-3.67.6-blank-password.patch`.

## Причина

VPA читает пароль из `GENx.DAT` (смещение `$6C`) или из RST. Пустой блок
расшифровывается в 10 пробелов, а не в `NOPASSWORD`. В `CheckPassword`
проверка `Password=NoPassword` не срабатывает, поэтому VPA:

- пишет `... but it is password-protected` для остальных рас в
  `CheckDataFiles`;
- спрашивает `Enter the <race> password:` и при пустом вводе выдаёт
  `Invalid password. Access denied.`.

Именно это было видно после `Unpack (y/n)?` на старых архивах, где в
`PLAYERx.RST` пароль был пустым (в `GENx.DAT` уже `NOPASSWORD`).

## Патч (2 места в `VPA/VPAINIT.PAS`)

```diff
--- a/VPA/VPAINIT.PAS
+++ b/VPA/VPAINIT.PAS
@@ -1608,6 +1608,7 @@ procedure CheckDataFiles;
       BlockRead(g,j,2);
       Seek(g,$6C);
       s:=DecryptPassword(g);
+      Trim(s); if s='' then s:=NoPassword;
       if (j=13) or ((s<>NoPassword) and not HavePassword(s))then
         begin Writeln(' ...but it is password-protected'); Break end;
     end;
@@ -1767,6 +1768,9 @@ procedure CheckPassword;
       Password:=DecryptPassword(f);
     until Yes;
     CloseData(f);
+    { Local patch: an empty/blank password field means NOPASSWORD, so VPA
+      must not ask for a password or deny access for these files. }
+    Trim(Password); if Password='' then Password:=NoPassword;
     if Batch and (frm[0]=#0) then Exit;
     if Password=NoPassword then Exit;
     if (passwn=0) and (not Batch) then
```

Семантика: пустой/пробельный пароль приравнивается к `NOPASSWORD`
(аналогично тому, что уже делает `ChangePassword` при пустом новом пароле).
Реальный непустой пароль по-прежнему требует ввода/проверки.

## Сборка и установка

Исходник: `https://github.com/promano7/vpa-linux.git`, тег `v3.67.6`
(клонирован во временный `/tmp/opencode/vpa-linux-src`, в репозиторий не
попадает). Сборка FPC 3.2.2:

```sh
cd /tmp/opencode/vpa-linux-src
# локальный FPC содержит rtl-console/mouse.ppu, поэтому сначала собираем
# проектный UNIT/MOUSE.PAS в build/ (и кладём MOUSE.PPU для поиска FPC)
/home/max/.local/share/romulus-native/fpc/bin/fpc @vpa.cfg UNIT/MOUSE.PAS
cp build/MOUSE.ppu build/MOUSE.PPU
/home/max/.local/share/romulus-native/fpc/bin/fpc @vpa.cfg VPA/VPA.PAS
# -> build/VPA (2 357 056 байт)
```

Установлено в локальный VPA (резервная копия оригинала рядом):

| Файл | SHA-256 |
|---|---|
| `VPA/VPA.3.67.6.orig` (оригинал, резерв) | `96aa318a4f4e6119528823d10e380e3244528651bcf32361162d030166d2aa43` |
| `VPA/VPA` (пропатчен) | `a0d87126b2e12ae1bc41213f733ce0cd3d3cecc7229da6441ed5e293bc7dedb4` |

Плагины (`plugins/libvpagraph-x11.so`, `libvpagraph-wayland.so`,
`libSDL3.so.0`) и данные VPA не менялись.

## Проверка

- pty-запуск пропатченного VPA на **сырой** копии старого архива
  `19_dec_005.../vpa` (пароль RST — пробелы, метка не совпадает с GEN):
  после ответа `y` на `Unpack (y/n)?` в выводе **нет**
  `password-protected`, `Enter the ... password:`, `password:`,
  `Invalid password`; VPA доходит до `Reading VPA database`, `PHOST version
  4.1h detected` и читает данные. Остановка только на тестовом
  `VPA_GRAPH_BACKEND=dummy` («dummy is not valid»), это ограничение
  тестового окружения, не патча.
- С подготовленным RAM-view (через `open_arena_vpa.sh`/`vpa_prepare`)
  пропадает и `Unpack (y/n)?` — оба уровня защиты работают вместе.
- Патч исходника: `scripts/patches/vpa-linux-3.67.6-blank-password.patch`.

## Откат

```sh
cp -a VPA/VPA.3.67.6.orig VPA/VPA
```
