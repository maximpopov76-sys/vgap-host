#!/usr/bin/env python3
# ruff: noqa: E702
"""Run The Q 1.52 (DOS) in a Unicorn-based DOS VFS and trace one turn.

The Q is a host-side AI for VGA Planets.  This helper boots the original
Q.EXE with a fake PSP/IVT, maps DOS file I/O onto a directory tree, and lets
The Q play one race on a *copy* of a HOST game set.  It is a reverse
engineering instrument: the same run can count executed basic blocks, watch
memory, trap at a block, patch bytes in memory or dump memory.

All filesystem writes are restricted to --mount (use a /tmp directory); the
original HOST/Q directories are only ever read.  Never run it against a live
game directory.

Dependencies: Python 3 and unicorn (``pip install unicorn``).  In the VPA
sandbox unicorn lives in /tmp/opencode/pydeps::

    PYTHONPATH=/tmp/opencode/pydeps python3 bots/tools/dos_re/run_q_trace.py \
        --mount /tmp/opencode/theq_work/vroot --cwd Q --args 'C:\\GAME2\\ a'

Example (phase-2 run that played a full turn)::

    ... --args 'C:\\GAME2\\ a' --blocks --seconds 120

``--dos-time HH:MM:SS[.hh]`` controls the clock returned by INT 21h AH=2Ch
(The Q seeds its PRNG with CX:DX); the default 12:00:00 keeps old runs
reproducible.  ``Q.REG`` is found the way DOS finds it: the environment block
ends with the ASCIIZ program path, so The Q derives ``Q.REG`` from
``Q.EXE``'s name and current directory.
"""
import argparse
import fnmatch
import os
import struct
import sys
import time

try:  # package import (tests) or plain script execution
    from .dos_support import build_environment, dos_time_regs
except ImportError:
    from dos_support import build_environment, dos_time_regs

try:  # sandbox fallback for the unmodified environment
    import unicorn  # noqa: F401
except ImportError:  # pragma: no cover
    _fallback = '/tmp/opencode/pydeps'
    if os.path.isdir(_fallback):
        sys.path.insert(0, _fallback)
from unicorn import (
    Uc, UC_ARCH_X86, UC_MODE_16, UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_INTR,
    UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
)
from unicorn.x86_const import (
    UC_X86_REG_AX, UC_X86_REG_BX, UC_X86_REG_CX, UC_X86_REG_DX,
    UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SI, UC_X86_REG_DI, UC_X86_REG_BP,
    UC_X86_REG_CS, UC_X86_REG_IP, UC_X86_REG_SS, UC_X86_REG_SP,
    UC_X86_REG_EFLAGS, UC_X86_REG_FLAGS,
)

QEXE = '/home/max/DOS_F/BOTS/Q/Q/Q.EXE'
LOAD_SEG = 0x1000
PSP_SEG = 0x0ff0
TOP_SEG = 0x9fff
STUB_SEG = 0x9000
ENV_SEG = 0x0ee0

ap = argparse.ArgumentParser()
ap.add_argument('--qexe', default=QEXE)
ap.add_argument('--mount', default='/tmp/opencode/theq_work/vroot')
ap.add_argument('--cwd', default='Q')
ap.add_argument('--args', default=r'C:\GAME\ /s1')
ap.add_argument('--stop', default='')
ap.add_argument('--count', type=int, default=2_000_000_000)
ap.add_argument('--seconds', type=float, default=300)
ap.add_argument('--dump', default='/tmp/opencode/theq_work/runq')
ap.add_argument('--trace-int', type=int, default=0)
ap.add_argument('--max-int', type=int, default=400)
ap.add_argument('--watch', default='')
ap.add_argument('--watchw', default='')
ap.add_argument('--callers', default='')
ap.add_argument('--trap', default='')
ap.add_argument('--blocks', action='store_true')
ap.add_argument('--trap-keep', action='store_true')
ap.add_argument('--poke', default='')
ap.add_argument('--patch', default='')
ap.add_argument('--key-after', type=int, default=2000)
ap.add_argument('--token-log', default='', help='write a token dispatch log (TSV) for qmodule_disasm --trace')
ap.add_argument('--token-max', type=int, default=200000)
ap.add_argument('--only-token', type=int, default=-1)
ap.add_argument('--token-window', default='', help='START:LEN (hex) - log only dispatches inside this module range')
ap.add_argument('--dos-time', default='12:00:00',
                help='DOS clock for INT 21 AH=2C as HH:MM:SS[.hh] or seconds '
                     '(default 12:00:00, i.e. the historical behaviour)')
