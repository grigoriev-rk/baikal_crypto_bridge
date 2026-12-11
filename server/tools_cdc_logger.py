#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_cdc_logger.py — непрерывный лог USB CDC платы (Win32, как tools_telem).
Всё с метками времени в term_live.log. Стоп: live70_cmd.txt == 'stoplog'.
"""
import ctypes
from ctypes import wintypes
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "term_live.log")
CMD = os.path.join(HERE, "live70_cmd.txt")


class DCB(ctypes.Structure):
    _fields_ = [('DCBlength', wintypes.DWORD), ('BaudRate', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('wReserved', wintypes.WORD),
                ('XonLim', wintypes.WORD), ('XoffLim', wintypes.WORD),
                ('ByteSize', ctypes.c_byte), ('Parity', ctypes.c_byte),
                ('StopBits', ctypes.c_byte), ('XonChar', ctypes.c_char),
                ('XoffChar', ctypes.c_char), ('ErrorChar', ctypes.c_char),
                ('EofChar', ctypes.c_char), ('EvtChar', ctypes.c_char),
                ('wReserved1', wintypes.DWORD)]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


def try_port(port):
    path = chr(92) * 2 + '.' + chr(92) + port     # \\.\COMx без эскейп-граблей
    hh = ctypes.windll.kernel32.CreateFileW(
        path, 0x80000000, 0, None, 3, 0, None)
    if hh == -1:
        return None
    dcb = DCB()
    dcb.DCBlength = ctypes.sizeof(DCB)
    ctypes.windll.kernel32.GetCommState(hh, ctypes.byref(dcb))
    dcb.BaudRate = 115200
    dcb.ByteSize = 8
    dcb.Parity = 0
    dcb.StopBits = 0
    dcb.flags = 1
    ctypes.windll.kernel32.SetCommState(hh, ctypes.byref(dcb))
    ctypes.windll.kernel32.SetCommTimeouts(
        hh, ctypes.byref(COMMTIMEOUTS(50, 0, 500, 0, 500)))
    ctypes.windll.kernel32.EscapeCommFunction(hh, 3)  # DTR
    ctypes.windll.kernel32.EscapeCommFunction(hh, 5)  # RTS
    return hh


def open_any():
    for p in range(3, 13):
        hh = try_port('COM%d' % p)
        if hh is not None:
            buf = ctypes.create_string_buffer(8192)
            r = wintypes.DWORD()
            got = 0
            t0 = time.time()
            while time.time() - t0 < 3.0:
                ctypes.windll.kernel32.ReadFile(
                    hh, buf, 8192, ctypes.byref(r), None)
                got += r.value
            if got > 0:
                return hh, 'COM%d' % p
            ctypes.windll.kernel32.CloseHandle(hh)
    return None, None


def stop_requested():
    try:
        if os.path.exists(CMD):
            with open(CMD, encoding="ascii", errors="ignore") as f:
                return f.read().strip() == "stoplog"
    except Exception:
        pass
    return False


def main():
    f = open(OUT, "a", encoding="utf-8", errors="replace")
    f.write("\n=== logger start %s ===\n" % time.strftime("%H:%M:%S"))
    f.flush()
    buf = ctypes.create_string_buffer(8192)
    r = wintypes.DWORD()
    h, name = None, None
    idle = 0
    REOPEN_AFTER = 40       # отсчётов по 0.5 c == 20 c тишины -> переподключение
    while not stop_requested():
        if h is None:
            h, name = open_any()
            if h is None:
                f.write("[%s] нет CDC, повтор\n" % time.strftime("%H:%M:%S"))
                f.flush()
                time.sleep(5)
                continue
            f.write("[%s] PORT %s\n" % (time.strftime("%H:%M:%S"), name))
            f.flush()
            idle = 0
        ctypes.windll.kernel32.ReadFile(h, buf, 8192, ctypes.byref(r), None)
        if r.value:
            f.write("[%s] %s" % (time.strftime("%H:%M:%S"),
                                 buf.raw[:r.value].decode("utf-8",
                                                          errors="replace")))
            f.flush()
            idle = 0
        else:
            idle += 1
            if idle % 10 == 0:      # точка раз в ~5 с тишины
                f.write("[%s] .\n" % time.strftime("%H:%M:%S"))
                f.flush()
            if idle >= REOPEN_AFTER:
                # № 75: 20 c тишины — плата ушла в DFU/перепрошилась/порт
                # пропал. Раньше логгер навсегда повисал на мёртвом хэндле и
                # после каждой прошивки его приходилось перезапускать руками.
                # Теперь: закрыть хэндл и искать порт заново (CDC после
                # перепрошивки перечисляется, обычно тем же COM-номером).
                f.write("[%s] тишина >20 c, переподключение CDC\n"
                        % time.strftime("%H:%M:%S"))
                f.flush()
                ctypes.windll.kernel32.CloseHandle(h)
                h, name = None, None
    f.write("=== logger stop ===\n")
    f.flush()
    if h is not None:
        ctypes.windll.kernel32.CloseHandle(h)


if __name__ == "__main__":
    main()
