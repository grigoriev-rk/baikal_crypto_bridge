#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_regression_pw.py — сквозной регресс «пейсер (№ 38) + WG (№ 39)» в одном
живом тракте: streamgui(паттерн, пейсер) -> gateway_emu(WG-инициатор,
rekey=20 c) -> СШ webgui (WG-ответчик) -> приёмник webgui (:5008).

Проверяет интеграцию двух свежих компонентов перед вечерним прогоном платы:
  C1 rekey под нагрузкой: emu sessions >= 2, СШ hs_ok >= 2, поток не рвётся;
  C2 крипто-чистота: auth_fail == 0, replay_drop == 0, pre_hs_drop == 0 (обе стороны);
  C3 буфер эмулятора: drop не растёт после старта (пачка пейсера < буфера);
  C4 качество доставки: окно приёмника P2 (после rekey) avg >= 99.5%, min >= 99.0%;
  C5 сквозная пломбировка: дельты emu.opened ~ СШ.dec_ok ~ rx.received_total.

Итог -> server/regression_pw.txt. Сервисы остаются работать; конфиг цели
streamgui восстанавливается (10.50.1.10 — вернётся для платы).
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SRV = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(SRV, "regression_pw.txt")
CFG_PATH = os.path.join(SRV, "streamgui", "config.json")

EMU = "http://127.0.0.1:8086"
RX = "http://127.0.0.1:8082"
SG = "http://127.0.0.1:8085"
GS = "http://127.0.0.1:8081"

REKEY_S = "20"          # emu: rekey через 20 c после установления сессии
STREAM_S = 32           # длительность потока, с
P1 = (6.0, 13.0)        # фаза до rekey (после прогрева окна 5 с)
P2 = (19.0, 30.0)       # фаза после rekey

_lines = []


def out(s=""):
    print(s, flush=True)
    _lines.append(s)


def get(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def post(url, body=None, timeout=5):
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_http(url, what, timeout_s=25):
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
                            creationflags=0x08000000)  # CREATE_NO_WINDOW


def main():
    out("=" * 74)
    out("РЕГРЕСС «пейсер + WG» (интеграция № 38 + № 39) — %s" %
        time.strftime("%H:%M:%S"))
    out("=" * 74)
    ok = True

    out("[0] Очистка стенда (tools_kill_all)...")
    subprocess.run([sys.executable, os.path.join(SRV, "tools_kill_all.py")],
                   capture_output=True, timeout=60)
    time.sleep(2)

    out("[1] Запуск: webgui (RX :5008, СШ :5010) -> gateway_emu (WG, rekey=%s c)"
        " -> streamgui" % REKEY_S)
    spawn(["-m", "webgui"], {"BAIKAL_RX_PORT": "5008"}, "pw_webgui.log")
    wait_http(RX + "/api/stats", "webgui")
    wait_http(GS + "/api/state", "СШ")
    spawn(["gateway_emu.py"], {"BAIKAL_WG_REKEY_S": REKEY_S, "BAIKAL_WG": "1"},
          "pw_emu.log")
    wait_http(EMU + "/api/stats", "gateway_emu")
    spawn(["-m", "streamgui"], {}, "pw_streamgui.log")
    wait_http(SG + "/api/stats", "streamgui")

    mode = ((get(GS + "/api/state").get("gs") or {}).get("crypto") or {}).get("mode")
    out("    СШ mode=%s %s" % (mode, "" if mode == "WG" else "<-- ОЖИДАЛСЯ WG"))
    if mode != "WG":
        ok = False

    cfg_before = json.load(open(CFG_PATH, encoding="utf-8"))
    post(SG + "/api/config", {"target_ip": "127.0.0.1", "target_port": 5006,
                              "mode": "pattern"})
    post(RX + "/api/reset")
    post(EMU + "/api/reset")

    out("[2] Старт трансляции (паттерн, пейсер -> 127.0.0.1:5006)...")
    r = post(SG + "/api/start")
    if not r.get("ok", True):
        out("    FAIL старт: %s" % r)
        ok = False
    t0 = time.time()

    samples = []
    while time.time() - t0 < STREAM_S:
        t = time.time() - t0
        try:
            rx = get(RX + "/api/stats")
            em = get(EMU + "/api/stats")
            gs = (get(GS + "/api/state").get("gs") or {})
            wg = em.get("wg") or {}
            wst = wg.get("stats") or {}
            crg = gs.get("crypto") or {}
            s = {"t": round(t, 1), "win": rx.get("window_delivery_pct"),
                 "lost": rx.get("lost_total"), "dup": rx.get("dup_total"),
                 "recv": rx.get("received_total"), "drop": em.get("drop"),
                 "bmax": em.get("buffer_max_used"),
                 "sealed": wst.get("sealed"), "opened": wst.get("opened"),
                 "wg_auth": wst.get("auth_fail"),
                 "wg_repl": wst.get("replay_drop"),
                 "pre_hs": wst.get("pre_hs_drop"),
                 "sess": wg.get("sessions"), "rekey_in": wg.get("rekey_in_s"),
                 "hs_ok": crg.get("hs_ok"), "hs_fail": crg.get("hs_fail"),
                 "dec_ok": crg.get("dec_ok"), "gs_auth": crg.get("auth_fail"),
                 "gs_repl": crg.get("replay_drop"), "fwd": gs.get("fwd_total")}
            samples.append(s)
            out("  t=%5.1f win=%s drop=%s sess=%s rekey_in=%s hs_ok=%s "
                "dec=%s auth=%s/%s repl=%s/%s"
                % (t, s["win"], s["drop"], s["sess"], s["rekey_in"],
                   s["hs_ok"], s["dec_ok"], s["wg_auth"], s["gs_auth"],
                   s["wg_repl"], s["gs_repl"]))
        except Exception as e:
            out("  t=%5.1f ОШИБКА опроса: %s" % (t, e))
            ok = False
        time.sleep(2.0)

    post(SG + "/api/stop")
    time.sleep(1)
    rx = get(RX + "/api/stats")
    em = get(EMU + "/api/stats")
    gs = (get(GS + "/api/state").get("gs") or {})
    wg = em.get("wg") or {}
    wst = wg.get("stats") or {}
    crg = gs.get("crypto") or {}

    post(SG + "/api/config", {"target_ip": cfg_before.get("target_ip"),
                              "target_port": cfg_before.get("target_port"),
                              "mode": cfg_before.get("mode")})
    return analyze(ok, samples, rx, wg, wst, crg)