args = ap.parse_args()
DOS_TIME = dos_time_regs(args.dos_time)

b = open(args.qexe, 'rb').read()
f = struct.unpack('<14H', b[:28])
load_mod = b[f[4] * 16:]
uc = Uc(UC_ARCH_X86, UC_MODE_16)
uc.mem_map(0, 0x100000)
uc.mem_write(LOAD_SEG << 4, load_mod)

psp = PSP_SEG << 4
uc.mem_write(psp, b'\xcd\x20' + struct.pack('<H', TOP_SEG))
_env = build_environment([r'COMSPEC=C:\COMMAND.COM', 'PATH=C:\\'],
                         os.path.basename(args.qexe).upper())
uc.mem_write(ENV_SEG << 4, _env)
uc.mem_write(psp + 0x2c, struct.pack('<H', ENV_SEG))
tail = args.args.encode('latin1')
uc.mem_write(psp + 0x80, bytes([len(tail)]) + tail + b'\r')
uc.mem_write(psp + 0x18, bytes([0, 1, 2, 3, 4]) + b'\xff' * 15)
for i in range(256):
    uc.mem_write(i * 4, struct.pack('<HH', 0, STUB_SEG))
uc.mem_write(STUB_SEG << 4, b'\xcf')

uc.reg_write(UC_X86_REG_CS, LOAD_SEG + f[11])
uc.reg_write(UC_X86_REG_IP, f[10])
uc.reg_write(UC_X86_REG_SS, LOAD_SEG + f[7])
uc.reg_write(UC_X86_REG_SP, f[8])
uc.reg_write(UC_X86_REG_DS, PSP_SEG)
uc.reg_write(UC_X86_REG_ES, PSP_SEG)
uc.reg_write(UC_X86_REG_CX, 0x00ff)
uc.reg_write(UC_X86_REG_DX, PSP_SEG)
uc.reg_write(UC_X86_REG_SI, 0x0100)
uc.reg_write(UC_X86_REG_DI, 0xfffe)
uc.reg_write(UC_X86_REG_BP, 0x091c)
uc.reg_write(UC_X86_REG_FLAGS, 0x0202)

started = time.time()
stop_reason = None
ints = {}
total_int = 0
out = []
trace = []
last_int21 = []
next_handle = 5
handles = {}          # handle -> dict(kind='file', fh=..., name=...) | dict(kind='dev', name=...)
heap_next = 0x2000
input_q = bytearray(b'\r')
no_key = [0]
stop_addr = int(args.stop, 0) if args.stop else None
seen_payload = False
dta = [0x80, PSP_SEG]  # offset, segment


# --------------------------------------------------------------------- VFS
class VFS:
    def __init__(self, mount, cwd):
        self.mount = os.path.abspath(mount)
        self.cwd = cwd  # relative to mount

    def resolve(self, dos_path):
        p = dos_path.replace('/', '\\')
        if len(p) > 1 and p[1] == ':':
            p = p[2:]
        if p.startswith('\\'):
            full = os.path.join(self.mount, p.lstrip('\\'))
        else:
            full = os.path.join(self.mount, self.cwd, p)
        return os.path.normpath(full).replace('\\', os.sep)

    def inside(self, path):
        return os.path.commonpath([self.mount, os.path.abspath(path)]) == self.mount

    def chdir(self, dos_path):
        p = self.resolve(dos_path)
        if os.path.isdir(p):
            self.cwd = os.path.relpath(p, self.mount)
            return True
        return False

    def getcwd(self):
        c = self.cwd.replace('/', '\\')
        return '\\' + c if c not in ('', '.') else '\\'


vfs = VFS(args.mount, args.cwd)


