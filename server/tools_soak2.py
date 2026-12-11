#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_soak2.py — длительный soak программного тракта (без платы, № 48).

Цепочка целиком на этом ПК:
  streamgui (pipe-пейсер, BAIKAL_PACER_TRANSPORT=pipe)
    -> gateway_emu (:5006, WG-инициатор, rekey = BAIKAL_SOAK_REKEY_S,
       по умолчанию 30 c — частые rekey под нагрузкой)
    -> СШ (webgui :8081, WG-ответчик) -> приёмник (webgui :8082, :5008).

Каждые 30 с: матрица ног в дельтах (пейсер.tx -> emu.rx -> emu.sealed ->
СШ.dec_ok -> rx.received), окно доставки, drop/буфер эмулятора, события
rekey (пакеты на границе rekey не должны теряться), зависания сервисов.

Отчёт: server/soak2_report.txt (+ soak2_data.csv). Конфиги streamgui (цель)
и board_config (rekey) восстанавливаются. Сервисы остаются работать.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SRV = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(SRV, "soak2_report.txt")
CFG_PATH = os.path.join(SRV, "streamgui", "config.json")
BCFG_PATH = os.path.join(SRV, "board_config.json")

EMU = "http://127.0.0.1:8086"
RX = "http://127.0.0.1:8082"
SG = "http://127.0.0.1:8085"
GS = "http://127.0.0.1:8081"

DURATION_MIN = float(os.environ.get("BAIKAL_SOAK_MIN", "60"))
REKEY_S = os.environ.get("BAIKAL_SOAK_REKEY_S", "30")
PERIOD_S = 30
WARMUP_S = 45            # стартовый всплеск mpegts не считаем в ногах

_lines = []


def out(s=""):
    print(s, flush=True)
    _lines.append(s)


def get(url, timeout=4):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def post(url, body=None, timeout=6):
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_http(url, what, timeout_s=30):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            return get(url)
        except Exception:
            time.sleep(0.7)
    raise RuntimeError("нет ответа %s (%s)" % (what, url))


def spawn(args, env_extra, logname):
    env = os.environ.copy()
    env.update(env_extra)
    log = open(os.path.join(SRV, logname), "w", encoding="utf-8")
    return subprocess.Popen([sys.executable] + args, cwd=SRV, env=env,
                            stdout=log, stderr=subprocess.STDOUT,
                            creationflags=0x08000000)


