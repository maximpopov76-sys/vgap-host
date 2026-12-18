#!/usr/bin/env python3
"""Exploratory structure scanner for The Q script modules (``*.Q``).

Only the very beginning of the format is confirmed (by differential runs of
Q.EXE 1.52 under an emulator, see arena/analysis/DOS-RE-THEQ.md):

===== =========================================================
off   meaning
===== =========================================================
0x00  4-byte magic ``QSCR``
0x04  5-byte module header/version field (only 0x04 validated by Q.EXE:
      changing it makes Q.EXE print "Incompatible Q-module version")
0x09  1-byte title length, then that many title characters
0x15  start of the body stream (11 bytes in QPLAYER.Q 1.52)
0x20  1-byte MEMO page count (changing it to 255 makes Q.EXE print
      "Illegal number of MEMO pages: 255")
===== =========================================================

The rest of the file is a tag stream: printable strings are embedded with a
one-byte length prefix, and several recurring record shapes are visible.  This
scanner reports those shapes with their offsets so the next phase (an opcode
map from the interpreter) has a concrete anchor list.  It is deliberately
conservative: patterns are labelled *observed*, not decoded.

Usage::

    python3 qmodule_scan.py /home/max/DOS_F/BOTS/Q/Q/QPLAYER.Q
    python3 qmodule_scan.py --json QPLAYER.Q
"""

from __future__ import annotations

import argparse
import json
import struct
from collections import Counter

MAGIC = b"QSCR"
HEADER_MIN = 0x21


def parse_header(data: bytes) -> dict:
    if len(data) < 0x0A:
        raise ValueError("file too short")
    if data[:4] != MAGIC:
        raise ValueError("not a Q module: magic %r != %r" % (data[:4], MAGIC))
    title_len = data[0x09]
    title = data[0x0A:0x0A + title_len].decode("latin1", "replace")
    return {
        "magic": MAGIC.decode(),
        "field_04": data[0x04:0x09].hex(),
        "title_len": title_len,
        "title": title,
        "body_start": 0x0A + title_len,
        "memo_count": data[0x20] if len(data) > 0x20 else None,
        "size": len(data),
    }


def _printable(chunk: bytes) -> bool:
    return all(0x20 <= c <= 0x7E or c in (0x09, 0x0A, 0x0D) for c in chunk)


def scan_strings(data: bytes, start: int, min_len: int = 4, max_len: int = 255):
    """Yield (offset, length, text) for plausible length-prefixed strings.

    A candidate is a byte n in [min_len, max_len] followed by n printable
    bytes.  Overlapping candidates are resolved in favour of the longest text
    starting at the earliest offset.
    """
    out = []
    i = start
    n = len(data)
    while i < n - 1:
        ln = data[i]
        if min_len <= ln <= max_len and i + 1 + ln <= n and _printable(data[i + 1:i + 1 + ln]):
            out.append((i, ln, data[i + 1:i + 1 + ln].decode("latin1", "replace")))
            i += 1 + ln
        else:
            i += 1
    return out


def classify_prefix(data: bytes, off: int) -> str:
    """Describe the bytes immediately before a length-prefixed string."""
    p2 = data[max(0, off - 2):off].hex()
    p3 = data[max(0, off - 3):off].hex()
    p5 = data[max(0, off - 5):off].hex()
    if p2 == "0201":
        return "02 01 <len> str"
    if p5 == "0e10001801":
        return "0e 10 00 18 01 <len> str"
    if p3 == "1801 0b".replace(" ", ""):
        return "18 01 <len> str"
    return "prefix=" + p5


def scan_u32_records(data: bytes, tag: bytes):
    """Find ``tag <u32>`` records and return (offset, value) pairs."""
    out = []
    i = 0
    while True:
        j = data.find(tag, i)
        if j < 0:
            break
        if j + len(tag) + 4 <= len(data):
            out.append((j, struct.unpack("<I", data[j + len(tag):j + len(tag) + 4])[0]))
        i = j + 1
    return out


def analyse(data: bytes) -> dict:
    hdr = parse_header(data)
    strings = scan_strings(data, hdr["body_start"])
    pref = Counter(classify_prefix(data, o) for o, _, _ in strings)
    u32_14 = scan_u32_records(data, b"\x14\x00\x03")
    hist = Counter(data[hdr["body_start"]:])
    return {
        "header": hdr,
        "strings": [
            {"off": o, "len": ln, "text": t[:120], "prefix": classify_prefix(data, o)}
            for o, ln, t in strings
        ],
        "string_prefixes": dict(pref.most_common()),
        "records_14_00_03": [(o, v) for o, v in u32_14],
        "byte_histogram_top": [[hex(k), v] for k, v in hist.most_common(16)],
    }


def report(res: dict) -> str:
    h = res["header"]
    lines = []
    lines.append("The Q module: %d bytes" % h["size"])
    lines.append("  magic        : %s" % h["magic"])
    lines.append("  field 04..08 : %s" % h["field_04"])
    lines.append("  title (%d)   : %r" % (h["title_len"], h["title"]))
    lines.append("  body starts  : 0x%x" % h["body_start"])
    lines.append("  memo count   : %s (byte at 0x20, observed)" % h["memo_count"])
    lines.append("  strings      : %d length-prefixed candidates" % len(res["strings"]))
    for k, v in res["string_prefixes"].items():
        lines.append("    %-24s %4d" % (k, v))
    lines.append("  byte histogram (body): %s" % ", ".join("%s:%d" % (k, v) for k, v in res["byte_histogram_top"]))
    lines.append("  14 00 03 <u32> records: %d" % len(res["records_14_00_03"]))
    vals = [v for _, v in res["records_14_00_03"]]
    if vals:
        lines.append("    value range %d..%d, distinct %d" % (min(vals), max(vals), len(set(vals))))
        lines.append("    first 16: %s" % ", ".join("0x%x@0x%x" % (v, o) for o, v in res["records_14_00_03"][:16]))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Scan a The Q script module")
    ap.add_argument("module")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    data = open(args.module, "rb").read()
    res = analyse(data)
    if args.json:
        print(json.dumps(res, indent=1))
    else:
        print(report(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