def get_flags():
    return uc.reg_read(UC_X86_REG_EFLAGS) & 0xffff


def set_flags(fl):
    uc.reg_write(UC_X86_REG_EFLAGS, fl & 0xffff)


def set_cf(v):
    fl = get_flags()
    set_flags(fl | 1 if v else fl & ~1)


def ret_ok(ax=None):
    if ax is not None:
        uc.reg_write(UC_X86_REG_AX, ax)
    set_cf(0)


def ret_err(code):
    uc.reg_write(UC_X86_REG_AX, code)
    set_cf(1)


def read_cstr(seg, off, limit=1024):
    data = bytearray()
    for i in range(limit):
        c = uc.mem_read(((seg << 4) + off + i) & 0xfffff, 1)[0]
        if c == 0:
            break
        data.append(c)
    return bytes(data).decode('latin1', 'replace')


def jft_set(h):
    if 5 <= h < 20:
        uc.mem_write(psp + 0x18 + h, b'\x01')


def open_handle(dos_name, fh, name):
    global next_handle
    h = next_handle
    next_handle += 1
    handles[h] = dict(kind='file', fh=fh, name=name, path=dos_name)
    jft_set(h)
    return h


def stop(reason):
    global stop_reason
    if stop_reason is None:
        stop_reason = reason
    uc.emu_stop()