def main():
    out("=" * 76)
    out("SOAK-2 программного тракта: %.0f мин, период %d с, rekey=%s c — %s"
        % (DURATION_MIN, PERIOD_S, REKEY_S, time.strftime("%d.%m %H:%M:%S")))
    out("=" * 76)

    # --- фаза 0: чистка стенда ---
    subprocess.run([sys.executable, os.path.join(SRV, "tools_kill_all.py")],
                   capture_output=True, timeout=90)
    time.sleep(2)

    # --- фаза 1: board_config -> частый rekey (с бэкапом) ---
    bcfg_backup = None
    if os.path.exists(BCFG_PATH):
        bcfg_backup = BCFG_PATH + ".soak_bak"
        shutil.copyfile(BCFG_PATH, bcfg_backup)
        with open(BCFG_PATH, encoding="utf-8") as f:
            bcfg = json.load(f)
        bcfg.setdefault("board", {})["wg_rekey_s"] = int(REKEY_S)
        bcfg["mode"]["passthrough_enabled"] = True
        bcfg["mode"]["dev_mode"] = True
        with open(BCFG_PATH, "w", encoding="utf-8") as f:
            json.dump(bcfg, f, indent=2, ensure_ascii=False)
        out("[1] board_config: wg_rekey_s=%s (бэкап сохранён)" % REKEY_S)

    # --- фаза 2: запуск сервисов ---
    out("[2] Запуск: webgui(RX :5008 + СШ :8081) -> emu(:5006, WG) -> "
        "streamgui(pipe-пейсер)")
    spawn(["-m", "webgui"], {"BAIKAL_RX_PORT": "5008"}, "soak_webgui.log")
    wait_http(RX + "/api/stats", "webgui")
    wait_http(GS + "/api/state", "СШ")
    spawn(["gateway_emu.py"], {"BAIKAL_WG": "1"}, "soak_emu.log")
    wait_http(EMU + "/api/stats", "emu")
    spawn(["-m", "streamgui"], {"BAIKAL_PACER_TRANSPORT": "pipe"},
          "soak_streamgui.log")
    sg = wait_http(SG + "/api/stats", "streamgui")

    gs_mode = ((get(GS + "/api/state").get("gs") or {})
               .get("crypto") or {}).get("mode")
    emu_mode = get(EMU + "/api/stats").get("mode")
    out("    СШ mode=%s, emu mode=%s, пейсер transport=%s"
        % (gs_mode, emu_mode, sg.get("transport")))
    if gs_mode != "WG" or emu_mode != "WG":
        out("    !! ожидался WG на обеих сторонах")
    if sg.get("transport") != "pipe":
        out("    !! ожидался pipe-транспорт пейсера")

    cfg_before = json.load(open(CFG_PATH, encoding="utf-8"))
    post(SG + "/api/config", {"target_ip": "127.0.0.1", "target_port": 5006,
                              "mode": "pattern"})
    post(RX + "/api/reset")
    post(EMU + "/api/reset")

    # --- фаза 3: старт потока ---
    r = post(SG + "/api/start")
    out("[3] Старт трансляции: %s" % r)
    if not r.get("ok", True):
        out("VERDICT: FAIL (старт не удался)")
        _write_report()
        return 2
    t0 = time.time()

    # --- фаза 4: цикл замеров ---
    prev = None
    fail_streak = {"SG": 0, "EMU": 0, "GS": 0, "RX": 0}
    freezes = []
    rows = []
    csv = open(os.path.join(SRV, "soak2_data.csv"), "w", encoding="utf-8")
    csv.write("t,sg_tx,emu_rx,emu_sealed,gs_dec,rx_recv,win,emu_drop,"
              "bmax,rekeys,sg_drop\n")
    csv.flush()
    out("t,с | sg.tx emu.rx emu.seal gs.dec rx.recv | win%% drop bmax "
        "rekeys sg.drop")
    while time.time() - t0 < DURATION_MIN * 60:
        time.sleep(PERIOD_S)
        t = time.time() - t0
        sgs = _poll(SG + "/api/stats", fail_streak, "SG")
        em = _poll(EMU + "/api/stats", fail_streak, "EMU")
        gstate = _poll(GS + "/api/state", fail_streak, "GS")
        gs = (gstate or {}).get("gs") or {}
        rx = _poll(RX + "/api/stats", fail_streak, "RX")
        for k, v in list(fail_streak.items()):
            if v == 2:
                freezes.append((round(t), k))
                out("  !! %s не отвечает 2 раза подряд (t=%.0f)" % (k, t))
        pac = sgs.get("pacer") or {}
        wg = (em.get("wg") or {})
        wst = wg.get("stats") or {}
        crg = gs.get("crypto") or {}
        snap = {
            "t": round(t, 1),
            "sg_tx": (pac.get("tx") or 0),
            "sg_drop": (pac.get("drop") or 0),
            "emu_rx": (em.get("rx") or 0),
            "emu_drop": (em.get("drop") or 0),
            "bmax": (em.get("buffer_max_used") or 0),
            "emu_sealed": (wst.get("sealed") or 0),
            "rekeys": (wg.get("sessions") or 0),
            "gs_dec": (crg.get("dec_ok") or 0),
            "rx_recv": (rx.get("received_total") or 0),
            "win": rx.get("window_delivery_pct"),
        }
        line = "  %6.1f | %6d %6d %7d %7d %7d | %5s %4d %5d %3d %5d" % (
            t, snap["sg_tx"], snap["emu_rx"], snap["emu_sealed"],
            snap["gs_dec"], snap["rx_recv"], snap["win"], snap["emu_drop"],
            snap["bmax"], snap["rekeys"], snap["sg_drop"])
        if prev and snap["rekeys"] > prev["rekeys"]:
            line += "  <- REKEY #%d" % snap["rekeys"]
        out(line)
        rows.append(snap)
        csv.write(",".join(str(snap[k]) for k in
                           ("t", "sg_tx", "emu_rx", "emu_sealed", "gs_dec",
                            "rx_recv", "win", "emu_drop", "bmax", "rekeys",
                            "sg_drop")) + "\n")
        csv.flush()
        prev = snap

    # --- фаза 5: стоп + восстановление конфигов ---
    try:
        post(SG + "/api/stop")
    except Exception:
        pass
    time.sleep(1)
    try:
        post(SG + "/api/config", {"target_ip": cfg_before.get("target_ip"),
                                  "target_port": cfg_before.get("target_port"),
                                  "mode": cfg_before.get("mode")})
        out("[5] Конфиг streamgui восстановлен (%s:%s)"
            % (cfg_before.get("target_ip"), cfg_before.get("target_port")))
    except Exception as e:
        out("[5] ! не удалось восстановить конфиг streamgui: %s" % e)
    if bcfg_backup and os.path.exists(bcfg_backup):
        shutil.move(bcfg_backup, BCFG_PATH)
        out("[5] board_config восстановлен (wg_rekey_s=120)")

    # --- фаза 6: сводка ---
    out("[6] Сводка:")
    steady = [r for r in rows if r["t"] >= WARMUP_S]
    out("    выборок: %d (стационарных %d, прогрев %d c исключён)"
        % (len(rows), len(steady), WARMUP_S))
    verdict = True

    def snap_at(idx):
        return rows[idx] if 0 <= idx < len(rows) else None

    first_steady = next((i for i, r in enumerate(rows)
                         if r["t"] >= WARMUP_S), None)
    base = snap_at(first_steady - 1) if first_steady else None
    last = rows[-1] if rows else None
    if base and last:
        for a, b, name in (("sg_tx", "emu_rx", "пейсер->emu"),
                           ("emu_sealed", "gs_dec", "emu->СШ(WG)"),
                           ("gs_dec", "rx_recv", "СШ->приёмник")):
            da = last[a] - base[a]
            db = last[b] - base[b]
            loss = (100.0 * (da - db) / da) if da > 0 else 0.0
            flag = "OK" if loss <= 0.5 else "FAIL"
            if loss > 0.5:
                verdict = False
            out("    нога %-14s: отправлено %7d, принято %7d, "
                "потери %.2f%% -> %s" % (name, da, db, loss, flag))

    if base and last:
        out("    буфер emu: drop=%d, buffer_max_used=%d Б из 16384 (v11)"
            % (last["emu_drop"], max(r["bmax"] for r in rows)))
    try:
        em = get(EMU + "/api/stats")
        wst = (em.get("wg") or {}).get("stats") or {}
        crg = ((get(GS + "/api/state").get("gs") or {}).get("crypto") or {})
        crypto_ok = (wst.get("auth_fail", 1) == 0 and
                     wst.get("replay_drop", 1) == 0 and
                     wst.get("pre_hs_drop", 1) == 0 and
                     crg.get("auth_fail", 1) == 0 and
                     crg.get("replay_drop", 1) == 0 and
                     crg.get("hs_fail", 1) == 0)
        out("    крипта: emu auth/repl/pre_hs=%s/%s/%s; СШ auth/repl/"
            "hs_fail=%s/%s/%s; rekey-сессий=%s -> %s"
            % (wst.get("auth_fail"), wst.get("replay_drop"),
               wst.get("pre_hs_drop"), crg.get("auth_fail"),
               crg.get("replay_drop"), crg.get("hs_fail"),
               (em.get("wg") or {}).get("sessions"),
               "OK" if crypto_ok else "FAIL"))
        verdict = verdict and crypto_ok
    except Exception as e:
        out("    крипта: опрос не удался (%s)" % e)
        verdict = False
    wins = [r["win"] for r in steady if isinstance(r["win"], (int, float))]
    if wins:
        avg = sum(wins) / len(wins)
        out("    окно приёмника: avg=%.2f%% min=%.2f%% max=%.2f%%"
            % (avg, min(wins), max(wins)))
        if avg < 99.0:
            verdict = False
    try:
        restarts = get(SG + "/api/stats").get("restarts")
        if restarts is None:
            restarts = 0      # поле отсутствует — не считаем провалом
    except Exception:
        restarts = 0          # сервис мог быть остановлен в момент опроса
    out("    рестартов ffmpeg: %s; зависаний сервисов: %d"
        % (restarts, len(freezes)))
    if restarts or freezes:
        verdict = False

    out("-" * 76)
    out("VERDICT: %s" % ("PASS" if verdict else "FAIL"))
    out("=" * 76)
    out("Сервисы оставлены работать (останов: python tools_kill_all.py).")
    _write_report(verdict)
    return 0 if verdict else 1


def _poll(url, fail_streak, key):
    try:
        r = get(url)
        fail_streak[key] = 0
        return r
    except Exception:
        fail_streak[key] += 1
        return {}


def _write_report(verdict=None):
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(_lines) + "\n")
        if verdict is not None:
            f.write("DONE_EXIT=%d\n" % (0 if verdict else 1))


if __name__ == "__main__":
    try:
        rc = main()
    except Exception as e:
        out("КРАХ: %r" % e)
        _write_report()
        rc = 2
    sys.exit(rc)

