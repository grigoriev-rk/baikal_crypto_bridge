#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_arm_test.py — живой HTTP-цикл АРМ инициализации (№ 42).

Проверяет на работающих сервисах (webgui :8080/:8081, эмулятор :8086):
  1) /api/state: ключи, шаги, конфиг;
  2) шаг 3: POST /api/board-config (валидация + CRC);
  3) шаги 4-5/10: POST /api/apply -> эмулятор применил, политика СШ;
  4) dev_mode=true: POST /api/config эму разрешён;
  5) шаг 11: POST /api/finalize strict -> OPERATIONAL;
  6) контроль закрытия: POST /api/config эму -> 403; plain-политика СШ=off;
  7) восстановление CONFIG: board_config.json (dev_mode=true) -> рестарт
     эмулятора вне теста (батник), контроль policy после рестарта.
"""
import json
import os
import sys
import time
import urllib.request

SERVER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SERVER)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import board_config  # noqa: E402


def post(url, body=None):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            return r.status, json.loads(r.read().decode())
    except Exception as e:
        return 0, {"error": str(e)}


def main():
    ok = True
    print("[1] GET /api/state (АРМ :8080)")
    c, s = get("http://127.0.0.1:8080/api/state")
    assert c == 200 and s.get("keys", {}).get("gs"), s
    print("    keys:", s["keys"]["gs"]["fp"], "/", s["keys"]["gw"]["fp"])
    print("    emu policy:", (s.get("emu") or {}).get("policy"))

    print("[2] Шаг 3: POST /api/board-config (passthrough=on, dev=on, buf=14)")
    c, r = post("http://127.0.0.1:8080/api/board-config", {
        "mode": {"passthrough_enabled": True, "dev_mode": True},
        "board": {"buffer_kb": 14, "wg_rekey_s": 120}})
    assert c == 200 and r.get("ok"), (c, r)
    crc1 = r["crc32"]
    print("    CRC32 =", crc1)

    print("[3] Шаги 4-5/10: POST /api/apply")
    c, r = post("http://127.0.0.1:8080/api/apply")
    assert c == 200 and r.get("ok"), (c, r)
    print("    эмулятор:", r["emu"])

    print("[4] dev_mode=true: POST /api/config эму должен пройти")
    c, r = post("http://127.0.0.1:8086/api/config", {"buffer_kb": 14})
    assert c == 200 and r.get("ok"), (c, r)
    print("    ок, buffer_kb =", r["buffer_kb"])

    print("[5] Шаг 11: POST /api/finalize strict (dev=off, passthrough=off)")
    c, r = post("http://127.0.0.1:8080/api/finalize",
                {"strict_passthrough": True})
    assert c == 200 and r.get("ok") and r.get("mode") == "OPERATIONAL", (c, r)
    print("    CRC32 =", r["crc32"])

    print("[6] Контроль закрытия: POST /api/config эму -> 403")
    c, r = post("http://127.0.0.1:8086/api/config", {"buffer_kb": 8})
    assert c == 403, (c, r)
    print("    403 получен:", r.get("error", "")[:60])
    c, s2 = get("http://127.0.0.1:8081/api/state")
    pol = (s2.get("gs") or {}).get("policy", {})
    assert pol.get("passthrough_enabled") is False, pol
    print("    политика СШ:", pol)

    print("[7] Восстановление CONFIG: файл dev_mode=true (рестарт вне теста)")
    cfg = board_config.load()
    cfg["mode"]["dev_mode"] = True
    cfg["mode"]["passthrough_enabled"] = True
    board_config.save(cfg, author="arm_test")
    print("    board_config.json: crc =", board_config.crc32_of(cfg),
          "(эмулятор подхватит при рестарте)")

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