# --------------------------------------------------------------- services
def do_int21(ah, al, bx, cx, dx, ds, es, si, di, ip):
    global next_handle, heap_next
    if ah == 0x00:
        stop('int21-00')
        return
    if ah == 0x30:
        uc.reg_write(UC_X86_REG_AX, 0x0005)
        uc.reg_write(UC_X86_REG_BX, 0)
        uc.reg_write(UC_X86_REG_CX, 0)
        ret_ok()
        return
    if ah == 0x02:
        out.append(chr(dx & 0xff))
        uc.reg_write(UC_X86_REG_AX, (uc.reg_read(UC_X86_REG_AX) & 0xff00) | (dx & 0xff))
        return
    if ah == 0x09:
        out.append(read_cstr(ds, dx))
        return
    if ah == 0x40:
        data = bytes(uc.mem_read((ds << 4) + dx, cx)) if cx else b''
        h = handles.get(bx)
        if bx in (1, 2) or (h and h['kind'] == 'dev'):
            out.append(data.decode('latin1', 'replace'))
            ret_ok(cx)
        elif h and h['kind'] == 'file':
            h['fh'].write(data)
            h['fh'].flush()
            ret_ok(cx)
        else:
            ret_err(6)
        return
    if ah == 0x3d:
        fn = read_cstr(ds, dx)
        up = fn.replace('/', '\\').upper().rsplit('\\', 1)[-1]
        if up in ('CON', 'PRN', 'AUX', 'NUL') or not up:
            ret_ok(open_handle(fn, None, up or 'CON'))
            return
        path = vfs.resolve(fn)
        if os.path.isfile(path) and vfs.inside(path):
            try:
                fh = open(path, 'r+b' if al & 3 else 'rb')
            except OSError:
                fh = open(path, 'rb')
            h = open_handle(fn, fh, up)
            trace.append('OPEN %r -> h=%d size=%d' % (fn, h, os.path.getsize(path)))
            ret_ok(h)
        else:
            trace.append('OPEN %r -> not found (%s)' % (fn, path))
            ret_err(2)
        return
    if ah == 0x3c or ah == 0x5b:
        fn = read_cstr(ds, dx)
        path = vfs.resolve(fn)
        if not vfs.inside(path):
            ret_err(5)
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fh = open(path, 'w+b')
        trace.append('CREATE %r -> %s' % (fn, path))
        ret_ok(open_handle(fn, fh, os.path.basename(path).upper()))
        return
    if ah == 0x3e:
        h = handles.pop(bx, None)
        if h and h['kind'] == 'file' and h['fh']:
            h['fh'].close()
        ret_ok()
        return
    if ah == 0x3f:
        h = handles.get(bx)
        if h and h['kind'] == 'file':
            data = h['fh'].read(cx)
            uc.mem_write((ds << 4) + dx, data)
            ret_ok(len(data))
            return
        if h and h['kind'] == 'dev':
            n = min(cx, len(input_q))
            data = bytes(input_q[:n]); del input_q[:n]
            uc.mem_write((ds << 4) + dx, data)
            ret_ok(n)
            return
        if bx == 0:
            n = min(cx, len(input_q))
            data = bytes(input_q[:n]); del input_q[:n]
            uc.mem_write((ds << 4) + dx, data)
            ret_ok(n)
            return
        ret_err(6)
        return
    if ah == 0x42:
        h = handles.get(bx)
        if not h or h['kind'] != 'file':
            ret_err(6)
            return
        off = (cx << 16) | dx
        if off >= 0x80000000:
            off -= 0x100000000
        trace.append('SEEK h=%d off=%d(0x%x) whence=%d' % (bx, off, off & 0xffffffff, al))
        try:
            pos = h['fh'].seek(off, al)
        except (OSError, ValueError) as e:
            trace.append('SEEK FAIL h=%d off=%d whence=%d %s' % (bx, off, al, e))
            ret_err(1)
            return
        uc.reg_write(UC_X86_REG_AX, pos & 0xffff)
        uc.reg_write(UC_X86_REG_DX, (pos >> 16) & 0xffff)
        ret_ok()
        return
    if ah == 0x41:
        fn = read_cstr(ds, dx)
        path = vfs.resolve(fn)
        try:
            if vfs.inside(path):
                os.remove(path)
            ret_ok()
        except OSError:
            ret_err(2)
        return
    if ah == 0x43:
        if al == 0:
            uc.reg_write(UC_X86_REG_CX, 0x20)
            ret_ok()
        else:
            ret_ok()
        return
    if ah == 0x44:
        sub = al
        if sub == 0:
            dxv = 0x80d3 if bx in (0, 1, 2) else (0x80c0 if bx == 3 else (0x00a0 if bx == 4 else 0))
            uc.reg_write(UC_X86_REG_DX, dxv)
            ret_ok()
        elif sub == 1:
            ret_ok()
        elif sub in (6, 7):
            uc.reg_write(UC_X86_REG_AX, (ah << 8) | (0 if sub == 6 else 0xff))
            ret_ok()
        elif sub == 8:
            uc.reg_write(UC_X86_REG_AX, 0)
            ret_ok()
        else:
            ret_err(1)
        return
    if ah == 0x45:
        h = handles.get(bx)
        if h and h['kind'] == 'file':
            ret_ok(open_handle(h['path'], h['fh'], h['name']))
        else:
            ret_err(6)
        return
    if ah == 0x46:
        h = handles.get(bx)
        if h:
            handles[cx] = h
            ret_ok()
        else:
            ret_err(6)
        return
    if ah == 0x25:
        uc.mem_write(al * 4, struct.pack('<HH', dx, ds))
        return
    if ah == 0x35:
        o, s = struct.unpack('<HH', uc.mem_read(al * 4, 4))
        uc.reg_write(UC_X86_REG_BX, o)
        uc.reg_write(UC_X86_REG_ES, s)
        return
    if ah == 0x4c:
        stop('exit-%d' % al)
        return
    if ah == 0x4a:
        ret_ok()
        return
    if ah == 0x48:
        seg = heap_next
        heap_next += bx
        if heap_next > TOP_SEG:
            ret_err(8)
        else:
            ret_ok(seg)
        return
    if ah == 0x49:
        ret_ok()
        return
    if ah == 0x1a:
        dta[0], dta[1] = dx, ds
        ret_ok()
        return
    if ah == 0x2f:
        uc.reg_write(UC_X86_REG_BX, dta[0])
        uc.reg_write(UC_X86_REG_ES, dta[1])
        return
    if ah == 0x2a:
        uc.reg_write(UC_X86_REG_CX, 2026)
        uc.reg_write(UC_X86_REG_DX, 0x0712)
        uc.reg_write(UC_X86_REG_AX, 5)
        ret_ok()
        return
    if ah == 0x2c:
        uc.reg_write(UC_X86_REG_CX, DOS_TIME[0])
        uc.reg_write(UC_X86_REG_DX, DOS_TIME[1])
        ret_ok()
        return
    if ah == 0x19:
        ret_ok(2)
        return
    if ah == 0x0e:
        ret_ok()
        return
    if ah in (0x0d, 0x32, 0x33, 0x50, 0x51):
        if ah == 0x51:
            uc.reg_write(UC_X86_REG_BX, PSP_SEG)
        if ah == 0x33:
            uc.reg_write(UC_X86_REG_DX, 0)
        ret_ok()
        return
    if ah == 0x62:
        uc.reg_write(UC_X86_REG_BX, PSP_SEG)
        return
    if ah == 0x3b:
        if vfs.chdir(read_cstr(ds, dx)):
            ret_ok()
        else:
            ret_err(3)
        return
    if ah == 0x47:
        cwd = vfs.getcwd().encode('latin1')
        uc.mem_write((ds << 4) + si, cwd + b'\x00')
        ret_ok()
        return
    if ah in (0x01, 0x07, 0x08):
        ch = input_q[0] if input_q else 0x0d
        if input_q:
            del input_q[0]
        uc.reg_write(UC_X86_REG_AX, (uc.reg_read(UC_X86_REG_AX) & 0xff00) | ch)
        return
    if ah == 0x0a:
        uc.mem_write((ds << 4) + dx, b'\x01\r\r')
        return
    if ah == 0x0b:
        no_key[0] += 1
        ret_ok(0xff if no_key[0] > args.key_after else 0)
        if no_key[0] > args.key_after:
            no_key[0] = 0
        return
    if ah == 0x0c:
        uc.reg_write(UC_X86_REG_AX, (uc.reg_read(UC_X86_REG_AX) & 0xff00) | 0x0d)
        return
    if ah == 0x36:
        uc.reg_write(UC_X86_REG_AX, 4)
        uc.reg_write(UC_X86_REG_BX, 0xffff)
        uc.reg_write(UC_X86_REG_CX, 0x200)
        uc.reg_write(UC_X86_REG_DX, 0xffff)
        ret_ok()
        return
    if ah == 0x58:
        ret_ok(0)
        return
    if ah == 0x57:
        uc.reg_write(UC_X86_REG_CX, 0)
        uc.reg_write(UC_X86_REG_DX, 0x5a21)
        ret_ok()
        return
    if ah == 0x4e or ah == 0x4f:
        if ah == 0x4e:
            spec = read_cstr(ds, dx)
            dta_path = os.path.dirname(vfs.resolve(spec)) or vfs.resolve('.')
            pattern = os.path.basename(spec.replace('/', '\\')).upper()
            try:
                names = sorted(os.listdir(dta_path))
            except OSError:
                names = []
            matches = [n for n in names if fnmatch.fnmatchcase(n.upper(), pattern)]
            find_state[0] = matches
            find_state[1] = 0
            find_state[2] = dta_path
        if not find_state[0]:
            ret_err(18)
            return
        n = find_state[0][0]
        find_state[0].pop(0)
        full = os.path.join(find_state[2], n)
        try:
            st = os.stat(full)
            isdir = os.path.isdir(full)
        except OSError:
            isdir, st = False, None
        dseg, doff = dta[1], dta[0]
        entry = bytearray(0x2b)
        entry[0] = 0
        nm = n.upper().encode('latin1')[:11]
        entry[1:12] = nm.ljust(11, b' ')
        entry[0x0c] = 0
        entry[0x15] = 0x10 if isdir else 0x20
        entry[0x16:0x18] = struct.pack('<H', 0x1234)
        entry[0x18:0x1a] = struct.pack('<H', 0x5a21)
        entry[0x1a:0x1e] = struct.pack('<I', 0 if st is None or isdir else st.st_size)
        entry[0x1e:0x1e + len(n)] = n[:12].encode('latin1')
        uc.mem_write((dseg << 4) + doff, bytes(entry))
        ret_ok()
        return
    if ah == 0x56:
        old = read_cstr(ds, dx)
        new = read_cstr(es, di)
        po, pn = vfs.resolve(old), vfs.resolve(new)
        try:
            if vfs.inside(po) and vfs.inside(pn):
                os.replace(po, pn)
            ret_ok()
        except OSError:
            ret_err(5)
        return
    if ah == 0x4b:
        ret_err(8)
        return
    trace.append('INT21 UNHANDLED ah=%02x ax=%04x bx=%04x cx=%04x dx=%04x at=%04x:%04x'
                 % (ah, uc.reg_read(UC_X86_REG_AX), bx, cx, dx,
                    uc.reg_read(UC_X86_REG_CS), ip))
    stop('int21-unhandled-%02x' % ah)


