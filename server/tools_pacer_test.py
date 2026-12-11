#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_pacer_test.py — живая проверка софт-пейсера streamgui (№ 38).

Схема: StreamerCore (тест-паттерн) -> ffmpeg -> 127.0.0.1:50060 (пейсер)
-> 127.0.0.1:50061 (этот sink-измеритель). Плата не нужна.

Критерий PASS: максимум датаграмм в 10-мс бине <= 8 (~10.5 КБ) — против
79 дат / 96 КБ без пейсера (AB-тест, muxrate_ab.txt).
"""
import socket
import sys
import threading
import time
from collections import Counter
from pathlib import Path

SERVER = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVER))
import streamer_core as sc   # noqa: E402
from streamer_core import StreamerCore   # noqa: E402

DUR = 9.0
SINK_PORT = 50061


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    sock.bind(("127.0.0.1", SINK_PORT))
    sock.settimeout(0.05)
    try:
        sock.ioctl(socket.SIO_UDP_CONNRESET, False)
    except (AttributeError, OSError):
        pass
    rec = []
    stop = [False]

    def sink():
        while not stop[0]:
            try:
                data, _ = sock.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            rec.append((time.time(), data))

    threading.Thread(target=sink, daemon=True).start()

    core = StreamerCore()
    core.cfg["mode"] = "pattern"
    core.cfg["target_ip"] = "127.0.0.1"
    core.cfg["target_port"] = SINK_PORT
    core.want_running = True
    core._start_process()
    print("Pacer test: stream started, measuring %.0f s..." % DUR)
    time.sleep(DUR)
    core.stop()
    stop[0] = True
    time.sleep(0.3)
    sock.close()

    print("Pacer stats:", core._pacer_stats)
    print("Events:", [e[1] for e in list(core.events)[:3]])
    if len(rec) < 10:
        print("REZULTAT: FAIL — datagramm (%d) pochti net" % len(rec))
        return 1
    t0w, t1w = rec[0][0], rec[-1][0]
    dur = max(t1w - t0w, 0.001)
    n = len(rec)
    total = sum(len(d) for _, d in rec)
    kbps = total * 8.0 / dur / 1000.0
    sizes = Counter(len(d) for _, d in rec)
    gaps = sorted((rec[i + 1][0] - rec[i][0]) * 1000.0 for i in range(n - 1))
    b10 = Counter()
    bdg = Counter()
    for t, d in rec:
        bk = int((t - t0w) / 0.010)
        b10[bk] += len(d)
        bdg[bk] += 1
    md, mb = bdg.most_common(1)[0][1], max(b10.values())
    print("datagramm: %d za %.1f c = %.1f dat/s | provod %.0f kbit/s"
          % (n, dur, n / dur, kbps))
    print("razmery:", ", ".join("%dB x%d" % (s, c) for s, c in sizes.most_common(4)))
    print("pauzy: p50=%.1f p90=%.1f max=%.1f ms"
          % (gaps[int(len(gaps) * .5)], gaps[int(len(gaps) * .9)], gaps[-1]))
    print("pachka v 10 ms: maks %d datagramm / %d bayt (bakut %d B)"
          % (md, mb, sc.PACER_BUCKET_BYTES))
    ok = mb <= 11000   # № 43: критерий байтовый (датаграмм в пачке может
                       # быть >8 — короткие хвосты муксера легальны)
    print("REZULTAT:", "PASS — pacer sglazhivaet (<=~10 KB v 10 ms)"
          if ok else "FAIL — pachki ostalis")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
