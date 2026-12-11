#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_wg_e2e.py — системный тест WG-тракта (уровень 3 плана № 39).

Тракт: тест-отправитель -> эмулятор шлюза (WG-инициатор, шифрование WG type 4)
-> СШ (WG-ответчик, расшифровка) -> приёмник (:5008).

Проверки:
  1) WG-сессия эмулятора установлена (handshake ок);
  2) эмулятор зашифровал отправленные датаграммы (sealed > 0, pre_hs только
     в стартовом окне);
  3) СШ: hs_ok=1, dec_ok == отправлено после установления сессии,
     auth_fail=0, replay_drop=0;
  4) форвард дошёл до приёмника (fwd_total > 0).
"""
import json
import socket
import sys
import time
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

EMU = "http://127.0.0.1:8086/api/stats"
GS = "http://127.0.0.1:8081/api/state"          # webgui: состояние вкладки СШ
TARGET = ("127.0.0.1", 5006)


def get(url, timeout=4):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"_err": str(e)}


def main():
    ok = True
    print("[1] Жду установления WG-сессии эмулятора...")
    emu = {}
    for _ in range(20):
        emu = get(EMU)
        wg = emu.get("wg") or {}
        if wg.get("active"):
            break
        time.sleep(0.5)
    wg = emu.get("wg") or {}
    if not wg.get("active"):
        print("    FAIL: WG-сессия не установлена; emu=%s" % json.dumps(emu.get("crypto")))
        return 1
    print("    OK: сессия #%s активна (age=%s c)" %
          (wg["sessions"], wg["session_age_s"]))

    print("[2] Отправляю 40 датаграмм x 1316 Б в тракт...")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for i in range(40):
        s.sendto(bytes([0x47, i & 0xFF]) + b"\x00" * 1314, TARGET)
        time.sleep(0.02)
    time.sleep(2.0)

    emu = get(EMU)
    gs_state = get(GS)
    gs = gs_state.get("gs") or gs_state          # tick_stats внутри "gs"
    wg = emu.get("wg") or {}
    crys = emu.get("crypto") or {}
    crg = gs.get("crypto") or {}

    print("[3] Эмулятор: sealed=%s pre_hs=%s enc_ok=%s" %
          (wg["stats"]["sealed"], wg["stats"]["pre_hs_drop"], crys.get("enc_ok")))
    print("    СШ: mode=%s hs_ok=%s hs_fail=%s dec_ok=%s auth_fail=%s replay=%s fwd=%s" %
          (crg.get("mode"), crg.get("hs_ok"), crg.get("hs_fail"),
           crg.get("dec_ok"), crg.get("auth_fail"), crg.get("replay_drop"),
           gs.get("fwd_total")))

    if wg["stats"]["sealed"] < 40:
        print("    FAIL: sealed < 40")
        ok = False
    if crys.get("enc_ok", 0) < 40:
        print("    FAIL: enc_ok < 40")
        ok = False
    if crg.get("hs_ok", 0) < 1:
        print("    FAIL: hs_ok = 0")
        ok = False
    if crg.get("dec_ok", 0) < 40:
        print("    FAIL: dec_ok < 40 (расшифровка потеряла пакеты)")
        ok = False
    if crg.get("auth_fail", 0) != 0 or crg.get("replay_drop", 0) != 0:
        print("    FAIL: есть отказы аутентификации/replay")
        ok = False
    if gs.get("fwd_total", 0) < 40:
        print("    FAIL: форвард до приёмника не дошёл")
        ok = False

    print("REZULTAT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