find_state = [[], 0, '']


def push_and_jump(seg, off, ip):
    sp = uc.reg_read(UC_X86_REG_SP)
    ss = uc.reg_read(UC_X86_REG_SS)
    flags = get_flags()
    pushed = (flags & ~0x300) | 0x2
    for v in [pushed, uc.reg_read(UC_X86_REG_CS), ip]:
        sp = (sp - 2) & 0xffff
        uc.mem_write((ss << 4) + sp, struct.pack('<H', v))
    uc.reg_write(UC_X86_REG_SP, sp)
    set_flags(flags & ~0x300)
    uc.reg_write(UC_X86_REG_CS, seg)
    uc.reg_write(UC_X86_REG_IP, off)


def hook_int(uc, intno, user):
    global total_int
    total_int += 1
    ints[intno] = ints.get(intno, 0) + 1
    cs = uc.reg_read(UC_X86_REG_CS); ip = uc.reg_read(UC_X86_REG_IP)
    ax = uc.reg_read(UC_X86_REG_AX)
    off, seg = struct.unpack('<HH', uc.mem_read(intno * 4, 4))
    is_stub = (seg == STUB_SEG and off == 0)
    if args.trace_int and intno not in (1, 3) and len(last_int21) < args.max_int:
        last_int21.append('INT%02x ax=%04x bx=%04x cx=%04x dx=%04x ds=%04x es=%04x vec=%04x:%04x at=%04x:%04x'
                          % (intno, ax, uc.reg_read(UC_X86_REG_BX), uc.reg_read(UC_X86_REG_CX),
                             uc.reg_read(UC_X86_REG_DX), uc.reg_read(UC_X86_REG_DS),
                             uc.reg_read(UC_X86_REG_ES), seg, off, cs, ip))
    if is_stub:
        if intno == 0x21:
            do_int21((ax >> 8) & 0xff, ax & 0xff,
                     uc.reg_read(UC_X86_REG_BX), uc.reg_read(UC_X86_REG_CX),
                     uc.reg_read(UC_X86_REG_DX), uc.reg_read(UC_X86_REG_DS),
                     uc.reg_read(UC_X86_REG_ES),
                     uc.reg_read(UC_X86_REG_SI), uc.reg_read(UC_X86_REG_DI), ip)
            return
        if intno == 0x20:
            stop('int20'); return
        if intno == 0x10:
            ah = (ax >> 8) & 0xff
            if ah == 0x03:
                uc.reg_write(UC_X86_REG_CX, 0); uc.reg_write(UC_X86_REG_DX, 0)
            elif ah == 0x0f:
                uc.reg_write(UC_X86_REG_AX, 0x5003)
            else:
                uc.reg_write(UC_X86_REG_AX, 0)
            return
        if intno == 0x11:
            uc.reg_write(UC_X86_REG_AX, 0x0021); return
        if intno == 0x12:
            uc.reg_write(UC_X86_REG_AX, 640); return
        if intno == 0x16:
            ah = (ax >> 8) & 0xff
            if ah in (0x01, 0x02):
                no_key[0] += 1
                set_flags(get_flags() | 0x40)
                uc.reg_write(UC_X86_REG_AX, 0)
                if no_key[0] > args.key_after:
                    no_key[0] = 0
                    set_flags(get_flags() & ~0x40)
                    uc.reg_write(UC_X86_REG_AX, 0x1c0d)
            else:
                uc.reg_write(UC_X86_REG_AX, 0x1c0d)
            return
        if intno == 0x1a:
            uc.reg_write(UC_X86_REG_CX, 0); uc.reg_write(UC_X86_REG_DX, 0x1234)
            uc.reg_write(UC_X86_REG_AX, 0); return
        if intno == 0x33:
            uc.reg_write(UC_X86_REG_AX, 0); uc.reg_write(UC_X86_REG_BX, 0); return
        if intno == 0x2f:
            uc.reg_write(UC_X86_REG_AX, 0); return
        if intno == 0x67:
            ah = (ax >> 8) & 0xff
            uc.reg_write(UC_X86_REG_AX, (ah << 8) | 0x84); return
        if intno == 0x15:
            set_cf(True); uc.reg_write(UC_X86_REG_AX, (ax & 0xff00) | 0x86); return
        if intno in (0x03, 0x01, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e,
                     0x0f, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f, 0x23, 0x24, 0x28):
            return
        trace.append('INT %02x unhandled at %04x:%04x' % (intno, cs, ip))
        stop('int-%02x' % intno)
        return
    push_and_jump(seg, off, ip)


