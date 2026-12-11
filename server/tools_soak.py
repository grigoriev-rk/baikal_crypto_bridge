#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_soak.py — soak-тест тракта на закольцованном стенде (№ 41).

Каждые 30 с в течение BAIKAL_SOAK_MIN минут (по умолчанию 30):
  * /api/stats приёмника: rx_bytes, окно доставки, total lost;
  * ping 10.50.1.10: живость платы (2 провала подряд = зависание, как в № 34).
Отчёт: server/soak_report.txt (CSV + итоговая сводка + VERDICT).
Запуск из server/: python tools_soak.py  (или soak_run.bat)
"""
import json
import subprocess
import sys
import time
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

STATS = "http://127.0.0.1:8082/api/stats"
BOARD = "10.50.1.10"
PERIOD_S = 30
DURATION_MIN = float(__import__("os").environ.get("BAIKAL_SOAK_MIN", "30"))
OUT = __import__("os").path.join(__import__("os").path.dirname(
    __import__("os").path.abspath(__file__)), "soak_report.txt")


def get_stats():
    try:
        with urllib.request.urlopen(STATS, timeout=3) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {"error": str(e)}


def ping_board():
    try:
        r = subprocess.run(["ping", "-n", "1", "-w", "800", BOARD],
                           capture_output=True, timeout=5)
        out = r.stdout.decode("cp866", errors="replace")
        return ("TTL=" in out) or ("ttl=" in out)
    except Exception:
        return False


def main():
    t_end = time.time() + DURATION_MIN * 60
    rows = []
    ping_fail_streak = 0
    freezes = []
    f = open(OUT, "w", encoding="utf-8")
    f.write("t,received_total,rate_ps,window_pct,lost_total,ping_ok\n")
    f.flush()
    print("[soak] старт, %.0f мин, период %d с" % (DURATION_MIN, PERIOD_S),
          flush=True)
    prev_rx = None
    prev_t = None
    rates = []
    while time.time() < t_end:
        s = get_stats()
        ok = ping_board()
        ping_fail_streak = 0 if ok else ping_fail_streak + 1
        if ping_fail_streak == 2:
            freezes.append(time.time())
            print("[soak] !! плата не отвечает 2 раза подряд", flush=True)
        rx = s.get("received_total")
        win = s.get("window_delivery_pct")
        lost = s.get("lost_total")
        now = time.time()
        rate = None
        if rx is not None and prev_rx is not None and prev_t:
            rate = (rx - prev_rx) / (now - prev_t)
            rates.append(rate)
        if rx is None:
            print("[soak] stats недоступны: %s" % s.get("error"), flush=True)
        else:
            row = (round(now), rx,
                   round(rate, 1) if rate is not None else "",
                   win, lost, ok)
            rows.append(row)
            f.write("%s,%s,%s,%s,%s,%s\n" % row)
            f.flush()
            print("[soak] rx=%s rate=%s win=%s lost=%s ping=%s" % row[1:],
                  flush=True)
        prev_rx, prev_t = rx, now
        time.sleep(PERIOD_S)

    rates_ok = [r for r in rates if 140.0 <= r <= 160.0]
    wins = [r[3] for r in rows if isinstance(r[3], (int, float))]
    f.write("\n=== СВОДКА ===\n")
    f.write("выборок: %d\n" % len(rows))
    if rates:
        f.write("темп дат/с: min=%.1f avg=%.1f max=%.1f; в норме(140-160): %d из %d\n"
                % (min(rates), sum(rates) / len(rates), max(rates),
                   len(rates_ok), len(rates)))
    if wins:
        f.write("CC-окно: min=%.2f avg=%.2f max=%.2f\n" %
                (min(wins), sum(wins) / len(wins), max(wins)))
    f.write("зависаний платы: %d\n" % len(freezes))
    rate_ok = rates and len(rates_ok) >= 0.8 * len(rates)
    verdict = "PASS" if (rate_ok and not freezes) else "FAIL"
    f.write("VERDICT: %s\n" % verdict)
    f.close()
    print("[soak] VERDICT: %s (отчёт: %s)" % (verdict, OUT), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
