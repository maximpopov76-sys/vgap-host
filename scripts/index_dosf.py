#!/usr/bin/env python3
"""Build a searchable index database of the DOS_F corpus.

The corpus is scanned read-only: nothing is written into the source tree and
nothing is extracted.  Archive contents are *listed* only.

Outputs (all rewritten completely on every run):

    specs/dosf-index/dosf-index.tsv   full index (kind, container, path, size, mtime)
    specs/dosf-index/dosf-tree.txt    human readable tree with archive summaries
    specs/dosf-index/dosf-stats.md    counts, extension sizes, archives with errors
    specs/dosf-index/dosf-errors.tsv  archives that could not be listed
    specs/dosf-index/README.md       what it is and how to search it

Usage:
    python3 scripts/index_dosf.py
    python3 scripts/index_dosf.py --root /home/max/DOS_F --out specs/dosf-index --jobs 8
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tarfile
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = Path("/home/max/DOS_F")
DEFAULT_OUT = REPO_ROOT / "specs" / "dosf-index"

SEVENZ = "7z"

# Archive extensions handled by Python's zipfile / tarfile, everything else
# goes through `7z l -ba -slt`.  .gz/.bz2/.xz/.z are single-file compressors,
# but 7z can still list the name/size of the payload, so they are indexed too.
ZIP_EXTS = {".zip", ".jar"}
TAR_EXTS = {".tar", ".tgz", ".tbz", ".tbz2", ".txz"}
TAR_COMPOUND = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.z")
SEVENZ_EXTS = {
    ".rar", ".arj", ".cab", ".7z", ".lha", ".lzh", ".ace", ".zoo",
    ".gz", ".bz2", ".xz", ".z",
}

TSV_NAME = "dosf-index.tsv"
TREE_NAME = "dosf-tree.txt"
STATS_NAME = "dosf-stats.md"
ERRORS_NAME = "dosf-errors.tsv"
README_NAME = "README.md"


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def tsv_escape(value: str) -> str:
    """Keep one record per line / one field per column."""
    # Paths on this corpus are valid UTF-8, but archive members may carry
    # surrogate escapes from legacy code pages; replace those, not normal text.
    value = value.encode("utf-8", "replace").decode("utf-8")
    return (
        value.replace("\t", "\\t")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )


def iso_from_epoch(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def iso_from_zip_tuple(dt) -> str:
    try:
        return datetime(*dt).strftime("%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return ""


SEVENZ_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")


def iso_from_7z(value: str) -> str:
    m = SEVENZ_DATE_RE.match(value.strip())
    if not m:
        return ""
    return "{}-{}-{}T{}:{}:{}".format(*m.groups())


def ext_of(name: str) -> str:
    """Lower-case extension of a file name (also handles DOS backslashes)."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in base or base.startswith("."):
        return "(none)"
    ext = base.rsplit(".", 1)[1].lower()
    return ext or "(none)"


def human_bytes(n: int) -> str:
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} B"


def archive_kind(name: str) -> str | None:
    """Return 'zip', 'tar', '7z' or None for a file name."""
    low = name.lower()
    if low.endswith(TAR_COMPOUND) or any(low.endswith(e) for e in TAR_EXTS):
        return "tar"
    if any(low.endswith(e) for e in ZIP_EXTS):
        return "zip"
    if any(low.endswith(e) for e in SEVENZ_EXTS):
        return "7z"
    return None


def archive_label(name: str) -> str:
    low = name.lower()
    for compound, label in (
        (".tar.gz", "TAR.GZ"),
        (".tar.bz2", "TAR.BZ2"),
        (".tar.xz", "TAR.XZ"),
        (".tar.z", "TAR.Z"),
    ):
        if low.endswith(compound):
            return label
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    if "." in base:
        ext = base.rsplit(".", 1)[1].upper()
    else:
        ext = ""
    return ext or "ARCHIVE"


# --------------------------------------------------------------------------
# disk scan (read-only)
# --------------------------------------------------------------------------

@dataclass
class DiskEntry:
    kind: str          # 'dir' | 'file'
    path: str          # absolute
    size: str          # '' for directories
    mtime: str