blocks = {}
callers = {}
callers_addr = int(args.callers, 16) if args.callers else None
trap_done = [False]
trap_addr, trap_count = None, 0
if args.trap:
    a, c = args.trap.split(':')
    trap_addr, trap_count = int(a, 16), int(c, 16)


def hook_block(uc, addr, size, user):
    blocks[addr] = blocks.get(addr, 0) + 1
    if trap_addr is not None and not trap_done[0] and addr == trap_addr and blocks[addr] >= trap_count:
        trap_done[0] = True
        print('TRAP hit at %04x:%04x' % (uc.reg_read(UC_X86_REG_CS), uc.reg_read(UC_X86_REG_IP)))
        ss = uc.reg_read(UC_X86_REG_SS); sp = uc.reg_read(UC_X86_REG_SP)
        ds = uc.reg_read(UC_X86_REG_DS)
        words = struct.unpack('<16H', uc.mem_read((ss << 4) + sp, 32))
        print('SS:SP=%04x:%04x DS=%04x stack=%s' % (ss, sp, ds, ' '.join('%04x' % w for w in words)))
        if args.poke:
            pa, pv = args.poke.split(':')
            uc.mem_write(int(pa, 16), bytes([int(pv, 16)]))
            print('POKE ok', pa, pv)
        if args.patch:
            pa, ph = args.patch.split(':')
            uc.mem_write(int(pa, 16), bytes.fromhex(ph))
            print('PATCH ok', pa, ph)
        if not args.trap_keep:
            stop('trap')


