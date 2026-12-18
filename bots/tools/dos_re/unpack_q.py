#!/usr/bin/env python3
"""Reproducible unpacker for The Q 1.52 ``Q.EXE`` (DOS, 16-bit real mode).

The executable is a self-decrypting MZ program:

* the MZ entry stub (file offset 0x6f00) XOR-decrypts the tail at 0x6f29
  (0x6ce bytes, key 0x12), probes for a leftover ``DUMP1.DAT`` and jumps into
  the decrypted tail;
* the tail installs INT3/INT1 based decryption/integrity code, decrypts the
  payload and transfers control to linear 0x10000;
* the payload is a Borland-Pascal style DOS program that expects a normal PSP
  at segment 0x0ff0 with the top-of-memory word at PSP:0x02.

This tool emulates that loader with Unicorn (x86-16), implements the small
subset of DOS/BIOS services the loader uses, and dumps the fully decrypted
64 KiB payload image.  It never writes to the original Q directory.

Dependencies: Python 3 and ``unicorn`` (``pip install unicorn``).  In the VPA
sandbox unicorn lives in /tmp/opencode/pydeps, so run e.g.::

    PYTHONPATH=/tmp/opencode/pydeps python3 bots/tools/dos_re/unpack_q.py \
        --qexe /home/max/DOS_F/BOTS/Q/Q/Q.EXE --out /tmp/opencode/theq_work/unpack

The default run (no command-line arguments) reaches the program's usage
message and exits; the dumped code region is deterministic and is checked
against ``CODE_SHA256`` with ``--verify``.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import struct
import sys
import time

try:  # sandbox fallback for the unmodified environment
    import unicorn  # noqa: F401
except ImportError:  # pragma: no cover
    _fallback = "/tmp/opencode/pydeps"
    if os.path.isdir(_fallback):
        sys.path.insert(0, _fallback)
    import unicorn  # noqa: F401

from unicorn import (
    Uc, UC_ARCH_X86, UC_MODE_16, UC_HOOK_CODE, UC_HOOK_INTR,
)
from unicorn.x86_const import (
    UC_X86_REG_AX, UC_X86_REG_BX, UC_X86_REG_CX, UC_X86_REG_DX,
    UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SI, UC_X86_REG_DI, UC_X86_REG_BP,
    UC_X86_REG_CS, UC_X86_REG_IP, UC_X86_REG_SS, UC_X86_REG_SP,
    UC_X86_REG_EFLAGS,
)

LOAD_SEG = 0x1000       # MZ load segment (payload ends up at linear 0x10000)
PSP_SEG = 0x0FF0       # DOS PSP segment used by the original DOSBox session
TOP_SEG = 0x9FFF       # top-of-memory paragraph stored in PSP:0x02
STUB_SEG = 0x9000      # scratch segment holding an ``iret`` for default vectors
ENV_SEG = 0x0EE0       # fake environment segment

# sha256 of the decrypted code region (image 0x0000..0xa400) for The Q 1.52
CODE_SHA256 = "1e5cd65e023784451c630708dae34a0c6d8f5b6a397b31be457929b9555017c0"
CODE_LEN = 0xA400


class DosEmu:
    def __init__(self, qexe: str, cmd_tail: str = "", game_dir: str | None = None,
                 seconds: float = 120.0, max_count: int = 200_000_000,
                 stop_addr: int | None = None, verbose: bool = False):
        self.qexe = qexe
        self.qdir = game_dir or os.path.dirname(os.path.abspath(qexe))
        self.cmd_tail = cmd_tail
        self.seconds = seconds
        self.max_count = max_count
        self.stop_addr = stop_addr
        self.verbose = verbose

        self.uc = Uc(UC_ARCH_X86, UC_MODE_16)
        self.uc.mem_map(0, 0x100000)

        self.files: dict[int, dict] = {}
        self.next_handle = 5
        self.heap_next = 0x2000
        self.input_q = bytearray(b"\r")
        self.no_key = 0
        self.out: list[str] = []
        self.trace: list[str] = []
        self.ints: dict[int, int] = {}
        self.total_int = 0
        self.stop_reason: str | None = None
        self.started = time.time()
        self.seen_payload = False

        self._load_image()

    # ------------------------------------------------------------------ setup
    def _load_image(self) -> None:
        data = open(self.qexe, "rb").read()
        hdr = struct.unpack("<14H", data[:28])
        self.mz = hdr
        self.uc.mem_write(LOAD_SEG << 4, data[hdr[4] * 16:])

        psp = PSP_SEG << 4
        self.uc.mem_write(psp, b"\xcd\x20" + struct.pack("<H", TOP_SEG))
        env = b"COMSPEC=C:\\COMMAND.COM\x00PATH=C:\\\x00\x00"
        self.uc.mem_write(ENV_SEG << 4, env)
        self.uc.mem_write(psp + 0x2C, struct.pack("<H", ENV_SEG))
        tail = self.cmd_tail.encode("latin1")
        self.uc.mem_write(psp + 0x80, bytes([len(tail)]) + tail + b"\r")
        self.uc.mem_write(psp + 0x18, bytes([0, 1, 2, 3, 4]) + b"\xff" * 15)

        for i in range(256):
            self.uc.mem_write(i * 4, struct.pack("<HH", 0, STUB_SEG))
        self.uc.mem_write(STUB_SEG << 4, b"\xcf")  # iret

        u = self.uc
        u.reg_write(UC_X86_REG_CS, LOAD_SEG + hdr[11])
        u.reg_write(UC_X86_REG_IP, hdr[10])
        u.reg_write(UC_X86_REG_SS, LOAD_SEG + hdr[7])
        u.reg_write(UC_X86_REG_SP, hdr[8])
        u.reg_write(UC_X86_REG_DS, PSP_SEG)
        u.reg_write(UC_X86_REG_ES, PSP_SEG)
        u.reg_write(UC_X86_REG_CX, 0x00FF)
        u.reg_write(UC_X86_REG_DX, PSP_SEG)
        u.reg_write(UC_X86_REG_SI, 0x0100)
        u.reg_write(UC_X86_REG_DI, 0xFFFE)
        u.reg_write(UC_X86_REG_BP, 0x091C)
        u.reg_write(UC_X86_REG_EFLAGS, 0x0202)

    # --------------------------------------------------------------- helpers
    def _flags(self) -> int:
        return self.uc.reg_read(UC_X86_REG_EFLAGS) & 0xFFFF

    def _set_flags(self, value: int) -> None:
        self.uc.reg_write(UC_X86_REG_EFLAGS, value & 0xFFFF)

    def _set_cf(self, value: bool) -> None:
        fl = self._flags()
        self._set_flags(fl | 1 if value else fl & ~1)

    def _ok(self, ax: int | None = None) -> None:
        if ax is not None:
            self.uc.reg_write(UC_X86_REG_AX, ax)
        self._set_cf(False)

    def _err(self, code: int) -> None:
        self.uc.reg_write(UC_X86_REG_AX, code)
        self._set_cf(True)

    def _cstr(self, seg: int, off: int, limit: int = 1024) -> str:
        raw = bytearray()
        for i in range(limit):
            ch = self.uc.mem_read(((seg << 4) + off + i) & 0xFFFFF, 1)[0]
            if ch == 0:
                break
            raw.append(ch)
        return raw.decode("latin1", "replace")

    def _stop(self, reason: str) -> None:
        if self.stop_reason is None:
            self.stop_reason = reason
        self.uc.emu_stop()

    def _handle(self, name: str, data: bytes, write: bool = False) -> int:
        h = self.next_handle
        self.next_handle += 1
        self.files[h] = {"name": name, "data": bytearray(data), "pos": 0, "write": write}
        return h

    def _vfs_path(self, name: str) -> str | None:
        name = name.replace("/", "\\").upper()
        if len(name) > 1 and name[1] == ":":
            name = name[2:]
        name = name.rsplit("\\", 1)[-1]
        if not name:
            return None
        p = os.path.join(self.qdir, name)
        return p if os.path.isfile(p) else None

    # ------------------------------------------------------------- services
    def _int21(self, ah: int, al: int, bx: int, cx: int, dx: int, ds: int,
               ip: int) -> None:
        u = self.uc
        if ah == 0x00:
            self._stop("int21-00-terminate")
        elif ah == 0x30:
            u.reg_write(UC_X86_REG_AX, 0x0005)
            u.reg_write(UC_X86_REG_BX, 0)
            u.reg_write(UC_X86_REG_CX, 0)
            self._ok()
        elif ah == 0x02:
            self.out.append(chr(dx & 0xFF))
            u.reg_write(UC_X86_REG_AX, (u.reg_read(UC_X86_REG_AX) & 0xFF00) | (dx & 0xFF))
        elif ah == 0x09:
            self.out.append(self._cstr(ds, dx))
        elif ah == 0x40:
            data = bytes(u.mem_read((ds << 4) + dx, cx)) if cx else b""
            if bx in (1, 2):
                self.out.append(data.decode("latin1", "replace"))
            else:
                h = self.files.get(bx)
                if h is not None:
                    if h["pos"] > len(h["data"]):
                        h["data"].extend(b"\x00" * (h["pos"] - len(h["data"])))
                    h["data"][h["pos"]:h["pos"] + cx] = data
                    h["pos"] += cx
                self.trace.append("WRITE h=%d n=%d" % (bx, cx))
            self._ok(cx)
        elif ah == 0x3D:
            fn = self._cstr(ds, dx)
            up = fn.replace("/", "\\").upper().rsplit("\\", 1)[-1]
            if up in ("CON", "PRN", "AUX", "NUL") or not up:
                self._ok(self._handle(up or "CON", b"", write=True))
                return
            path = self._vfs_path(fn)
            if path:
                data = open(path, "rb").read()
                h = self._handle(up, data, write=bool(al & 2))
                self.trace.append("OPEN %r -> h=%d size=%d" % (fn, h, len(data)))
                self._ok(h)
            else:
                self.trace.append("OPEN %r -> not found" % fn)
                self._err(2)
        elif ah == 0x3C:
            self._ok(self._handle(self._cstr(ds, dx).upper(), b"", write=True))
        elif ah == 0x3E:
            self.files.pop(bx, None)
            self._ok()
        elif ah == 0x3F:
            if bx == 0:
                n = min(cx, len(self.input_q))
                if n == 0 and cx:
                    self.input_q.extend(b"\r")
                    n = min(cx, len(self.input_q))
                u.mem_write((ds << 4) + dx, bytes(self.input_q[:n]))
                del self.input_q[:n]
                self._ok(n)
                return
            h = self.files.get(bx)
            if h is None:
                self._err(6)
                return
            n = min(cx, len(h["data"]) - h["pos"])
            if n > 0:
                u.mem_write((ds << 4) + dx, bytes(h["data"][h["pos"]:h["pos"] + n]))
                h["pos"] += n
            self._ok(n)
        elif ah == 0x42:
            h = self.files.get(bx)
            if h is None:
                self._err(6)
                return
            off = (dx << 16) | cx
            if off >= 0x80000000:
                off -= 0x100000000
            if al == 0:
                h["pos"] = off
            elif al == 1:
                h["pos"] += off
            elif al == 2:
                h["pos"] = len(h["data"]) + off
            h["pos"] = max(0, h["pos"])
            u.reg_write(UC_X86_REG_AX, h["pos"] & 0xFFFF)
            u.reg_write(UC_X86_REG_DX, (h["pos"] >> 16) & 0xFFFF)
            self._ok()
        elif ah == 0x41:
            self._err(2)  # never delete anything from the read-only Q directory
        elif ah == 0x44:
            if al == 0:  # get device information
                if bx in (0, 1, 2):
                    u.reg_write(UC_X86_REG_DX, 0x80D3)
                elif bx == 3:
                    u.reg_write(UC_X86_REG_DX, 0x80C0)
                elif bx == 4:
                    u.reg_write(UC_X86_REG_DX, 0x00A0)
                else:
                    u.reg_write(UC_X86_REG_DX, 0x0000)
                self._ok()
            elif al == 1:
                self._ok()
            elif al in (6, 7):
                u.reg_write(UC_X86_REG_AX, ah << 8)
                self._ok()
            else:
                self._err(1)
        elif ah == 0x25:
            u.mem_write(al * 4, struct.pack("<HH", dx, ds))
        elif ah == 0x35:
            off, seg = struct.unpack("<HH", u.mem_read(al * 4, 4))
            u.reg_write(UC_X86_REG_BX, off)
            u.reg_write(UC_X86_REG_ES, seg)
        elif ah == 0x4C:
            self._stop("exit-%d" % al)
        elif ah == 0x4A:
            self._ok()
        elif ah == 0x48:
            seg = self.heap_next
            self.heap_next += bx
            self._ok(seg) if self.heap_next <= TOP_SEG else self._err(8)
        elif ah == 0x49:
            self._ok()
        elif ah == 0x1A:
            self._ok()
        elif ah == 0x2A:
            u.reg_write(UC_X86_REG_CX, 2026)
            u.reg_write(UC_X86_REG_DX, 0x0712)
            u.reg_write(UC_X86_REG_AX, 5)
            self._ok()
        elif ah == 0x2C:
            u.reg_write(UC_X86_REG_CX, 0x0C00)
            u.reg_write(UC_X86_REG_DX, 0)
            self._ok()
        elif ah == 0x19:
            self._ok(2)
        elif ah == 0x0E:
            self._ok()
        elif ah == 0x47:
            u.mem_write((ds << 4) + self.uc.reg_read(UC_X86_REG_SI), b"C:\\\x00")
            self._ok()
        elif ah in (0x01, 0x07, 0x08):
            ch = self.input_q[0] if self.input_q else 0x0D
            if self.input_q:
                del self.input_q[0]
            u.reg_write(UC_X86_REG_AX, (u.reg_read(UC_X86_REG_AX) & 0xFF00) | ch)
        elif ah == 0x0A:
            u.mem_write((ds << 4) + dx, b"\x01\r\r")
        elif ah == 0x0B:
            self.no_key += 1
            self._ok(0xFF if self.no_key > 2000 else 0)
            if self.no_key > 2000:
                self.no_key = 0
        elif ah == 0x0C:
            u.reg_write(UC_X86_REG_AX, (u.reg_read(UC_X86_REG_AX) & 0xFF00) | 0x0D)
        elif ah == 0x36:
            u.reg_write(UC_X86_REG_AX, 4)
            u.reg_write(UC_X86_REG_BX, 0xFFFF)
            u.reg_write(UC_X86_REG_CX, 0x200)
            u.reg_write(UC_X86_REG_DX, 0xFFFF)
            self._ok()
        elif ah == 0x58:
            self._ok(0)
        elif ah in (0x4E, 0x4F):
            self._err(18)
        elif ah == 0x57:
            u.reg_write(UC_X86_REG_CX, 0)
            u.reg_write(UC_X86_REG_DX, 0x5A21)
            self._ok()
        elif ah == 0x45:
            h = self.files.get(bx)
            self._ok(self._handle(h["name"], bytes(h["data"]))) if h else self._err(6)
        elif ah == 0x4B:
            self._err(8)
        else:
            self.trace.append("INT21 unhandled ah=%02x ax=%04x at %04x:%04x"
                              % (ah, u.reg_read(UC_X86_REG_AX),
                                 u.reg_read(UC_X86_REG_CS), ip))
            self._stop("int21-unhandled-%02x" % ah)

    def _intr(self, uc, intno: int, user) -> None:
        self.total_int += 1
        self.ints[intno] = self.ints.get(intno, 0) + 1
        u = self.uc
        ax = u.reg_read(UC_X86_REG_AX)
        ip = u.reg_read(UC_X86_REG_IP)
        off, seg = struct.unpack("<HH", u.mem_read(intno * 4, 4))
        if seg == STUB_SEG and off == 0:
            if intno == 0x21:
                self._int21((ax >> 8) & 0xFF, ax & 0xFF,
                            u.reg_read(UC_X86_REG_BX), u.reg_read(UC_X86_REG_CX),
                            u.reg_read(UC_X86_REG_DX), u.reg_read(UC_X86_REG_DS), ip)
                return
            if intno == 0x20:
                self._stop("int20")
                return
            if intno == 0x10:
                ah = (ax >> 8) & 0xFF
                if ah == 0x03:
                    u.reg_write(UC_X86_REG_CX, 0)
                    u.reg_write(UC_X86_REG_DX, 0)
                elif ah == 0x0F:
                    u.reg_write(UC_X86_REG_AX, 0x5003)
                else:
                    u.reg_write(UC_X86_REG_AX, 0)
                return
            if intno == 0x11:
                u.reg_write(UC_X86_REG_AX, 0x0021)
                return
            if intno == 0x12:
                u.reg_write(UC_X86_REG_AX, 640)
                return
            if intno == 0x16:
                ah = (ax >> 8) & 0xFF
                if ah in (0x01, 0x02):
                    self.no_key += 1
                    self._set_flags(self._flags() | 0x40)
                    u.reg_write(UC_X86_REG_AX, 0)
                    if self.no_key > 2000:
                        self.no_key = 0
                        self._set_flags(self._flags() & ~0x40)
                        u.reg_write(UC_X86_REG_AX, 0x1C0D)
                else:
                    u.reg_write(UC_X86_REG_AX, 0x1C0D)
                return
            if intno == 0x1A:
                u.reg_write(UC_X86_REG_CX, 0)
                u.reg_write(UC_X86_REG_DX, 0x1234)
                u.reg_write(UC_X86_REG_AX, 0)
                return
            if intno == 0x33:
                u.reg_write(UC_X86_REG_AX, 0)
                u.reg_write(UC_X86_REG_BX, 0)
                return
            if intno == 0x2F:
                u.reg_write(UC_X86_REG_AX, 0)
                return
            if intno == 0x67:
                ah = (ax >> 8) & 0xFF
                u.reg_write(UC_X86_REG_AX, (ah << 8) | 0x84)
                return
            if intno == 0x15:
                self._set_cf(True)
                u.reg_write(UC_X86_REG_AX, (ax & 0xFF00) | 0x86)
                return
            if intno in (0x03, 0x01, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E,
                         0x0F, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F, 0x23, 0x24, 0x28):
                return  # iret
            self.trace.append("INT %02x unhandled at %04x:%04x" % (intno, u.reg_read(UC_X86_REG_CS), ip))
            self._stop("int-%02x" % intno)
            return
        # program-installed handler: push flags/cs/ip and jump
        sp = u.reg_read(UC_X86_REG_SP)
        ss = u.reg_read(UC_X86_REG_SS)
        flags = self._flags()
        pushed = (flags & ~0x300) | 0x2
        for value in (pushed, u.reg_read(UC_X86_REG_CS), ip):
            sp = (sp - 2) & 0xFFFF
            u.mem_write((ss << 4) + sp, struct.pack("<H", value))
        u.reg_write(UC_X86_REG_SP, sp)
        self._set_flags(flags & ~0x300)
        u.reg_write(UC_X86_REG_CS, seg)
        u.reg_write(UC_X86_REG_IP, off)

    def _code(self, uc, addr: int, size: int, user) -> None:
        if self.stop_addr is not None and addr == self.stop_addr:
            self._stop("stop-addr")
            return
        if addr == 0x10000 and not self.seen_payload:
            self.seen_payload = True
            self.trace.append("payload entry at linear 0x10000")

    # ------------------------------------------------------------------- run
    def run(self) -> None:
        self.uc.hook_add(UC_HOOK_INTR, self._intr)
        self.uc.hook_add(UC_HOOK_CODE, self._code, begin=0, end=0xFFFFF)
        hdr = self.mz
        try:
            self.uc.emu_start((LOAD_SEG + hdr[11]) * 16 + hdr[10], 0,
                              timeout=int(self.seconds * 1e6), count=self.max_count)
        except Exception as exc:  # noqa: BLE001 - report emulation faults
            self.trace.append("EXC %s" % exc)

    def image(self) -> bytes:
        return bytes(self.uc.mem_read(0x10000, 0x10000))

    def memory(self) -> bytes:
        return bytes(self.uc.mem_read(0, 0x100000))

    def state(self) -> dict:
        u = self.uc
        return {
            "stop": self.stop_reason,
            "cs_ip": (u.reg_read(UC_X86_REG_CS), u.reg_read(UC_X86_REG_IP)),
            "ds": u.reg_read(UC_X86_REG_DS),
            "es": u.reg_read(UC_X86_REG_ES),
            "ss_sp": (u.reg_read(UC_X86_REG_SS), u.reg_read(UC_X86_REG_SP)),
            "ints": dict(sorted(self.ints.items())),
            "seconds": round(time.time() - self.started, 2),
            "output": "".join(self.out),
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--qexe", default="/home/max/DOS_F/BOTS/Q/Q/Q.EXE")
    ap.add_argument("--game-dir", default=None, help="directory used as read-only CWD (default: Q.EXE's directory)")
    ap.add_argument("--out", default="/tmp/opencode/theq_work/unpack")
    ap.add_argument("--args", default="", help="command-line tail passed to Q.EXE")
    ap.add_argument("--stop", default="", help="stop at this linear address (hex)")
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--count", type=int, default=200_000_000)
    ap.add_argument("--full", action="store_true", help="also dump the whole 1 MiB memory")
    ap.add_argument("--verify", action="store_true", help="check the code-region sha256")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    emu = DosEmu(args.qexe, cmd_tail=args.args, game_dir=args.game_dir,
                 seconds=args.seconds, max_count=args.count,
                 stop_addr=int(args.stop, 16) if args.stop else None)
    emu.run()
    img = emu.image()
    os.makedirs(args.out, exist_ok=True)
    img_path = os.path.join(args.out, "q_payload_64k.bin")
    with open(img_path, "wb") as fh:
        fh.write(img)
    if args.full:
        with open(os.path.join(args.out, "mem_1m.bin"), "wb") as fh:
            fh.write(emu.memory())

    st = emu.state()
    digest = hashlib.sha256(img[:CODE_LEN]).hexdigest()
    print("stop        :", st["stop"])
    print("cs:ip       : %04x:%04x   ds=%04x es=%04x ss:sp=%04x:%04x"
          % (st["cs_ip"][0], st["cs_ip"][1], st["ds"], st["es"], st["ss_sp"][0], st["ss_sp"][1]))
    print("interrupts  :", {hex(k): v for k, v in st["ints"].items()})
    print("elapsed     : %.2fs" % st["seconds"])
    print("output      :", repr(st["output"][:500]))
    print("image       : %s (%d bytes)" % (img_path, len(img)))
    print("code sha256 :", digest)
    if args.verify:
        if digest != CODE_SHA256:
            print("VERIFY FAILED: expected", CODE_SHA256)
            return 1
        print("VERIFY OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
