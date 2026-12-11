#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_sync_measure.py — СИНХРОННЫЙ замер всех звеньев тракта за 10 с
(«эталонатор» из diagnosis_loss_investigation.md).

Звенья: pacer.tx -> [плата ETH1: RX -> TX] -> emu.rx -> emu.tx -> GS.dec
        -> GS.fwd -> RX.received.
Телеметрия платы читается из COM тем же процессом в том же окне —
дельты всех счётчиков строго одновременны.

Порт COM: env BAIKAL_TELEM_PORT (например "COM9" или "\\\\.\\COM7"),
по умолчанию COM7. Если плата недоступна — замер идёт без board-звеньев
(pacer -> приёмник), в отчёте печатается предупреждение.
"""
import ctypes
import json
import os
import re
import sys
import time
import urllib.request
from ctypes import wintypes

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

COM = os.environ.get("BAIKAL_TELEM_PORT", "COM7")
if not COM.startswith("\\\\.\\"):        # \\.\COM7 — формат Win32-устройства
    COM = "\\\\.\\" + COM
WINDOW = 10.0


class DCB(ctypes.Structure):
    _fields_ = [('DCBlength', wintypes.DWORD), ('BaudRate', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('wReserved', wintypes.WORD),
                ('XonLim', wintypes.WORD), ('XoffLim', wintypes.WORD),
                ('ByteSize', ctypes.c_byte), ('Parity', ctypes.c_byte),
                ('StopBits', ctypes.c_byte), ('XonChar', ctypes.c_char),
                ('XoffChar', ctypes.c_char), ('EofChar', ctypes.c_char),
                ('EvtChar', ctypes.c_char), ('wReserved1', wintypes.WORD)]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


def http_json(u):
    return json.loads(urllib.request.urlopen(u, timeout=5).read().decode())


def parse_telem(text):
    m = re.search(r"RX:(\d+) \((\d+) B\) -> TX:(\d+) \((\d+) B\) Drop:(\d+)", text)
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


def main():
    h = ctypes.windll.kernel32.CreateFileW(COM, 0x80000000, 0, None, 3, 0, None)
    have_board = (h != -1 and h != 0xFFFFFFFFFFFFFFFF)
    if have_board:
        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        ctypes.windll.kernel32.GetCommState(h, ctypes.byref(dcb))
        dcb.BaudRate, dcb.ByteSize, dcb.Parity, dcb.StopBits, dcb.flags = \
            115200, 8, 0, 0, 1
        ctypes.windll.kernel32.SetCommState(h, ctypes.byref(dcb))
        ctypes.windll.kernel32.SetCommTimeouts(
            h, ctypes.byref(COMMTIMEOUTS(50, 0, 500, 0, 500)))
        ctypes.windll.kernel32.EscapeCommFunction(h, 3)
        ctypes.windll.kernel32.EscapeCommFunction(h, 5)
    else:
        print("[!] Плата недоступна (%s): замер без board-звеньев "
              "(pacer -> приёмник)" % COM)

    buf = ctypes.create_string_buffer(8192)
    r = wintypes.DWORD()
    partial = ""
    last_tel = None

    def read_until_line(timeout_s):
        """Читает COM, пока не придёт новая строка телеметрии. -> текст или None."""
        nonlocal partial
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            ctypes.windll.kernel32.ReadFile(h, buf, 8192, ctypes.byref(r), None)
            if r.value:
                partial += buf.raw[:r.value].decode("latin1", errors="replace")
                while "\n" in partial:
                    line, partial = partial.split("\n", 1)
                    line = line.replace("\r", "").strip()
                    if "RX:" in line:
                        return line
            else:
                time.sleep(0.005)
        return None

    if have_board:
        if read_until_line(5.0) is None:
            print("FAIL: телеметрия не пошла")
            ctypes.windll.kernel32.CloseHandle(h)
            return 1

    # aggregation: N интервалов между строками телеметрии (~2 c каждый)
    N = 8
    agg = {"board_rx": 0, "board_rxb": 0, "board_tx": 0, "board_txb": 0,
           "board_drop": 0, "ptx": 0, "pdrop": 0, "erx": 0, "etx": 0,
           "gdec": 0, "gfwd": 0, "rrx": 0}
    prev_tel = None
    prev_snap = None
    intervals = 0
    t_start = time.time()
    while intervals < N:
        tel = None
        if have_board:
            line = read_until_line(5.0)
            if line is None:
                break
            tel = parse_telem(line)
            if tel is None:
                continue
        else:
            time.sleep(1.0)   # без платы: равные 1-с интервалы снапшотов
        snap = {"pacer": http_json("http://127.0.0.1:8085/api/stats")["pacer"],
                "emu": http_json("http://127.0.0.1:8086/api/stats"),
                "gs": http_json("http://127.0.0.1:8081/api/state")["gs"],
                "rx": http_json("http://127.0.0.1:8082/api/stats")}
        if prev_snap is not None:
            if tel is not None:
                agg["board_rx"] += tel[0] - prev_tel[0]
                agg["board_rxb"] += tel[1] - prev_tel[1]
                agg["board_tx"] += tel[2] - prev_tel[2]
                agg["board_txb"] += tel[3] - prev_tel[3]
                agg["board_drop"] += tel[4] - prev_tel[4]
            agg["ptx"] += snap["pacer"]["tx"] - prev_snap["pacer"]["tx"]
            agg["pdrop"] += snap["pacer"]["drop"] - prev_snap["pacer"]["drop"]
            agg["erx"] += snap["emu"]["rx"] - prev_snap["emu"]["rx"]
            agg["etx"] += snap["emu"]["tx"] - prev_snap["emu"]["tx"]
            agg["gdec"] += snap["gs"]["crypto"]["dec_ok"] - \
                prev_snap["gs"]["crypto"]["dec_ok"]
            agg["gfwd"] += snap["gs"]["fwd_total"] - prev_snap["gs"]["fwd_total"]
            agg["rrx"] += snap["rx"]["received_total"] - \
                prev_snap["rx"]["received_total"]
            intervals += 1        # № 64: и без платы тоже — был вечный цикл
        prev_tel, prev_snap = tel, snap
    dur = time.time() - t_start
    if have_board:
        ctypes.windll.kernel32.CloseHandle(h)

    print("интервалов: %d, суммарное окно %.1f с%s" %
          (intervals, dur,
           "" if have_board else " [без платы: board-звенья пропущены]"))
    a = agg
    if have_board:
        print("BOARD: rx %+d (%+d B) tx %+d (%+d B) drop %+d" % (
            a["board_rx"], a["board_rxb"], a["board_tx"], a["board_txb"],
            a["board_drop"]))
    print("PACER: tx %+d drop %+d | EMU: rx %+d tx %+d | GS: dec %+d fwd %+d | RX: %+d" % (
        a["ptx"], a["pdrop"], a["erx"], a["etx"], a["gdec"], a["gfwd"], a["rrx"]))
    if have_board and a["ptx"]:
        print("leg1 pacer->board: %+d (%+.2f%%)" % (
            a["board_rx"] - a["ptx"], 100.0 * (a["board_rx"] - a["ptx"]) / a["ptx"]))
    if have_board and a["board_tx"]:
        print("leg2 board->emu:   %+d (%+.2f%%)" % (
            a["erx"] - a["board_tx"], 100.0 * (a["erx"] - a["board_tx"]) / a["board_tx"]))
    if a["etx"]:
        print("leg3 emu->GS:     %+d (%+.2f%%)" % (
            a["gdec"] - a["etx"], 100.0 * (a["gdec"] - a["etx"]) / a["etx"]))
    if a["gfwd"]:
        print("leg4 GS->RX:      %+d (%+.2f%%)" % (
            a["rrx"] - a["gfwd"], 100.0 * (a["rrx"] - a["gfwd"]) / a["gfwd"]))
    if not have_board and a["ptx"]:
        # сквозной: источник -> приёмник (плата в разрыве, но её счётчиков нет)
        print("overall pacer->RX: %+d (%+.2f%%)" % (
            a["rrx"] - a["ptx"], 100.0 * (a["rrx"] - a["ptx"]) / a["ptx"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