if args.trap or args.blocks:
    uc.hook_add(UC_HOOK_BLOCK, hook_block)


def hook_code(uc, addr, size, user):
    global seen_payload
    if callers_addr is not None and addr == callers_addr:
        ss = uc.reg_read(UC_X86_REG_SS); sp = uc.reg_read(UC_X86_REG_SP)
        ret = struct.unpack('<H', uc.mem_read((ss << 4) + sp, 2))[0]
        seg = struct.unpack('<H', uc.mem_read((ss << 4) + sp + 2, 2))[0]
        callers[(seg, ret)] = callers.get((seg, ret), 0) + 1
    if stop_addr is not None and addr == stop_addr:
        stop('stop-addr')
        return
    if addr == 0x10000 and not seen_payload:
        seen_payload = True
        trace.append('PAYLOAD_EXEC t=%.2fs ints=%d' % (time.time() - started, total_int))


token_log = []
if args.token_log:
    def hook_token(uc, addr, size, user):
        if len(token_log) >= args.token_max:
            return
        tok = uc.reg_read(UC_X86_REG_AX) & 0xff
        if args.only_token >= 0 and tok != args.only_token:
            return
        ds = uc.reg_read(UC_X86_REG_DS)
        try:
            base = struct.unpack('<I', uc.mem_read((ds << 4) + 0x6ba, 4))[0]
            off = struct.unpack('<H', uc.mem_read((ds << 4) + 0x6c0, 2))[0]
        except Exception:
            return
        pos = base + off
        if args.token_window:
            ws, wl = (int(x, 16) for x in args.token_window.split(':'))
            if not (ws <= pos < ws + wl):
                return
        token_log.append((pos, tok, addr))
    def hook_sub(uc, addr, size, user):
        if len(token_log) >= args.token_max:
            return
        ax = uc.reg_read(UC_X86_REG_AX)
        ds = uc.reg_read(UC_X86_REG_DS)
        try:
            base = struct.unpack('<I', uc.mem_read((ds << 4) + 0x6ba, 4))[0]
            off = struct.unpack('<H', uc.mem_read((ds << 4) + 0x6c0, 2))[0]
        except Exception:
            return
        token_log.append((base + off, 0x1000 + ax, addr))
    uc.hook_add(UC_HOOK_CODE, hook_token, begin=0x13b7a, end=0x13b7a)
    if args.only_token < 0:
        uc.hook_add(UC_HOOK_CODE, hook_sub, begin=0x1385e, end=0x1385e)