def scan_disk(root: str) -> tuple[list[DiskEntry], list[tuple[str, str]], list[tuple[str, str]]]:
    """Walk *root* without following symlinks.

    Returns (entries, archives, errors) where archives is [(path, kind)].
    """
    entries: list[DiskEntry] = []
    archives: list[tuple[str, str]] = []
    errors: list[tuple[str, str]] = []

    stack = [root]
    while stack:
        current = stack.pop()
        try:
            st = os.stat(current, follow_symlinks=False)
        except OSError as exc:
            errors.append((current, f"stat: {exc}"))
            continue
        entries.append(
            DiskEntry(
                kind="dir",
                path=current,
                size="",
                mtime=iso_from_epoch(st.st_mtime),
            )
        )
        try:
            with os.scandir(current) as it:
                children = list(it)
        except OSError as exc:
            errors.append((current, f"scandir: {exc}"))
            continue

        for child in children:
            try:
                if child.is_dir(follow_symlinks=False):
                    stack.append(child.path)
                    continue
                st = child.stat(follow_symlinks=False)
            except OSError as exc:
                errors.append((child.path, f"stat: {exc}"))
                continue
            entries.append(
                DiskEntry(
                    kind="file",
                    path=child.path,
                    size=str(st.st_size),
                    mtime=iso_from_epoch(st.st_mtime),
                )
            )
            kind = archive_kind(child.name)
            if kind:
                archives.append((child.path, kind))

    entries.sort(key=lambda e: e.path.casefold())
    archives.sort(key=lambda a: a[0].casefold())
    errors.sort(key=lambda e: e[0].casefold())
    return entries, archives, errors


# --------------------------------------------------------------------------
# archive listing (never extraction)
# --------------------------------------------------------------------------

Member = tuple[str, str, str]  # (inner path, size, mtime)


def list_zip(path: str) -> tuple[list[Member], str | None]:
    try:
        with zipfile.ZipFile(path) as zf:
            members: list[Member] = []
            for info in zf.infolist():
                if info.is_dir() or info.filename.endswith("/"):
                    continue
                members.append(
                    (
                        info.filename,
                        str(info.file_size),
                        iso_from_zip_tuple(info.date_time),
                    )
                )
            return members, None
    except Exception as exc:  # zipfile raises many different errors
        return [], f"zipfile: {type(exc).__name__}: {exc}"


def list_tar(path: str) -> tuple[list[Member], str | None]:
    try:
        with tarfile.open(path, "r:*") as tf:
            members: list[Member] = []
            for info in tf:
                if not info.isfile():
                    continue
                members.append(
                    (info.name, str(info.size), iso_from_epoch(info.mtime))
                )
            return members, None
    except Exception as exc:
        return [], f"tarfile: {type(exc).__name__}: {exc}"


def parse_7z_slt(text: str) -> list[Member]:
    members: list[Member] = []
    block: dict[str, str] = {}

    def flush() -> None:
        if not block:
            return
        name = block.get("Path")
        if name is not None:
            is_dir = (
                block.get("Folder", "-").strip() == "+"
                or block.get("Attributes", "").startswith("D")
            )
            if not is_dir:
                size = block.get("Size", "").strip()
                members.append(
                    (
                        name,
                        size if size.isdigit() else "",
                        iso_from_7z(block.get("Modified", "")),
                    )
                )
        block.clear()

    for line in text.splitlines():
        if not line.strip():
            flush()
            continue
        if " = " in line:
            key, value = line.split(" = ", 1)
            block[key] = value
    flush()
    return members


