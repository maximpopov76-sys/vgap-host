#!/usr/bin/env python3
"""Compare PHost PCONFIG.SRC files across ship-lists, games and distributions.

The tool understands the PHost configuration format:

    % PHOST                 section header (case-insensitive)
    Key = value             scalar option
    Key = 1,2,3             array option
    # comment               full-line or trailing comment

Keys are matched case-insensitively.  Arrays are compared element by element
after whitespace normalisation, so ``1, 2,3`` equals ``1,2 ,3``.

Commands
--------
inventory   one row per file (md5, size, GameName, option counts)
matrix      presence of every option in every file
values KEY  value of one option in every file
diff        options whose values differ between files
docs        option names supported by PHost documentation files
coverage    compare options found in configs with options in docs
json        complete machine-readable dump

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict

# --------------------------------------------------------------------------
# discovery


def is_pconfig(path: str) -> bool:
    name = os.path.basename(path).lower()
    return (name.startswith("pconfig") and name.endswith(".src")) or name.endswith(".pconfig.src")


def discover(paths):
    found = []
    seen = set()
    for path in paths:
        path = os.path.abspath(path)
        candidates = []
        if os.path.isdir(path):
            for root, dirs, files in os.walk(path):
                dirs.sort()
                for name in sorted(files):
                    if is_pconfig(name):
                        candidates.append(os.path.join(root, name))
        elif os.path.isfile(path):
            candidates.append(path)
        for candidate in candidates:
            real = os.path.realpath(candidate)
            if real not in seen:
                seen.add(real)
                found.append(candidate)
    return sorted(found)


# --------------------------------------------------------------------------
# parsing

INLINE_COMMENT = re.compile(r"#.*$")


def decode(data: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "cp1251", "latin-1"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "replace"), "latin-1"


def normalize_value(value: str) -> str:
    """Canonical form used for comparisons (case-insensitive, no padding)."""
    parts = [re.sub(r"\s+", " ", p.strip()) for p in value.split(",")]
    return ",".join(parts).lower()


class PConfig:
    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as fh:
            data = fh.read()
        self.md5 = hashlib.md5(data).hexdigest()
        self.size = len(data)
        self.text, self.encoding = decode(data)
        # section -> OrderedDict(lower key -> (original key, raw value, line))
        self.sections = OrderedDict()
        self.duplicates = []  # (section, key, line)
        self.unparsed = []  # (line number, text)
        self._parse()

    def _parse(self):
        section = "MAIN"
        self.sections.setdefault(section, OrderedDict())
        for lineno, raw_line in enumerate(self.text.splitlines(), 1):
            line = raw_line.rstrip("\r")
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("%"):
                section = stripped[1:].strip() or "MAIN"
                self.sections.setdefault(section, OrderedDict())
                continue
            if "=" not in line:
                self.unparsed.append((lineno, stripped))
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = INLINE_COMMENT.sub("", value).strip()
            if not key:
                continue
            norm = key.lower()
            target = self.sections[section]
            if norm in target:
                self.duplicates.append((section, key, lineno))
            target[norm] = (key, value, lineno)

    # -- accessors ---------------------------------------------------------

    def section(self, name: str):
        for section, keys in self.sections.items():
            if section.lower() == name.lower():
                return keys
        return OrderedDict()

    @property
    def options(self):
        """Keys of the PHOST section (plus MAIN when no PHOST header exists)."""
        result = OrderedDict()
        for section, keys in self.sections.items():
            if section.lower() == "phost":
                result.update(keys)
        if not result:
            result.update(self.sections.get("MAIN", {}))
        return result

    @property
    def controls(self):
        return self.section("PCONTROL")

    @property
    def gamename(self):
        for keys in self.sections.values():
            if "gamename" in keys:
                return keys["gamename"][1]
        return ""

    def value(self, key: str):
        item = self.options.get(key.lower())
        return item[1] if item else None

    def key_set(self):
        return set(self.options)


def short_name(path: str, all_paths) -> str:
    """Short unique label for tables."""
    base = os.path.basename(path)
    same = [p for p in all_paths if os.path.basename(p).lower() == base.lower()]
    if len(same) <= 1:
        return base
    parent = os.path.basename(os.path.dirname(path))
    return f"{parent}/{base}"


# --------------------------------------------------------------------------
# documentation parsing


def doc_options(path: str):
    """Extract option names from PHost documentation (HTML or plain text)."""
    with open(path, "rb") as fh:
        text, _ = decode(fh.read())
    names = []
    lower = text.lower()
    if "<html" in lower or "<a " in lower:
        # 4.x style: <a name="X"><em class="hd">
        for match in re.finditer(r'<a\s+name=["\']?([A-Za-z][A-Za-z0-9_]*)["\']?\s*>\s*<em\s+class=["\']?hd',
                                text, re.I):
            names.append(match.group(1))
        if not names:
            # 3.x style: <A NAME="X"> inside the body, not in a heading
            for match in re.finditer(r'<A\s+NAME="([A-Za-z][A-Za-z0-9_]*)"', text, re.I):
                before = text[:match.start()].lower()
                heading = max(before.rfind("<h1"), before.rfind("<h2"),
                              before.rfind("<h3"), before.rfind("<h4"))
                closed = max(before.rfind("</h1>"), before.rfind("</h2>"),
                             before.rfind("</h3>"), before.rfind("</h4>"))
                if heading > closed:
                    continue
                if match.group(1).lower() == "index":
                    continue
                names.append(match.group(1))
    else:
        # CONFIG.DOC style: "OptionName  (valid values: ..." / "OptionName Array (..."
        for line in text.splitlines():
            match = re.match(r"^([A-Za-z][A-Za-z0-9]*)\s+(?:Array\s+)?\(valid values", line)
            if match:
                names.append(match.group(1))
            else:
                match = re.match(r"^([A-Za-z][A-Za-z0-9]*)\s+Array\s+\(valid values", line)
                if match:
                    names.append(match.group(1))
    out = []
    seen = set()
    for name in names:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            out.append(name)
    return out


# --------------------------------------------------------------------------
# output helpers


def emit_table(headers, rows, fmt):
    if fmt == "json":
        print(json.dumps([dict(zip(headers, row)) for row in rows], indent=2))
        return
    if fmt == "tsv":
        print("\t".join(headers))
        for row in rows:
            print("\t".join(str(c) for c in row))
        return
    # markdown
    print("| " + " | ".join(headers) + " |")
    print("|" + "|".join("---" for _ in headers) + "|")
    for row in rows:
        print("| " + " | ".join(str(c) for c in row) + " |")


def load_all(paths):
    return [PConfig(p) for p in paths]


# --------------------------------------------------------------------------
# commands


def cmd_inventory(paths, args):
    configs = load_all(discover(paths))
    headers = ["file", "md5", "bytes", "GameName", "options", "pcontrol", "duplicates", "encoding"]
    rows = []
    for cfg in configs:
        rows.append([
            cfg.path, cfg.md5, cfg.size, cfg.gamename or "-",
            len(cfg.options), len(cfg.controls), len(cfg.duplicates), cfg.encoding,
        ])
    emit_table(headers, rows, args.format)
    print(f"\n{len(configs)} file(s)", file=sys.stderr)


def cmd_matrix(paths, args):
    configs = load_all(discover(paths))
    labels = [short_name(c.path, [x.path for x in configs]) for c in configs]
    key_rows = OrderedDict()
    for cfg in configs:
        for key, (orig, value, _) in cfg.options.items():
            entry = key_rows.setdefault(key, {"name": orig, "values": {}})
            entry["values"][cfg.path] = value
    headers = ["option"] + labels
    rows = []
    for key in sorted(key_rows):
        row = [key_rows[key]["name"]]
        for cfg in configs:
            row.append("X" if key in cfg.options else ".")
        rows.append(row)
    emit_table(headers, rows, args.format)
    print(f"\n{len(key_rows)} distinct option(s) in {len(configs)} file(s)", file=sys.stderr)


def cmd_values(paths, args):
    configs = load_all(discover(paths))
    key = args.key.lower()
    headers = ["file", "value", "normalized"]
    rows = []
    for cfg in configs:
        value = cfg.value(key)
        rows.append([short_name(cfg.path, [c.path for c in configs]),
                     value if value is not None else "-",
                     normalize_value(value) if value is not None else "-"])
    emit_table(headers, rows, args.format)
    distinct = {r[2] for r in rows if r[2] != "-"}
    print(f"\n{len(distinct)} distinct value(s) for {args.key}", file=sys.stderr)


def cmd_diff(paths, args):
    configs = load_all(discover(paths))
    by_key = defaultdict(dict)
    for cfg in configs:
        for key, (orig, value, _) in cfg.options.items():
            by_key[key][cfg.path] = value
    interesting = []
    for key, mapping in sorted(by_key.items()):
        normalized = {normalize_value(v) for v in mapping.values()}
        if len(normalized) > 1:
            interesting.append((key, mapping))
    headers = ["option", "distinct", "values"]
    rows = []
    for key, mapping in interesting:
        groups = defaultdict(list)
        for path, value in mapping.items():
            groups[normalize_value(value)].append((path, value))
        parts = []
        for norm, items in sorted(groups.items()):
            names = ", ".join(short_name(p, [c.path for c in configs]) for p, _ in items)
            parts.append(f"{items[0][1]} [{names}]")
        rows.append([key, len(groups), " ; ".join(parts)])
    emit_table(headers, rows, args.format)
    print(f"\n{len(interesting)} differing option(s)", file=sys.stderr)


def cmd_docs(paths, args):
    rows = []
    for path in paths:
        for name in doc_options(path):
            rows.append([os.path.basename(path), name])
    emit_table(["document", "option"], rows, args.format)
    print(f"\n{len(rows)} option mention(s)", file=sys.stderr)


def cmd_coverage(paths, args):
    configs = load_all(discover(args.configs))
    found = set()
    for cfg in configs:
        found |= cfg.key_set()
    docs = OrderedDict()
    for path in paths:
        for name in doc_options(path):
            docs.setdefault(name.lower(), []).append(os.path.basename(path))
    doc_keys = set(docs)
    headers = ["option", "in_configs", "documents"]
    rows = []
    for key in sorted(found | doc_keys):
        rows.append([
            key,
            "yes" if key in found else "no",
            ",".join(sorted(set(docs.get(key, [])))) or "-",
        ])
    emit_table(headers, rows, args.format)
    print(f"\nconfigs={len(found)} docs={len(doc_keys)} "
          f"both={len(found & doc_keys)} configs_only={len(found - doc_keys)} "
          f"docs_only={len(doc_keys - found)}", file=sys.stderr)


def cmd_json(paths, args):
    configs = load_all(discover(paths))
    payload = []
    for cfg in configs:
        payload.append({
            "path": cfg.path,
            "md5": cfg.md5,
            "bytes": cfg.size,
            "encoding": cfg.encoding,
            "gamename": cfg.gamename,
            "sections": [
                {"section": section,
                 "options": {key: value for key, (_, value, _) in keys.items()}}
                for section, keys in cfg.sections.items()
            ],
            "duplicates": cfg.duplicates,
            "unparsed": cfg.unparsed,
        })
    print(json.dumps(payload, indent=2, ensure_ascii=False))


# --------------------------------------------------------------------------
# CLI


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare PHost PCONFIG.SRC files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--format", choices=("md", "tsv", "json"), default="md",
                        help="table output format (default: md)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("inventory", parents=[common], help="one row per file")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_inventory)

    p = sub.add_parser("matrix", parents=[common], help="option presence matrix")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_matrix)

    p = sub.add_parser("values", parents=[common], help="values of one option")
    p.add_argument("key")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_values)

    p = sub.add_parser("diff", parents=[common], help="options with differing values")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("docs", parents=[common], help="option names in PHost documentation")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_docs)

    p = sub.add_parser("coverage", parents=[common], help="config options vs documentation options")
    p.add_argument("docs", nargs="+")
    p.add_argument("--configs", nargs="+", required=True)
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser("json", parents=[common], help="complete dump")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_json)

    args = parser.parse_args(argv)
    if args.command == "coverage":
        args.func(args.docs, args)
    else:
        args.func(args.paths, args)


if __name__ == "__main__":
    main()