uc.hook_add(UC_HOOK_INTR, hook_int)
if stop_addr is not None or callers_addr is not None:
    uc.hook_add(UC_HOOK_CODE, hook_code, begin=0, end=0xfffff)

if args.watchw:
    wa = int(args.watchw, 16)
    def hook_write(uc, access, address, size, value, user):
        trace.append('WRITE %05x = %04x at %04x:%04x' % (address, value,
                     uc.reg_read(UC_X86_REG_CS), uc.reg_read(UC_X86_REG_IP)))
    uc.hook_add(UC_HOOK_MEM_WRITE, hook_write, begin=wa, end=wa)

if args.watch:
    wa, wl = args.watch.split(':')
    wstart, wlen = int(wa, 16), int(wl, 16)
    seen = set()
    def hook_read(uc, access, address, size, value, user):
        cs = uc.reg_read(UC_X86_REG_CS); ip = uc.reg_read(UC_X86_REG_IP)
        if (cs, ip) not in seen and len(seen) < 300:
            seen.add((cs, ip))
            trace.append('READ at %04x:%04x lin=%05x' % (cs, ip, address))
    uc.hook_add(UC_HOOK_MEM_READ, hook_read, begin=wstart, end=wstart + wlen - 1)


def dump_mem():
    os.makedirs(args.dump, exist_ok=True)
    open(os.path.join(args.dump, 'mem_full.bin'), 'wb').write(bytes(uc.mem_read(0, 0x100000)))
    open(os.path.join(args.dump, 'prog_64k.bin'), 'wb').write(bytes(uc.mem_read(0x10000, 0x10000)))
    open(os.path.join(args.dump, 'ivt.bin'), 'wb').write(bytes(uc.mem_read(0, 0x400)))
    open(os.path.join(args.dump, 'psp.bin'), 'wb').write(bytes(uc.mem_read(psp, 0x100)))


try:
    uc.emu_start((LOAD_SEG + f[11]) * 16 + f[10], 0,
                 timeout=int(args.seconds * 1e6), count=args.count)
except Exception as e:
    import traceback; traceback.print_exc()
    trace.append('EXC %s' % e)

cs = uc.reg_read(UC_X86_REG_CS); ip = uc.reg_read(UC_X86_REG_IP)
print('STOP:', stop_reason)
print('cs:ip = %04x:%04x' % (cs, ip))
print('ints =', {hex(k): v for k, v in sorted(ints.items())})
print('time = %.2fs' % (time.time() - started))
print('OUTPUT:', repr(''.join(out)[:12000]))
print('TRACE:')
for t in trace:
    print(' ', t)
if last_int21:
    print('INT TRACE:')
    for t in last_int21[:400]:
        print(' ', t)
if callers:
    print('CALLERS:')
    for (seg, off), n in sorted(callers.items(), key=lambda kv: -kv[1])[:20]:
        print('  %04x:%04x %d' % (seg, off, n))
print('hot blocks:', sorted(blocks.items(), key=lambda kv: -kv[1])[:200])
dump_mem()
if args.token_log:
    with open(args.token_log, 'w') as fh:
        for pos, tok, addr in token_log:
            fh.write('%06x\t%04x\t%04x\n' % (pos, tok, addr))
    print('token log:', args.token_log, len(token_log))
print('dumped to', args.dump)