def sevenz_error_detail(path: str) -> str:
    """Extract the ERRORS section from a non-bare 7z listing (best effort)."""
    try:
        proc = subprocess.run(
            [SEVENZ, "l", "--", path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    detail: list[str] = []
    capture = False
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        stripped = line.strip()
        if stripped == "ERRORS:":
            capture = True
            continue
        if capture:
            if not stripped or stripped == "WARNINGS:":
                break
            detail.append(stripped)
    if not detail:
        err = proc.stderr.decode("utf-8", "replace").strip()
        if err:
            detail.append(err)
    return "; ".join(detail)


def list_7z(path: str) -> tuple[list[Member], str | None]:
    cmd = [SEVENZ, "l", "-ba", "-slt", "-sccUTF-8", "--", path]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=600,
        )
    except FileNotFoundError:
        return [], "7z: executable not found"
    except subprocess.TimeoutExpired:
        return [], "7z: listing timed out after 600 s"
    except OSError as exc:
        return [], f"7z: {exc}"

    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace").strip()
    members = parse_7z_slt(out)

    # 0 = ok, 1 = warning (e.g. some entries unreadable).  Anything else is an
    # error; keep whatever entries were listed, but report the problem.
    if proc.returncode not in (0, 1):
        detail = sevenz_error_detail(path)
        message = detail or err or f"7z exit code {proc.returncode}"
        return members, f"7z: {message}"
    return members, None


def process_archive(item: tuple[str, str]) -> tuple[str, str, list[Member], str | None]:
    path, kind = item
    if kind == "zip":
        members, error = list_zip(path)
        if error:
            fallback, fallback_error = list_7z(path)
            if fallback or not fallback_error:
                return path, kind, fallback, None
            error = f"{error}; {fallback_error}"
        return path, kind, members, error
    if kind == "tar":
        members, error = list_tar(path)
        if error:
            fallback, fallback_error = list_7z(path)
            if fallback or not fallback_error:
                return path, kind, fallback, None
            error = f"{error}; {fallback_error}"
        return path, kind, members, error
    members, error = list_7z(path)
    return path, kind, members, error


# --------------------------------------------------------------------------
# index rows
# --------------------------------------------------------------------------

def build_rows(
    entries: list[DiskEntry],
    archive_results: dict[str, tuple[str, list[Member], str | None]],
) -> list[tuple[str, str, str, str, str]]:
    """Return (kind, container, path, size, mtime) rows in a stable order.

    Sorting key: the archive path for members (so members follow their
    archive), the file path for everything on disk.
    """
    keyed: list[tuple[str, int, str, tuple[str, str, str, str, str]]] = []
    for entry in entries:
        row = (entry.kind, "", entry.path, entry.size, entry.mtime)
        keyed.append((entry.path.casefold(), 0, "", row))
    for container in sorted(archive_results, key=str.casefold):
        _kind, members, _error = archive_results[container]
        for inner, size, mtime in members:
            row = ("archive-member", container, inner, size, mtime)
            keyed.append((container.casefold(), 1, inner.casefold(), row))
    keyed.sort(key=lambda item: item[:3])
    return [item[3] for item in keyed]


# --------------------------------------------------------------------------
# tree
# --------------------------------------------------------------------------

def render_tree(
    root: str,
    entries: list[DiskEntry],
    archive_info: dict[str, tuple[str, int]],
) -> str:
    """Human readable tree; archives are shown as [ZIP] path (N entries)."""
    class Node:
        __slots__ = ("dirs", "files")

        def __init__(self) -> None:
            self.dirs: dict[str, "Node"] = {}
            self.files: list[str] = []

    tree = Node()
    for entry in entries:
        rel = os.path.relpath(entry.path, root)
        if rel == ".":
            continue
        parts = rel.split(os.sep)
        node = tree
        for part in parts[:-1]:
            node = node.dirs.setdefault(part, Node())
        if entry.kind == "dir":
            node.dirs.setdefault(parts[-1], Node())
        else:
            node.files.append(parts[-1])

    lines = [root.rstrip(os.sep) + os.sep]

    # relative path -> (label, member count) for archive summary lines
    rel_archive = {
        os.path.relpath(path, root): (label, count)
        for path, (label, count) in archive_info.items()
    }

    def walk(rel_dir: str, node: Node, prefix: str) -> None:
        dirs = sorted(node.dirs, key=str.casefold)
        files = sorted(node.files, key=str.casefold)
        children = [("dir", name) for name in dirs] + [("file", name) for name in files]
        for index, (child_kind, name) in enumerate(children):
            last = index == len(children) - 1
            branch = "└── " if last else "├── "
            rel = os.path.join(rel_dir, name) if rel_dir else name
            if child_kind == "dir":
                lines.append(prefix + branch + name + os.sep)
                walk(rel, node.dirs[name], prefix + ("    " if last else "│   "))
            elif rel in rel_archive:
                label, count = rel_archive[rel]
                lines.append(prefix + branch + f"[{label}] {name} ({count} записей)")
            else:
                lines.append(prefix + branch + name)

    walk("", tree, "")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# stats
# --------------------------------------------------------------------------

def extension_table(
    rows: list[tuple[str, str, str, str, str]], limit: int = 30
) -> list[tuple[str, int, int]]:
    counts: Counter[str] = Counter()
    sizes: defaultdict[str, int] = defaultdict(int)
    for kind, _container, path, size, _mtime in rows:
        if kind not in ("file", "archive-member"):
            continue
        ext = ext_of(path)
        counts[ext] += 1
        if size:
            sizes[ext] += int(size)
    table = [(ext, counts[ext], sizes[ext]) for ext in counts]
    table.sort(key=lambda item: (-item[2], -item[1], item[0]))
    return table[:limit]


def render_stats(
    root: str,
    entries: list[DiskEntry],
    archive_results: dict[str, tuple[str, list[Member], str | None]],
    scan_errors: list[tuple[str, str]],
    rows: list[tuple[str, str, str, str, str]],
) -> str:
    dirs = sum(1 for e in entries if e.kind == "dir")
    files = sum(1 for e in entries if e.kind == "file")
    archives = len(archive_results)
    members = sum(len(m) for _k, m, _e in archive_results.values())
    member_bytes = sum(
        int(size) for _k, ms, _e in archive_results.values() for _p, size, _t in ms if size
    )
    disk_bytes = sum(int(e.size) for e in entries if e.kind == "file" and e.size)
    errors = [
        (path, error)
        for path, (_k, _m, error) in sorted(archive_results.items(), key=lambda kv: kv[0].casefold())
        if error
    ]
    empty = [
        path
        for path, (_k, ms, error) in sorted(archive_results.items(), key=lambda kv: kv[0].casefold())
        if not ms and not error
    ]

    formats: Counter[str] = Counter()
    for path, (kind, _m, _e) in archive_results.items():
        formats[archive_label(path)] += 1

    out: list[str] = []
    out.append("# Статистика индекса DOS_F")
    out.append("")
    out.append(f"- Корень: `{root}`")
    out.append("- Скрипт: `scripts/index_dosf.py` (запускайте его для перегенерации)")
    out.append("- Источник только читается; архивы не распаковываются.")
    out.append("")
    out.append("## Итоги")
    out.append("")
    out.append("| Показатель | Значение |")
    out.append("|---|---:|")
    out.append(f"| Каталогов | {dirs} |")
    out.append(f"| Файлов на диске | {files} |")
    out.append(f"| Архивов | {archives} |")
    out.append(f"| Записей внутри архивов | {members} |")
    out.append(f"| Всего строк в `{TSV_NAME}` | {len(rows)} |")
    out.append(f"| Размер файлов на диске | {human_bytes(disk_bytes)} ({disk_bytes} B) |")
    out.append(f"| Суммарный размер записей архивов | {human_bytes(member_bytes)} ({member_bytes} B) |")
    out.append(f"| Архивов с ошибками листинга | {len(errors)} |")
    out.append(f"| Архивов без проиндексированных записей | {len(empty)} |")
    out.append(f"| Ошибок обхода диска | {len(scan_errors)} |")
    out.append("")
    out.append("## Форматы архивов")
    out.append("")
    out.append("| Формат | Архивов |")
    out.append("|---|---:|")
    for label, count in sorted(formats.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"| {label} | {count} |")
    out.append("")
    out.append("## Суммарный размер по расширениям (top-30)")
    out.append("")
    out.append("Учитываются файлы на диске и записи внутри архивов; размер для")
    out.append("`archive-member` — исходный (не сжатый) размер из листинга.")
    out.append("")
    out.append("| Расширение | Записей | Суммарный размер |")
    out.append("|---|---:|---:|")
    for ext, count, size in extension_table(rows):
        out.append(f"| `{ext}` | {count} | {human_bytes(size)} |")
    out.append("")
    out.append("## Архивы с ошибками")
    out.append("")
    if errors:
        for path, error in errors:
            out.append(f"- `{path}` — {error}")
    else:
        out.append("Нет.")
    out.append("")
    if empty:
        out.append("## Архивы без записей")
        out.append("")
        for path in empty[:50]:
            out.append(f"- `{path}`")
        if len(empty) > 50:
            out.append(f"- ... и ещё {len(empty) - 50}")
        out.append("")
    if scan_errors:
        out.append("## Ошибки обхода диска")
        out.append("")
        for path, error in scan_errors:
            out.append(f"- `{path}` — {error}")
        out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------
# README
# --------------------------------------------------------------------------

README_TEXT = """# Индекс DOS_F

Это **индекс-база** содержимого каталога `/home/max/DOS_F`, а не копия данных.
Файлы не копируются, архивы не распаковываются: индексируется только
листинг содержимого. Сам `/home/max/DOS_F` при построении индекса только
читается.

## Файлы

| Файл | Что внутри |
|---|---|
| `dosf-index.tsv` | Единый индекс без заголовка: `kind  container  path  size  mtime` |
| `dosf-tree.txt` | Человекочитаемое дерево каталогов; архивы помечены `[ZIP] путь (N записей)` |
| `dosf-stats.md` | Количество файлов/каталогов/архивов/записей, размеры по расширениям, ошибки |
| `dosf-errors.tsv` | Архивы, которые не удалось разобрать: `архив<TAB>ошибка` |
| `README.md` | Этот файл |

## Формат `dosf-index.tsv`

Одна строка на объект, колонки разделены TAB, заголовка нет:

```
kind  container  path  size  mtime
```

- `kind` — `dir`, `file` или `archive-member`;
- `container` — пусто для объектов на диске; абсолютный путь архива для
  `archive-member`;
- `path` — абсолютный путь на диске либо путь внутри архива;
- `size` — размер в байтах (может быть пустым);
- `mtime` — ISO-дата `YYYY-MM-DDTHH:MM:SS` (может быть пустой).

Строки отсортированы: сначала диск по пути, члены архива идут сразу за
строкой своего архива. Архив на диске присутствует как `file`, его
содержимое — как `archive-member`. Вложенные архивы не раскрываются: архив
внутри архива индексируется обычной записью.

## Как перегенерировать

```bash
cd /home/max/Coding/VPA/test_host
python3 scripts/index_dosf.py
```

Опции: `--root /путь/к/корпусу`, `--out specs/dosf-index`, `--jobs N`
(параллельный листинг архивов). Скрипт идемпотентен и перезаписывает все
выходные файлы целиком.

## Как искать

Индекс — обычный TSV, поэтому работают `rg`, `grep`, `awk`, `cut`.

```bash
# файлы и члены архивов с именем HULLFUNC.DAT (регистр не важен)
rg -i "hullfunc" specs/dosf-index/dosf-index.tsv

# только вхождения внутри архивов (kind = archive-member)
rg -i "planets\\.exe" specs/dosf-index/dosf-index.tsv | awk -F'\\t' '$1=="archive-member"'

# список архивов, содержащих DISTTABL.DAT (колонка 2 = путь архива)
rg -i "disttabl" specs/dosf-index/dosf-index.tsv \\
  | awk -F'\\t' '$1=="archive-member"{print $2}' | sort -u

# все .exe внутри архивов, сгруппированные по архиву
awk -F'\\t' '$1=="archive-member" && tolower($3) ~ /\\.exe$/ {print $2}' \\
  specs/dosf-index/dosf-index.tsv | sort | uniq -c | sort -rn | head

# что лежит в конкретном архиве
rg -F "VPA383/" specs/dosf-index/dosf-index.tsv | awk -F'\\t' '$1=="archive-member"'

# точный путь внутри архива
rg -F "archive.zip<TAB>INNER/FILE" specs/dosf-index/dosf-index.tsv   # замените <TAB> на реальный TAB
```

Дерево (`dosf-tree.txt`) удобно для обзора: там видно, где лежат архивы и
сколько записей в каждом.

## Ограничения

- Имена внутри архивов сохраняются как есть; в старых DOS-архивах кодировка
  может быть не UTF-8, поэтому имя иногда выглядит «кракозябрами» — ищите по
  части имени или по расширению.
- Даты внутри архивов локальные и без часового пояса.
- Если архив повреждён или зашифрован, его содержимое попадает в
  `dosf-errors.tsv`; сам файл архива всё равно есть в индексе как `file`.
- Для zip/jar используется `zipfile`, для tar/tgz/tbz/txz — `tarfile`,
  остальные форматы (rar, arj, cab, 7z, lha, gz, ...) — через `7z l -ba -slt`.
  Если Python-библиотека не смогла открыть zip/tar, скрипт пробует 7z.
- Индекс не заменяет исходные данные: чтобы что-то использовать, берите файл
  из `/home/max/DOS_F` (и не распаковывайте туда ничего лишнего).
"""


def write_readme(path: Path) -> None:
    path.write_text(README_TEXT, encoding="utf-8")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", errors="replace", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a searchable index of the DOS_F corpus (read-only)."
    )
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="corpus root")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output directory")
    parser.add_argument(
        "--jobs",
        type=int,
        default=min(8, os.cpu_count() or 4),
        help="parallel archive listings (default: min(8, cpus))",
    )
    args = parser.parse_args(argv)

    root = os.path.abspath(os.path.expanduser(args.root))
    out_dir = Path(os.path.abspath(os.path.expanduser(args.out)))
    if not os.path.isdir(root):
        log(f"error: corpus root does not exist: {root}")
        return 2
    if os.path.commonpath([root, str(out_dir)]) == root:
        log("error: output directory must not be inside the corpus root")
        return 2

    started = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"scanning {root} ...")
    entries, archives, scan_errors = scan_disk(root)
    log(
        f"  {sum(1 for e in entries if e.kind == 'dir')} dirs, "
        f"{sum(1 for e in entries if e.kind == 'file')} files, "
        f"{len(archives)} archives"
    )

    log(f"listing archive contents ({args.jobs} workers) ...")
    archive_results: dict[str, tuple[str, list[Member], str | None]] = {}
    if args.jobs <= 1:
        for done, item in enumerate(archives, 1):
            path, kind, members, error = process_archive(item)
            archive_results[path] = (kind, members, error)
            if done % 50 == 0 or done == len(archives):
                log(f"  archives {done}/{len(archives)}")
    else:
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(process_archive, item): item for item in archives}
            done = 0
            for future in as_completed(futures):
                path, kind, members, error = future.result()
                archive_results[path] = (kind, members, error)
                done += 1
                if done % 50 == 0 or done == len(archives):
                    log(f"  archives {done}/{len(archives)}")

    rows = build_rows(entries, archive_results)

    log("writing index ...")
    tsv_lines = [
        "\t".join(tsv_escape(field) for field in row) for row in rows
    ]
    write_atomic(out_dir / TSV_NAME, "\n".join(tsv_lines) + "\n")

    archive_info = {
        path: (archive_label(path), len(members))
        for path, (_kind, members, _error) in archive_results.items()
    }
    write_atomic(out_dir / TREE_NAME, render_tree(root, entries, archive_info))
    write_atomic(
        out_dir / STATS_NAME,
        render_stats(root, entries, archive_results, scan_errors, rows),
    )

    error_lines = []
    for path, (_kind, _members, error) in sorted(
        archive_results.items(), key=lambda kv: kv[0].casefold()
    ):
        if error:
            error_lines.append(f"{tsv_escape(path)}\t{tsv_escape(error)}")
    for path, error in scan_errors:
        error_lines.append(f"{tsv_escape(path)}\t{tsv_escape('scan: ' + error)}")
    write_atomic(
        out_dir / ERRORS_NAME,
        "\n".join(error_lines) + ("\n" if error_lines else ""),
    )
    write_readme(out_dir / README_NAME)

    elapsed = time.time() - started
    log(
        f"done in {elapsed:.1f}s: {len(rows)} index rows, "
        f"{sum(1 for _k, _m, e in archive_results.values() if e)} archive errors, "
        f"output in {out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