def analyze(ok, samples, rx, wg, wst, crg):
    out("[3] Анализ:")

    def phase(a, b, key):
        return [s[key] for s in samples
                if s.get(key) is not None and a <= s["t"] < b]

    # C1 rekey под нагрузкой
    sess_f = wg.get("sessions") or 0
    hs_f = crg.get("hs_ok") or 0
    c1 = sess_f >= 2 and hs_f >= 2
    out("  C1 rekey: emu.sessions=%s СШ.hs_ok=%s -> %s"
        % (sess_f, hs_f, "OK" if c1 else "FAIL (rekey не прошёл)"))
    ok = ok and c1

    # C2 крипто-чистота
    c2 = (wst.get("auth_fail", 1) == 0 and wst.get("replay_drop", 1) == 0 and
          wst.get("pre_hs_drop", 1) == 0 and crg.get("auth_fail", 1) == 0 and
          crg.get("replay_drop", 1) == 0 and crg.get("hs_fail", 1) == 0)
    out("  C2 крипто: emu auth/repl/pre_hs=%s/%s/%s "
        "СШ auth/repl/hs_fail=%s/%s/%s -> %s"
        % (wst.get("auth_fail"), wst.get("replay_drop"),
           wst.get("pre_hs_drop"), crg.get("auth_fail"),
           crg.get("replay_drop"), crg.get("hs_fail"),
           "OK" if c2 else "FAIL"))
    ok = ok and c2

    # C3 буфер: drop после старта (t>=6) не растёт
    d_after = [s["drop"] for s in samples
               if s.get("drop") is not None and s["t"] >= 6]
    c3 = bool(d_after) and (max(d_after) - min(d_after)) == 0
    bmax = max([s.get("bmax") or 0 for s in samples])
    out("  C3 буфер emu: drop=%s (после старта не растёт), "
        "buffer_max_used=%s Б из 14336 -> %s"
        % (d_after[-1] if d_after else "?", bmax, "OK" if c3 else "FAIL"))
    ok = ok and c3

    # C4 качество окна до/после rekey
    w1 = [v for v in phase(*P1, key="win") if v is not None]
    w2 = [v for v in phase(*P2, key="win") if v is not None]
    a1 = sum(w1) / len(w1) if w1 else 0.0
    a2 = sum(w2) / len(w2) if w2 else 0.0
    m2 = min(w2) if w2 else 0.0
    c4 = a2 >= 99.5 and m2 >= 99.0 and a1 >= 99.0
    out("  C4 окно приёмника: до rekey avg=%.2f%%; после rekey avg=%.2f%% "
        "min=%.2f%% -> %s" % (a1, a2, m2, "OK" if c4 else "FAIL (<99.0)"))
    ok = ok and c4

    # C5 сквозная пломбировка (инициатор шлёт -> sealed; ответчик принимает
    # -> opened; здесь инициатор — эмулятор, поэтому сверяем sealed)
    d_open = wst.get("sealed") if wg.get("role") == "initiator" \
        else wst.get("opened")
    d_dec = crg.get("dec_ok") or 0
    d_recv = rx.get("received_total") or 0
    c5 = abs(d_open - d_dec) <= 2 and abs(d_dec - d_recv) <= max(6, 0.02 * d_dec)
    out("  C5 пломбировка: emu.sealed=%s СШ.dec_ok=%s rx.received=%s -> %s"
        % (d_open, d_dec, d_recv, "OK" if c5 else "ПРОВЕРИТЬ"))
    ok = ok and c5

    out("  Сессия WG: возраст=%s rekey_in=%s rx_keypairs=%s"
        % (wg.get("session_age_s"), wg.get("rekey_in_s"),
           wg.get("rx_keypairs")))
    out("-" * 74)
    out("ИТОГ: %s" % ("PASS" if ok else "FAIL"))
    out("=" * 74)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(_lines) + "\nDONE_EXIT=%d\n" % (0 if ok else 1))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        rc = main()
    except Exception as e:
        out("КРАХ: %r" % e)
        with open(OUT, "w", encoding="utf-8") as f:
            f.write("\n".join(_lines) + "\nCRASH: %r\nDONE_EXIT=2\n" % e)
        rc = 2
    sys.exit(rc)
