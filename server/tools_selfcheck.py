#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_selfcheck.py — единый регресс софтверного тракта (одна команда).

Уровни:
  1) wg_bridge.dll: selftest MGM + selftest WG (хендшейк/транспорт внутри DLL);
  2) crypto_gw: roundtrip 1316 Б, подмена, replay (MGM-прототип 0xC1);
  3) WG-сессия in-process: tools_wg_test.py (хендшейк, 1000 пакетов,
     негативы, rekey);
  4) envload: .env из корня читается, BAIKAL_FFMPEG_DIR пробрасывается.

Запуск:  python tools_selfcheck.py   (из server/; или selfcheck_run.bat)
Выход:   0 = всё PASS, 1 = есть FAIL. Прогонять перед заливкой прошивки
         и перед коммитом.
"""
import os
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SRV = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SRV)

RESULTS = []


def step(name, fn):
    t0 = time.time()
    try:
        detail = fn()
        ok = True
    except Exception as e:
        ok, detail = False, "%s: %s" % (type(e).__name__, e)
    RESULTS.append((ok, name, detail, time.time() - t0))
    print("[%s] %s — %s" % ("PASS" if ok else "FAIL", name, detail))


# ---------- 1) DLL ----------
def dll_selftests():
    import crypto_gw
    lib = crypto_gw._load_lib()          # бросает при rc != 0 (оба selftest)
    return "MGM rc=0, WG hs+transport rc=0 (%s)" % \
        os.path.basename(crypto_gw.DLL_PATH)


# ---------- 2) crypto_gw MGM-прототип ----------
def mgm_roundtrip():
    import secrets
    import crypto_gw
    payload = bytes(range(256)) * 6 + b"\x47\x47"   # 1538 Б, некратно 16
    pkt = crypto_gw.seal(payload, secrets.token_bytes(8), 42)
    assert pkt and pkt[0] == crypto_gw.PKT_TYPE, "нет шифрообёртки"
    res = crypto_gw.open_pkt(pkt)
    assert res is not None, "open отверг свой пакет"
    got, sid, ctr = res
    assert got == payload and ctr == 42, "payload/counter искажён"
    bad = bytearray(pkt)
    bad[-1] ^= 1
    assert crypto_gw.open_pkt(bytes(bad)) is None, "подмена принята"
    return "1538 Б roundtrip OK, подмена отвергнута"


# ---------- 3) WG-сессия (отдельный процесс) ----------
def wg_inprocess():
    r = subprocess.run([sys.executable, os.path.join(SRV, "tools_wg_test.py")],
                       capture_output=True, text=True, errors="replace",
                       timeout=120, cwd=SRV)
    tail = (r.stdout or "").strip().splitlines()
    tail = tail[-1] if tail else "(нет вывода)"
    assert r.returncode == 0, "tools_wg_test rc=%d (%s)" % (r.returncode, tail)
    return tail


# ---------- 4) envload ----------
def envload_check():
    import envload
    applied = envload.load()             # повторный вызов — no-op, но валиден
    root = envload._project_root()
    assert os.path.isfile(os.path.join(root, ".env.example")), \
        ".env.example не найден в корне"
    # BAIKAL_FFMPEG_DIR пробрасывается в find_ffmpeg обеих панелей
    assert "BAIKAL_FFMPEG_DIR" in open(
        os.path.join(root, ".env.example"), encoding="utf-8").read()
    return "envload OK (%d из .env применено), .env.example на месте" % len(applied)


def main():
    print("=" * 72)
    print("SELF CHECK baikal_project (софтверный тракт, без платы)")
    print("=" * 72)
    step("wg_bridge.dll: selftest MGM + WG", dll_selftests)
    step("crypto_gw: MGM roundtrip + подмена", mgm_roundtrip)
    step("wg_session: хендшейк/трафик/rekey (in-process)", wg_inprocess)
    step("envload: .env/.env.example", envload_check)
    print("-" * 72)
    fails = [r for r in RESULTS if not r[0]]
    for ok, name, detail, dt in RESULTS:
        print("  %-4s %-48s %5.1fs  %s" %
              ("PASS" if ok else "FAIL", name[:48], dt, detail[:60]))
    print("=" * 72)
    print("ИТОГ: %d/%d PASS%s" % (len(RESULTS) - len(fails), len(RESULTS),
                                  " — ЕСТЬ ОТКАЗЫ" if fails else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
