#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_source_check.py — самопроверка ноутбука-ИСТОЧНИКА одной командой.

Закрывает типовые грабли стендовых сессий ДО прогона на плате:
  1) ffmpeg: найден? какая сборка (baikal_tools / BAIKAL_FFMPEG_DIR / PATH);
  2) панель streamgui: не ведёт ли трансляцию (пейсер-тест требует
     свободный порт 50060); 
  3) камеры dshow (для камерного режима; пусто — не отказ, паттерн работает);
  4) зомби-ffmpeg проекта (маркер baikal-streamgui) — совет tools_kill_all;
  5) ГЛАВНОЕ — пейсер-тест 12 с: реальный код пейсера (импорт StreamerCore)
     гонит тест-паттерн 1600k в локальный sink; измеряем профиль пачек.
     Критерий (№ 38/41): макс. пачка <= 8 датаграмм (бакет 6 + джиттер),
     темп ~152 дат/с, доминирующий размер 1316 Б.

Запуск:  python tools_source_check.py   (из server/; или source_check_run.bat)
Выход:   0 = всё PASS, 1 = есть FAIL. Лог-копия: server/source_check.txt
"""
import os
import shutil
import socket
import subprocess
import sys
import time
from collections import Counter, deque

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SRV = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SRV)

RESULTS = []
LOG_PATH = os.path.join(SRV, "source_check.txt")


def step(name, fn):
    t0 = time.time()
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, "%s: %s" % (type(e).__name__, e)
    RESULTS.append((ok, name, detail, time.time() - t0))
    print("[%s] %s — %s" % ("PASS" if ok else "FAIL", name, detail))


# ---------- 1) ffmpeg ----------

def check_ffmpeg():
    import streamer_core
    ff = streamer_core.find_ffmpeg()
    if not ff:
        return False, ("ffmpeg не найден. Скопируйте baikal_tools в "
                       "%LOCALAPPDATA%\\ или задайте BAIKAL_FFMPEG_DIR в .env")
    low = ff.lower()
    if "baikal_tools" in low:
        build = "baikal_tools (эталон)"
    elif os.environ.get("BAIKAL_FFMPEG_DIR", "").lower() in low:
        build = "BAIKAL_FFMPEG_DIR (.env)"
    elif "winget" in low:
        build = "winget (проверено AB-тестом № 38 — эквивалентна)"
    else:
        build = "PATH"
    try:
        v = subprocess.run([ff, "-version"], capture_output=True, text=True,
                           timeout=15).stdout.splitlines()[0][:60]
    except Exception:
        v = "версия не определена"
    return True, "%s | %s | %s" % (os.path.basename(ff), build, v)


# ---------- 2) панель / порт пейсера ----------

def check_panel_port():
    import streamer_core as sc
    panel = ""
    try:
        import urllib.request, json
        s = json.loads(urllib.request.urlopen(
            "http://127.0.0.1:8085/api/stats", timeout=3).read())
        panel = "streamgui запущена (running=%s)" % s.get("running")
        if s.get("running"):
            return False, ("панель ВЕДЁТ трансляцию — остановите её кнопкой "
                           "«Стоп», затем повторите проверку")
    except Exception:
        panel = "панель не запущена (не обязательно)"
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("127.0.0.1", sc.PACER_PORT))
        free = True
    except OSError:
        free = False
    finally:
        probe.close()
    if not free:
        return False, ("порт пейсера %d занят — остановите трансляцию/"
                       "перезапустите панель" % sc.PACER_PORT)
    return True, "%s; порт пейсера %d свободен" % (panel, sc.PACER_PORT)


# ---------- 3) камеры ----------

def check_cameras():
    import streamer_core as sc
    res = sc.StreamerCore().list_cameras()
    if isinstance(res, dict):
        cams = res.get("cameras") or []
        note = res.get("warning") or res.get("note") or ""
    else:
        cams = res or []
        note = ""
    if cams:
        return True, "dshow: %s %s" % (", ".join(str(c) for c in cams[:3]), note)
    return True, ("камер не найдено%s — камерный режим недоступен, "
                  "тест-паттерн работает" % ((" (%s)" % note) if note else ""))



# ---------- 4) зомби-ffmpeg проекта ----------

def check_zombies():
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='ffmpeg.exe'\" | "
         "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }"],
        capture_output=True, text=True, errors="replace", timeout=30)
    ours, strangers = [], 0
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        pid, cmd = line.split("|", 1)
        if "baikal-streamgui" in cmd.lower() or "image2pipe" in cmd.lower():
            ours.append(pid.strip())
        else:
            strangers += 1
    if ours:
        return False, ("зомби-ffmpeg проекта: PID %s — запустите "
                       "python tools_kill_all.py" % ",".join(ours))
    return True, "зомби нет%s" % (" (чужих ffmpeg: %d — не трогаем)" % strangers
                                  if strangers else "")


# ---------- 5) пейсер-тест (главный) ----------

def check_pacer():
    import streamer_core as sc

    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
    sink.bind(("127.0.0.1", sc.LOOPBACK_PORT))
    sink.settimeout(1.0)

    s = sc.StreamerCore()
    cfg_saved = dict(s.cfg)
    try:
        s.cfg.update({"mode": "pattern", "target_ip": "127.0.0.1",
                      "target_port": sc.LOOPBACK_PORT})
        res = s.start()
        if not res.get("ok"):
            return False, "старт не удался: %s" % res.get("error")
        t0 = time.time()
        arrivals = []
        while time.time() - t0 < 14.0:
            try:
                data, _ = sink.recvfrom(65536)
            except socket.timeout:
                continue
            arrivals.append((time.perf_counter(), len(data)))
        s.stop()
    finally:
        s.cfg.update(cfg_saved)
        try:
            sink.close()
        except Exception:
            pass

    if len(arrivals) < 100:
        return False, "слишком мало датаграмм (%d) — кодер/UDP не работают" % len(arrivals)
    t_first = arrivals[0][0]
    win = [(t, n) for t, n in arrivals if t_first + 1.5 <= t <= t_first + 11.5]
    if len(win) < 100:
        return False, "мало датаграмм в измерительном окне (%d)" % len(win)

    dur = win[-1][0] - win[0][0]
    rate = (len(win) - 1) / dur if dur > 0 else 0.0
    sizes = Counter(n for _, n in win)
    dom_size, dom_cnt = sizes.most_common(1)[0]
    # пачки: датаграммы с межприходным интервалом < 3 мс; размер пачки —
    # в БАЙТАХ (№ 43: ведро пейсера байтовое, короткие хвосты легальны)
    burst_bytes, cur_bytes, max_burst = [], 0, 0
    for i in range(len(win)):
        if i > 0 and (win[i][0] - win[i - 1][0]) * 1000.0 < 3.0:
            cur_bytes += win[i][1]
        else:
            if cur_bytes:
                burst_bytes.append(cur_bytes)
            cur_bytes = win[i][1]
    burst_bytes.append(cur_bytes)
    max_burst = max(burst_bytes) if burst_bytes else 0
    pstats = s._pacer_stats or {}
    drop = pstats.get("drop", 0)

    ok = (120.0 <= rate <= 200.0 and max_burst <= sc.PACER_BUCKET_BYTES + 2500
          and dom_size == 1316 and dom_cnt >= 0.6 * len(win) and drop == 0)
    detail = ("%.0f дат/с, макс.пачка %d Б (бакет %d Б), размер %d Б (%.0f%%), "
              "drop=%d, qmax=%s" % (rate, max_burst, sc.PACER_BUCKET_BYTES,
                                    dom_size, 100.0 * dom_cnt / len(win),
                                    drop, pstats.get("qmax")))
    return ok, detail


def main():
    print("=" * 72)
    print("SOURCE CHECK (ноутбук-источник) — готовность к стенд-сессии")
    print("=" * 72)
    step("ffmpeg: наличие/сборка/версия", check_ffmpeg)
    step("панель streamgui и порт пейсера", check_panel_port)
    step("камеры dshow", check_cameras)
    step("зомби-ffmpeg проекта", check_zombies)
    step("пейсер: темп/пачки/размеры (12 с)", check_pacer)
    print("-" * 72)
    fails = [r for r in RESULTS if not r[0]]
    for ok, name, detail, dt in RESULTS:
        print("  %-4s %-38s %5.1fs  %s" %
              ("PASS" if ok else "FAIL", name[:38], dt, detail[:64]))
    verdict = "ИТОГ: %d/%d PASS%s" % (len(RESULTS) - len(fails), len(RESULTS),
                                      " — ЕСТЬ ОТКАЗЫ" if fails else "")
    print("=" * 72)
    print(verdict)
    try:
        with open(LOG_PATH, "w", encoding="utf-8") as f:
            f.write(verdict + "\n" + "\n".join(
                "%-4s %s — %s" % ("PASS" if ok else "FAIL", name, detail)
                for ok, name, detail, _ in RESULTS) + "\n")
    except Exception:
        pass
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

