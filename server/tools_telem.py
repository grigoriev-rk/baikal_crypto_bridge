#!/usr/bin/env python3
"""Перебор COM3..COM12, чтение найденного порта 12 с. Результат: term_log.txt."""
import ctypes
from ctypes import wintypes
import time
import sys

OUT = r"c:\Users\Grigoryev\Documents\baikal_project\server\term_log.txt"
lines = []


class DCB(ctypes.Structure):
    _fields_ = [('DCBlength', wintypes.DWORD), ('BaudRate', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('wReserved', wintypes.WORD),
                ('XonLim', wintypes.WORD), ('XoffLim', wintypes.WORD),
                ('ByteSize', ctypes.c_byte), ('Parity', ctypes.c_byte),
                ('StopBits', ctypes.c_byte), ('XonChar', ctypes.c_char),
                ('XoffChar', ctypes.c_char), ('ErrorChar', ctypes.c_char),
                ('EofChar', ctypes.c_char), ('EvtChar', ctypes.c_char),
                ('wReserved1', wintypes.WORD)]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


h = -1
used_port = None
for p in range(3, 13):
    port = 'COM%d' % p
    hh = ctypes.windll.kernel32.CreateFileW(
        '\\\\.\\' + port, 0x80000000, 0, None, 3, 0, None)
    if hh == -1:
        lines.append('skip %s (code %s)' % (port, ctypes.windll.kernel32.GetLastError()))
        continue
    # пробный сеанс: настраиваем и читаем 3 с (> периода телеметрии платы 2 с!)
    dcb = DCB()
    dcb.DCBlength = ctypes.sizeof(DCB)
    ctypes.windll.kernel32.GetCommState(hh, ctypes.byref(dcb))
    dcb.BaudRate = 115200
    dcb.ByteSize = 8
    dcb.Parity = 0
    dcb.StopBits = 0
    dcb.flags = 1
    ctypes.windll.kernel32.SetCommState(hh, ctypes.byref(dcb))
    ctypes.windll.kernel32.SetCommTimeouts(hh, ctypes.byref(COMMTIMEOUTS(50, 0, 500, 0, 500)))
    ctypes.windll.kernel32.EscapeCommFunction(hh, 3)  # DTR
    ctypes.windll.kernel32.EscapeCommFunction(hh, 5)  # RTS
    buf = ctypes.create_string_buffer(8192)
    r = wintypes.DWORD()
    got = 0
    t0 = time.time()
    while time.time() - t0 < 3.0:
        ctypes.windll.kernel32.ReadFile(hh, buf, 8192, ctypes.byref(r), None)
        got += r.value
    if got > 0:
        h = hh
        used_port = port
        lines.append('PORT %s: %d байт за 3 с -> читаем дальше' % (port, got))
        break
    lines.append('skip %s (открыт, но молчит %d байт)' % (port, got))
    ctypes.windll.kernel32.CloseHandle(hh)

if h == -1:
    lines.append('FAIL: ни один COM3..COM12 не открылся')
    open(OUT, 'w', encoding='utf-8').write('\n'.join(lines))
    raise SystemExit(1)

lines.append('PORT: ' + used_port)
dcb = DCB()
dcb.DCBlength = ctypes.sizeof(DCB)
ctypes.windll.kernel32.GetCommState(h, ctypes.byref(dcb))
dcb.BaudRate = 115200
dcb.ByteSize = 8
dcb.Parity = 0
dcb.StopBits = 0
dcb.flags = 1
ctypes.windll.kernel32.SetCommState(h, ctypes.byref(dcb))
ctypes.windll.kernel32.SetCommTimeouts(h, ctypes.byref(COMMTIMEOUTS(50, 0, 500, 0, 500)))
ctypes.windll.kernel32.EscapeCommFunction(h, 3)  # DTR
ctypes.windll.kernel32.EscapeCommFunction(h, 5)  # RTS

w = wintypes.DWORD()
ctypes.windll.kernel32.WriteFile(h, b'\r\nd\r\n', 4, ctypes.byref(w), None)
time.sleep(0.3)

buf = ctypes.create_string_buffer(8192)
r = wintypes.DWORD()
t0 = time.time()
while time.time() - t0 < 12:
    ctypes.windll.kernel32.ReadFile(h, buf, 8192, ctypes.byref(r), None)
    if r.value:
        lines.append(buf.raw[:r.value].decode('latin1', errors='replace').replace('\r', ''))
ctypes.windll.kernel32.CloseHandle(h)
with open(OUT, 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines) + '\n')

