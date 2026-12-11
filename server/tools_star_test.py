#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_star_test.py — e2e-тест мультипирной звезды СШ (№ 63).

Два шлюза-инициатора с РАЗНЫМИ ключевыми парами (GW-A, GW-B) подключаются
к одному СШ; их K_pub внесены во временный gs_config.json (allowlist).
Третий (GW-X) с ключом вне allowlist должен быть отклонён.

Проверки:
  [1] обе сессии установлены (перебор allowlist на responder'е)
  [2] wg_links СШ = 2, статистика пиров раздельная
  [3] медиа от обоих дошло до sink (расшифровано соответствующей сессией)
  [4] GW-X: hs_fail вырос, Response не вернулся (allowlist работает)
  [5] повторный Initiation A идёт в ту же сессию (rebind не плодит link'и)
"""
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

GS_PORT, SINK_PORT = 5520, 5528
TMP_CFG = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "star_test_gs_config.json")

results = []


def check(cond, msg):
    results.append(bool(cond))
    print("    %s: %s" % ("ок" if cond else "FAIL", msg))


def wait_for(fn, timeout=12):
    dl = time.time() + timeout
    while time.time() < dl:
        if fn():
            return True
        time.sleep(0.05)
    return fn()


def main():
    import gs_config
    import wg_session

    # --- ключи: файловая пара GS; новые пары A/B/X (не из файла) ---
    gs_keys = wg_session._load_keys()["GS"]
    a = wg_session.make_pair()
    b = wg_session.make_pair()
    x = wg_session.make_pair()

    # --- временный gs_config: allowlist A,B ---
    if os.path.exists(TMP_CFG):
        os.remove(TMP_CFG)
    old_path = gs_config.CFG_PATH
    gs_config.CFG_PATH = TMP_CFG
    gs_config.save({"version": 1, "peers": [
        {"name": "gw-a", "pub_key": a["pub"]},
        {"name": "gw-b", "pub_key": b["pub"]}]})
    os.environ["BAIKAL_GS_CONFIG"] = TMP_CFG
    try:
        run(a, b, x, gs_keys)
    finally:
        gs_config.CFG_PATH = old_path
        os.environ.pop("BAIKAL_GS_CONFIG", None)
        if os.path.exists(TMP_CFG):
            os.remove(TMP_CFG)

    good = sum(results)
    print("\nИТОГ: %d/%d PASS%s"
          % (good, len(results),
             "" if good == len(results) else "  <<< ЕСТЬ FAIL"))
    return 0 if good == len(results) else 1


def run(a, b, x, gs_keys):
    os.environ["BAIKAL_GS_PORT"] = str(GS_PORT)      # ДО импорта ядра:
    os.environ["BAIKAL_FWD_PORT"] = str(SINK_PORT)   # порты читаются на import
    import gateway_server_core as gsc
    import wg_session

    gs = gsc.GatewayServerCore()
    check(gs.gs_peers and len(gs.gs_peers) == 2,
          "allowlist загружен: %d пиров" % len(gs.gs_peers))
    gs.start()

    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", SINK_PORT))
    sink.settimeout(3)

    def make_init(keys):
        wg = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0,
                               own_keys=keys, remote_pub=gs_keys["pub"])
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        return wg, sk

    try:
        wg_a, sk_a = make_init(a)
        wg_b, sk_b = make_init(b)

        # [1] хендшейки обоих
        for wg, sk in ((wg_a, sk_a), (wg_b, sk_b)):
            for p in wg.tick():
                sk.sendto(p, ("127.0.0.1", GS_PORT))
            wait_for(lambda: wait_feed(wg, sk))
        check(wg_a.has_session() and wg_b.has_session(),
              "обе сессии установлены (перебор allowlist)")
        check(len(gs.wg_links) == 2,
              "wg_links СШ = %d" % len(gs.wg_links))

        # [3] медиа от обоих -> sink
        for wg, sk in ((wg_a, sk_a), (wg_b, sk_b)):
            pkt = wg.seal(b"\x47" + b"M" * 100)
            sk.sendto(pkt, ("127.0.0.1", GS_PORT))
        got = 0
        try:
            for _ in range(2):
                d, _ = sink.recvfrom(2048)
                if d.startswith(b"\x47"):
                    got += 1
        except socket.timeout:
            pass
        check(got == 2, "медиа от обоих дошло до sink (%d/2)" % got)
        time.sleep(0.3)
        addrs = [k for k in gs.peers if gs.peers[k]["packets"] > 0]
        check(len(addrs) == 2,
              "статистика пиров раздельная: %d адресов" % len(addrs))

        # [4] неавторизованный GW-X
        wg_x, sk_x = make_init(x)
        hs_fail_before = gs.hs_fail
        for p in wg_x.tick():
            sk_x.sendto(p, ("127.0.0.1", GS_PORT))
        time.sleep(0.7)
        check(not wg_x.has_session() and gs.hs_fail > hs_fail_before,
              "GW-X отклонён (ключа нет в allowlist)")

        # [5] повторный Initiation A — тот же link (без дублирования)
        n_links = len(gs.wg_links)
        wg_a.begin_handshake()
        for p in wg_a.tick():
            sk_a.sendto(p, ("127.0.0.1", GS_PORT))
        wait_for(lambda: True)
        time.sleep(0.4)
        check(len(gs.wg_links) == n_links,
              "повторный Initiation не плодит link'и (%d)" % len(gs.wg_links))
    finally:
        gs.stop()
        sink.close()


def wait_feed(wg, sk):
    """Получить Response (неблокирующий цикл для wait_for)."""
    sk.settimeout(0.05)
    try:
        d, _ = sk.recvfrom(2048)
    except (socket.timeout, ConnectionResetError, OSError):
        return False
    wg.feed(d)
    return wg.has_session()


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
