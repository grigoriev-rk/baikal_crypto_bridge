#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools_pacer_verify.py — контроль фикса № 43: два среза пейсера + приёмник.
Запуск: python tools_pacer_verify.py [интервал_с]  (по умолчанию 30)."""
import json
import sys
import time
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DT = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0


def get(url):
    return json.loads(urllib.request.urlopen(url, timeout=4).read())


p1 = get("http://127.0.0.1:8085/api/stats")["pacer"]
t = time.time()
time.sleep(DT)
p2 = get("http://127.0.0.1:8085/api/stats")["pacer"]
dt = time.time() - t
rx, tx, dr = p2["rx"] - p1["rx"], p2["tx"] - p1["tx"], p2["drop"] - p1["drop"]
print("SNAP1:", p1)
print("SNAP2:", p2)
print("delta: rx=%d tx=%d drop=%d err=%d" % (rx, tx, dr, p2["err"] - p1["err"]))
print("tx_rate = %.1f dat/s | tx_bytes = %.0f kbps (muxrate 1600)" %
      (tx / dt, (p2["tx_bytes"] - p1["tx_bytes"]) * 8 / dt / 1000))
print("pacer drop total: %d из rx %d (%.2f%%)" %
      (p2["drop"], p2["rx"], 100.0 * p2["drop"] / max(1, p2["rx"])))
try:
    r = get("http://127.0.0.1:8082/api/stats")
    print("RX: window=%.2f%% (lost %d, dup %d) | cum=%.2f%%" %
          (r.get("window_delivery_pct", -1), r.get("window_lost", -1),
           r.get("dup_total", -1), r.get("loss_pct", -1)))
except Exception as e:
    print("RX: err", e)
