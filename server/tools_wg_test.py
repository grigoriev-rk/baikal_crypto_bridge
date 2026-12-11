#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_wg_test.py — проверка WG-сессии (wg_session.py) без сети.

Уровень 2 плана № 39: два WgLink (инициатор GW, ответчик GS) in-process:
  1) хендшейк: tick -> feed(response) -> session у обеих сторон;
  2) трафик: 500 датаграмм 1316 Б в обе стороны, содержимое сходится;
  3) негативы: подмена шифртекста -> drop, replay -> drop;
  4) rekey (BAIKAL_WG_REKEY_S=2): новая сессия без потери пакетов.
"""
import os
import sys
import time

SERVER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SERVER)
os.environ.setdefault("BAIKAL_WG_REKEY_S", "2")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import wg_session  # noqa: E402


def main():
    ok = True
    wg_i = wg_session.WgLink("initiator", "GW", "GS", rekey_s=2.0,
                             log=lambda s: print("  [I]", s))
    wg_r = wg_session.WgLink("responder", "GS", "GW", rekey_s=0,
                             log=lambda s: print("  [R]", s))

    # 1) хендшейк
    print("[1] Хендшейк:")
    inits = wg_i.tick()
    assert inits and len(inits[0]) == 182, "нет Initiation"
    res = wg_r.feed(inits[0])
    assert res["kind"] == "session" and len(res["out"]) == 125, \
        "responder: %s" % res
    res2 = wg_i.feed(res["out"])
    assert res2["kind"] == "session", "initiator: %s" % res2
    assert wg_i.has_session() and wg_r.has_session(), "нет активных сессий"
    print("    OK: init=182Б, resp=125Б, сессии активны")

    # 2) трафик в обе стороны
    print("[2] Трафик (500 x 1316 Б, обе стороны):")
    for i in range(500):
        payload = bytes([i & 0xFF]) * 1316
        pkt = wg_i.seal(payload)
        assert pkt and pkt[0] == 4, "seal I->R"
        got = wg_r.open(pkt)
        assert got == payload, "open I->R #%d" % i
        pkt = wg_r.seal(payload[::-1])
        got = wg_i.open(pkt)
        assert got == payload[::-1], "open R->I #%d" % i
    print("    OK: 500+500 пакетов, содержимое сходится")

    # 3) негативы
    print("[3] Негативы:")
    pkt = bytearray(wg_i.seal(b"tamper-test"))
    pkt[30] ^= 1
    assert wg_r.open(bytes(pkt)) is None, "подмена пропущена"
    good = wg_i.seal(b"replay-me")
    assert wg_r.open(good) is not None
    assert wg_r.open(good) is None, "replay пропущен"
    print("    OK: подмена и replay отвергнуты")

    # 4) rekey у инициатора (rekey_s=2 c)
    print("[4] Rekey (инициатор, период 2 c):")
    time.sleep(2.2)
    inits = wg_i.tick()
    assert inits, "rekey не начат"
    res = wg_r.feed(inits[0])
    assert res["kind"] == "session", "rekey responder: %s" % res
    assert wg_i.feed(res["out"])["kind"] == "session", "rekey initiator"
    payload = b"after-rekey" * 100
    assert wg_r.open(wg_i.seal(payload)) == payload, "трафик после rekey"
    st_i, st_r = wg_i.status(), wg_r.status()
    print("    OK: сессий I=%d R=%d; rx_keypairs R=%d (grace)" %
          (st_i["sessions"], st_r["sessions"], st_r["rx_keypairs"]))
    assert st_i["sessions"] == 2 and st_r["sessions"] == 2

    print("STATS I:", st_i["stats"])
    print("STATS R:", st_r["stats"])
    print("REZULTAT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
