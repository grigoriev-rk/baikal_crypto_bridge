#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_stage4_int_check.py — сквозная проверка АРМ → Socket 7 → эмулятор
(№ 58): webgui /api/apply и /api/finalize обязаны пройти через TCP-канал
(via=socket7), а не через HTTP-прототип. Поднимает эмулятор и webgui сам,
в конце восстанавливает CONFIG и глушит процессы.
"""
import json
import os
import subprocess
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
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def wait_http(url, tries=40):
    for _ in range(tries):
        time.sleep(0.5)
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            continue
    return False


def main():
    board_config.save(board_config.DEFAULTS, author="stage4_int")
    emu = subprocess.Popen(
        [sys.executable, "gateway_emu.py"], cwd=SERVER,
        stdout=open(os.path.join(SERVER, "stage4_int_emu.log"), "w"),
        stderr=subprocess.STDOUT)
    env_gui = dict(os.environ, BAIKAL_RX_PORT="5008")
    gui = subprocess.Popen(
        [sys.executable, "-m", "webgui"], cwd=SERVER, env=env_gui,
        stdout=open(os.path.join(SERVER, "stage4_int_gui.log"), "w"),
        stderr=subprocess.STDOUT)
    try:
        assert wait_http("http://127.0.0.1:8086/api/stats"), "эмулятор не встал"
        assert wait_http("http://127.0.0.1:8080/api/state"), "webgui не встал"
        print("[1] шаг 3: POST /api/board-config (черновик)")
        c, r = post("http://127.0.0.1:8080/api/board-config",
                    {"mode": {"passthrough_enabled": True, "dev_mode": True},
                     "board": {"buffer_kb": 14, "wg_rekey_s": 120}})
        assert c == 200 and r.get("ok"), (c, r)
        print("    crc=%s" % r["crc32"])

        print("[2] шаги 4-5: POST /api/apply — ожидаем via=socket7")
        c, r = post("http://127.0.0.1:8080/api/apply")
        assert c == 200 and r.get("ok"), (c, r)
        assert r.get("via") == "socket7", r
        print("    apply: crc=%s via=%s" % (r["crc32"], r["via"]))

        print("[3] шаг 11: POST /api/finalize strict — via=socket7")
        c, r = post("http://127.0.0.1:8080/api/finalize",
                    {"strict_passthrough": True})
        assert c == 200 and r.get("ok") and r.get("mode") == "OPERATIONAL", (c, r)
        assert r.get("via") == "socket7", r
        print("    finalize: crc=%s via=%s" % (r["crc32"], r["via"]))

        print("[4] контроль: конфиг-канал закрыт (HTTP-прототип -> 403)")
        c, r = post("http://127.0.0.1:8086/api/config", {"buffer_kb": 8})
        assert c == 403, (c, r)
        print("    403 получен — плата в OPERATIONAL")
        print("RESULT: PASS")
        return 0
    finally:
        emu.terminate()
        gui.terminate()
        time.sleep(1.0)
        board_config.save(board_config.DEFAULTS, author="stage4_int_restore")
        print("[+] CONFIG восстановлен, процессы остановлены")


if __name__ == "__main__":
    sys.exit(main())
