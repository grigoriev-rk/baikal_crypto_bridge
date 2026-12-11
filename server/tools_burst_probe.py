#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_burst_probe.py — решающий тест ПЛАТЫ со стороны ИСТОЧНИКА.

ЗАПУСКАТЬ НА НОУТБУКЕ, трансляцию streamgui — ОСТАНОВИТЬ (иначе пейсер
капает в тот же Socket 0 платы и портит замер)!

Как работает: шлём с ноутбука датаграммы 1316 Б на ETH1 (10.50.1.10:5006).
Плата запоминает отправителя (reverse plane) и ВОЗВРАЩАЕТ каждую датаграмму
на наш адрес:порт. Считаем вернувшиеся уникальные seq -> % доставки.

Матрица:
  * ровные 60 / 100 / 152 дат/с (8 с каждая);
  * «пачечный» профиль пейсера: 6 датаграмм подряд каждые 40 мс (=150/с).

Интерпретация:
  * 60/с = 100%, 152/с = ~50%  -> у чипа порог по темпу приёма (копаем W5500);
  * ровные все 100%, пачки ~50% -> виноват БАКЕТ-профиль (пачка 6 не лезет);
  * всё ~50% уже на 60/с        -> потери не темпозависимы (FCS/PHY/кабель).
"""
import socket
import struct
import sys
import time
import json
import urllib.request
from collections import deque

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BOARD = ("10.50.1.10", 5006)
LOCAL_PORT = 60000
PAY_BASE = b"BPRB"          # маркер + seq u32 BE
FILL = bytes(1316 - 8)
DUR = 8.0
TAIL = 2.0

# 0. трансляция должна быть остановлена: иначе её пейсер перехватывает
#    «адрес последнего отправителя» на плате, и возвраты уходят ему, не нам
try:
    sg = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:8085/api/stats", timeout=3).read())
    if sg.get("running"):
        print("ОСТАНОВИ трансляцию в streamgui (кнопка Стоп) и перезапусти пробник!")
        sys.exit(2)
    print("streamgui остановлена - OK", flush=True)
except SystemExit:
    raise
except Exception:
    print("streamgui не запущена - OK", flush=True)

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
sock.bind(("0.0.0.0", LOCAL_PORT))
sock.setblocking(False)

seq = 0


def drain_back(seen, seconds, raw):
    """Читает возвраты; raw — счётчик ВСЕХ датаграмм от платы (любой формат)."""
    t_end = time.perf_counter() + seconds
    while time.perf_counter() < t_end:
        try:
            data, addr = sock.recvfrom(65536)
        except BlockingIOError:
            time.sleep(0.001)
            continue
        except OSError:
            continue
        if addr[0] == BOARD[0]:
            raw[0] += 1
        if data[:4] == PAY_BASE and len(data) == 1316:
            s = struct.unpack(">I", data[4:8])[0]
            seen.add(s)


def run_pass(label, pacer):
    global seq
    try:
        while True:
            sock.recvfrom(65536)
    except (BlockingIOError, OSError):
        pass
    seen = set()
    raw = [0]
    sent = 0
    t0 = time.perf_counter()
    next_t = t0
    burst_left = 0
    while time.perf_counter() - t0 < DUR:
        now = time.perf_counter()
        if pacer == "burst":
            if burst_left > 0:
                sock.sendto(struct.pack(">4sI", PAY_BASE, seq) + FILL, BOARD)
                seq += 1
                sent += 1
                burst_left -= 1
            elif now >= next_t:
                burst_left = 6
                next_t += 0.040
            else:
                time.sleep(min(next_t - now, 0.002))
        else:
            if now >= next_t:
                sock.sendto(struct.pack(">4sI", PAY_BASE, seq) + FILL, BOARD)
                seq += 1
                sent += 1
                next_t += 1.0 / pacer
            else:
                time.sleep(min(next_t - now, 0.002))
        drain_back(seen, 0, raw)
    drain_back(seen, TAIL, raw)
    pct = 100.0 * len(seen) / sent if sent else 0
    print("%-24s sent=%4d, вернулось=%4d (%5.1f%%), сырых от платы=%d" %
          (label, sent, len(seen), pct, raw[0]), flush=True)
    if len(seen) == 0 and raw[0] == 0:
        print("  -> возвратов нет ВООБЩЕ: брандмауэр ноутбука или трансляция",
              "работает. Правило (админ):", flush=True)
        print("     netsh advfirewall firewall add rule name=\"Baikal probe\"",
              "dir=in action=allow protocol=UDP localport=60000",
              "remoteip=10.50.0.0/16", flush=True)


print("=" * 60, flush=True)
print("ПРОБА ПЛАТЫ (обратный тракт): ноутбук -> ETH1 -> возврат", flush=True)
print("=" * 60, flush=True)
run_pass("ровно 60 дат/с", 60)
run_pass("ровно 76 дат/с", 76)
run_pass("ровно 100 дат/с", 100)
run_pass("ровно 152 дат/с (эталон)", 152)
run_pass("пачки 6 дат / 40 мс", "burst")
print("=" * 60, flush=True)
print("0% на всех -> возвратный путь (см. подсказку выше).", flush=True)
print("60=100%, 152~50% -> порог темпа приёма у чипа (копаем W5500).", flush=True)
print("все 100% -> плата исправна на этих профилях.", flush=True)
