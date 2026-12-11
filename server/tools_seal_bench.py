#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools_seal_bench.py — изолированный бенчмарк wg.seal (№ 48):
(1) чистая скорость seal (GIL свободен, сеть отключена);
(2) seal под конкуренцией потоков (rx-имитация + drain-имитация)."""
import os
import sys
import threading
import time

SRV = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SRV)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import wg_session  # noqa: E402

N = 2000


def main():
    wg_i = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0,
                             log=lambda s: None)
    wg_r = wg_session.WgLink("responder", "GS", "GW", rekey_s=0,
                             log=lambda s: None)
    init = wg_i.tick()[0]
    resp = wg_r.feed(init)["out"]
    wg_i.feed(resp)
    if not wg_i.has_session():
        print("нет сессии")
        return 1
    data = b"\x47" + bytes(1315)

    # (1) чистая скорость
    t0 = time.perf_counter()
    for _ in range(N):
        wg_i.seal(data)
    dt = time.perf_counter() - t0
    rate = N / dt
    print("[1] чистый seal: %d вызовов за %.3f c -> %.0f/с (%.2f мс/вызов)"
          % (N, dt, rate, dt / N * 1000))

    # (2) под конкуренцией: имитация rx_loop (recvfrom-подобный цикл с
    # блокировками) + drain_loop (sleep 1 мс + lock)
    stop = threading.Event()
    cnt = {"rx": 0}

    def rx_like():
        while not stop.is_set():
            with wg_r._lock:      # как в emu rx_loop (feed держит lock)
                cnt["rx"] += 1
            time.sleep(0.0005)

    def drain_like():
        while not stop.is_set():
            time.sleep(0.001)

    threads = [threading.Thread(target=rx_like, daemon=True),
               threading.Thread(target=drain_like, daemon=True),
               threading.Thread(target=rx_like, daemon=True)]
    for t in threads:
        t.start()
    time.sleep(0.5)
    t0 = time.perf_counter()
    for _ in range(N):
        wg_i.seal(data)
    dt2 = time.perf_counter() - t0
    stop.set()
    rate2 = N / dt2
    print("[2] seal + 3 конкурента: %.0f/с (%.2f мс/вызов)"
          % (rate2, dt2 / N * 1000))
    print("VERDICT: %s" % ("FAST" if rate2 > 500 else "SLOW -> tx_loop "
                           "затыкается на seal/потоках"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
