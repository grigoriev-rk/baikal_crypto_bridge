#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_rxprofile.py — 12-с захват профиля прибытия на :5006 (приёмник должен
быть остановлен: порт освобождаем). Диагностика № 41-плата:
  * темп (дат/с) и битрейт;
  * гистограмма пачек (межприходной интервал < 3 мс = одна пачка);
  * размеры датаграмм.
Пачки > 8 датаграмм на входе ПК означают, что поток от платы идёт глотками ->
на ноутбуке трансляция БЕЗ пейсера (старый код/старый экземпляр streamgui).
Ровный темп ~76 дат/с = плата отдаёт только половину (потери до ETH2 TX).
"""
import socket
import sys
import time
from collections import Counter

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DUR = 12.0
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
s.bind(("0.0.0.0", 5006))
s.settimeout(1.0)

t0 = time.time()
arr = []
while time.time() - t0 < DUR:
    try:
        data, addr = s.recvfrom(65536)
    except socket.timeout:
        continue
    arr.append((time.perf_counter(), len(data), addr[0]))
s.close()

if len(arr) < 30:
    print("MALO: %d датаграмм за %.0f с" % (len(arr), DUR))
    sys.exit(1)

# измерительное окно: пропускаем 1.5 с разгона
t_first = arr[0][0]
win = [a for a in arr if t_first + 1.5 <= a[0] <= t_first + DUR - 0.5]
dur = win[-1][0] - win[0][0]
rate = (len(win) - 1) / dur if dur > 0 else 0
kbps = sum(n for _, n, _ in win) * 8 / dur / 1000 if dur > 0 else 0

bursts, cur = [], 1
for i in range(1, len(win)):
    if (win[i][0] - win[i - 1][0]) * 1000.0 < 3.0:
        cur += 1
    else:
        bursts.append(cur)
        cur = 1
bursts.append(cur)
bh = Counter(bursts)
sizes = Counter(n for _, n, _ in win)
srcs = Counter(a for _, _, a in win)

print("датаграмм: %d (окно %.1f с)" % (len(win), dur))
print("темп: %.0f дат/с, битрейт: %.0f кбит/с" % (rate, kbps))
print("пачки (интервал<3мс): max=%d, гистограмма=%s" %
      (max(bursts), dict(sorted(bh.items()))))
print("размеры:", dict(sizes.most_common(6)))
print("источники:", dict(srcs))
verdict = ("GLOTKI: поток идёт глотками >8 — пейсер на ноутбуке НЕ работает"
           if max(bursts) > 8 else
           "ROVNO: поток ровный (<=8) — потери НЕ из-за глотков источника")
print("VERDICT:", verdict)
