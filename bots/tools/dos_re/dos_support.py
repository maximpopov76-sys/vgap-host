#!/usr/bin/env python3
"""Small DOS runtime helpers shared by the DOS-RE tools.

* :func:`parse_dos_time` converts a wall-clock string into the CX/DX register
  pair returned by INT 21h AH=2Ch (The Q seeds its PRNG with exactly these
  registers, so the pair is also the ``RandSeed`` bytes).
* :func:`build_environment` lays out an environment block the way DOS passes
  it to a child process: NUL-separated ``NAME=VALUE`` strings, a final NUL,
  then a word count and the ASCIIZ program path.  Borland's ``ParamStr(0)``
  reads that trailing path; without it Q computes an empty program name and
  never finds ``Q.REG`` next to ``Q.EXE``.
"""

import struct

__all__ = ['parse_dos_time', 'dos_time_regs', 'build_environment']


def parse_dos_time(text):
    """Parse ``HH:MM:SS[.hh]`` (or plain seconds since midnight) -> (h, m, s, hh)."""
    text = str(text).strip()
    if not text:
        raise ValueError('empty DOS time')
    if ':' in text:
        parts = text.split(':')
        if len(parts) not in (2, 3):
            raise ValueError('expected HH:MM[:SS[.hh]], got %r' % text)
        hour, minute = int(parts[0]), int(parts[1])
        sec = 0
        hundredths = 0
        if len(parts) == 3:
            sec_text = parts[2]
            if '.' in sec_text:
                sec_text, frac = sec_text.split('.', 1)
                if len(frac) > 2 or not frac.isdigit():
                    raise ValueError('hundredths must be 0..99, got %r' % parts[2])
                hundredths = int(frac.ljust(2, '0'))
            sec = int(sec_text)
    else:
        total = float(text)
        if total < 0 or total >= 86400:
            raise ValueError('seconds since midnight out of range: %r' % text)
        whole = int(total)
        hundredths = int(round((total - whole) * 100)) % 100
        hour, rem = divmod(whole, 3600)
        minute, sec = divmod(rem, 60)
    if not 0 <= hour <= 23:
        raise ValueError('hour out of range: %d' % hour)
    if not 0 <= minute <= 59:
        raise ValueError('minute out of range: %d' % minute)
    if not 0 <= sec <= 59:
        raise ValueError('second out of range: %d' % sec)
    return hour, minute, sec, hundredths


def dos_time_regs(text):
    """CX/DX as returned by INT 21h AH=2Ch for ``text`` (CX=hour:minute, DX=sec:hh)."""
    hour, minute, sec, hundredths = parse_dos_time(text)
    return (hour << 8) | minute, (sec << 8) | hundredths


def build_environment(variables, program):
    """Return a DOS environment block for ``variables`` and ``program``.

    ``variables`` is an iterable of ``NAME=VALUE`` strings, ``program`` the
    DOS path of the executable (e.g. ``Q.EXE``).  The trailing word is the
    length of the program path including its terminating NUL.
    """
    body = b'\x00'.join(v.encode('latin1') for v in variables)
    if body:
        body += b'\x00'
    prog = program.encode('latin1')
    return body + b'\x00' + struct.pack('<H', len(prog) + 1) + prog + b'\x00'
