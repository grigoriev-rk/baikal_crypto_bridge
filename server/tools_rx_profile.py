#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_rx_profile.py — профилирование приёмного тракта СШ (№ 78).

Стадии:
  [1] DLL gw_tr_open «в вакууме»     — чистая крипта C (сессия кеширована)
  [2] WgLink.feed() поверх DLL       — + ctypes-клей/копии питона
  [3] Полный СШ (GatewayServerCore)  — + очередь/локи/сокеты/форвард (loopback)

Порты: BAIKAL_GS_PORT/BAIKAL_FWD_PORT (по умолчанию 5012/5013 — живой СШ
на :5010 не задевается). N пакетов: PROF_N (по умолчанию 500).
"""
import os
import sys
import time
import ctypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
os.environ.setdefault("BAIKAL_GS_PORT", "5012")
os.environ.setdefault("BAIKAL_FWD_PORT", "5013")

import socket
import threading
import wg_session
import gateway_server_core as gsc

N = int(os.environ.get("PROF_N", "500"))
# первый байт 0x47 (как у реального медиа-потока): 0xC2 в начале означал бы
# gwctl-управляющий кадр — СШ корректно не форвардит его приёмнику (урок
# первого прогона: fwd=498/500 и «17 пак/с» были артефактом бенча)
PAYLOAD = b"\x47" + bytes(range(256)) * 5 + bytes(35)   # 1316 Б, как медиа


def bench(name, fn, n=N):
    ts = []
    for i in range(n):
        t0 = time.perf_counter()
        fn(i)
        ts.append(time.perf_counter() - t0)
    ts.sort()
    avg = sum(ts) / len(ts) * 1000.0
    med = ts[len(ts) // 2] * 1000.0
    p95 = ts[int(len(ts) * 0.95)] * 1000.0
    print("%-28s avg %8.3f ms  med %8.3f  p95 %8.3f  -> ~%6.0f пак/с"
          % (name, avg, med, p95, 1000.0 / avg if avg else 0), flush=True)
    return avg


def handshake(ini, rsp):
    """Полный хендшейк ini(GW)<->rsp(GS); возвращает ini."""
    out = ini.tick()
    res = rsp.feed(out[0])
    assert res["kind"] == "session", res
    ini.feed(res["out"])
    assert ini.has_session() and rsp.has_session()
    return ini



def main():
    import crypto_gw
    lib = crypto_gw._load_lib()
    try:
        rc = lib.gw_tables_init()
        print("gw_tables_init rc=%d" % rc, flush=True)
    except AttributeError:
        pass
    print("hs_selftest rc=%d (0 = OK)" % lib.gw_hs_selftest(), flush=True)
    print("== профилирование RX-тракта СШ, N=%d, payload=%d Б ==" %
          (N, len(PAYLOAD)), flush=True)

    # --- [1] чистая DLL-крипта: gw_tr_open на готовых пакетах ---
    ini1 = handshake(wg_session.WgLink("initiator", "GW", "GS", rekey_s=0),
                     wg_session.WgLink("responder", "GS", "GW", rekey_s=0))
    pkts1 = [ini1.seal(bytes([i & 0xFF]) + PAYLOAD[1:]) for i in range(N)]
    # для open нужен recv-кейпар ОТВЕТЧИКА: второй хендшейк, kp из его WgLink
    ini_b = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0)
    rsp_b = wg_session.WgLink("responder", "GS", "GW", rekey_s=0)
    handshake(ini_b, rsp_b)
    kp_open = rsp_b._tx_kp
    pkts_b = [ini_b.seal(i.to_bytes(4, "big") + PAYLOAD[5:]) for i in range(N)]

    out = (ctypes.c_char * 2048)()
    olen = ctypes.c_size_t(0)
    ctr = ctypes.c_uint64(0)

    def dll_open(i):
        olen.value = 0
        rc = lib.gw_tr_open(kp_open, pkts_b[i], len(pkts_b[i]),
                            out, len(out), ctypes.byref(olen),
                            ctypes.byref(ctr))
        assert rc == 0, rc
    bench("[1] DLL gw_tr_open", dll_open, len(pkts_b))

    # --- [2] WgLink.feed (крипта + ctypes-клей + фрейминг) ---
    ini2 = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0)
    rsp2 = wg_session.WgLink("responder", "GS", "GW", rekey_s=0)
    handshake(ini2, rsp2)
    pkts2 = [ini2.seal(i.to_bytes(4, "big") + PAYLOAD[5:]) for i in range(N)]

    def feed_open(i):
        res = rsp2.feed(pkts2[i])
        assert res["kind"] == "data", res
    bench("[2] WgLink.feed()", feed_open, len(pkts2))

    # --- [3] полный СШ через сокеты (loopback) ---
    core = gsc.GatewayServerCore()
    core.start()
    gs_port = gsc.LISTEN_PORT
    fwd_port = gsc.FWD_PORT
    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", fwd_port))
    sink.settimeout(0.05)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    ini3 = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0)
    tx.settimeout(5.0)
    for pkt in ini3.tick():
        tx.sendto(pkt, ("127.0.0.1", gs_port))
    got = None
    try:
        got, _ = tx.recvfrom(2048)          # Response приходит на порт tx
    except socket.timeout:
        pass
    assert got is not None, "нет Response от СШ"
    ini3.feed(got)
    assert ini3.has_session()
    tx.settimeout(0.05)
    pkts3 = [ini3.seal(i.to_bytes(4, "big") + PAYLOAD[5:]) for i in range(N)]

    stop = threading.Event()
    rxn = [0]

    def drain():
        while not stop.is_set():
            try:
                sink.recvfrom(2048)
                rxn[0] += 1
            except socket.timeout:
                continue
            except OSError:
                break
    threading.Thread(target=drain, daemon=True).start()

    import cProfile
    import pstats
    pr = cProfile.Profile()
    t0 = time.perf_counter()
    pr.enable()
    for p in pkts3:
        tx.sendto(p, ("127.0.0.1", gs_port))
    t_send = time.perf_counter() - t0
    while core.fwd < N and time.perf_counter() - t0 < 30.0:
        time.sleep(0.01)
    pr.disable()
    wall = time.perf_counter() - t0
    stop.set()
    print("[3] полный СШ: отправка %d пак. за %.3f c (%.0f пак/с tx-темп), "
          "форвард %d/%d за %.3f c => сквозной потолок ~%.0f пак/с, "
          "принято приёмником %d"
          % (N, t_send, N / t_send if t_send else 0, core.fwd, N, wall,
             N / wall if wall else 0, rxn[0]), flush=True)
    print("    СШ счётчики: rx=%d fwd=%d fwd_err=%d auth_fail=%d replay=%d"
          % (core.rx, core.fwd, core.fwd_err, core.auth_fail,
             core.replay_drop), flush=True)
    st = pstats.Stats(pr)
    print("    --- cProfile top-10 по tottime (все потоки процесса) ---",
          flush=True)
    st.sort_stats("tottime").print_stats(10)
    core.stop()

    # --- [3b] inline-реплика воркера СШ (без очереди/потоков) ---
    ini4 = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0)
    rsp4 = wg_session.WgLink("responder", "GS", "GW", rekey_s=0)
    handshake(ini4, rsp4)
    pkts4 = [ini4.seal(i.to_bytes(4, "big") + PAYLOAD[5:]) for i in range(N)]
    fwd_addr = ("127.0.0.1", fwd_port)

    def worker_inline(i):
        res = rsp4.feed(pkts4[i])
        if res["kind"] == "data":
            sink.sendto(res["data"], fwd_addr)
    bench("[3b] inline: feed+sendto", worker_inline, len(pkts4))

    # --- [3c] очередь + поток-воркер (как в СШ) ---
    q = __import__("queue").SimpleQueue()
    done = threading.Event()
    cnt = [0]

    def worker_q():
        while not done.is_set():
            try:
                item = q.get(timeout=0.2)
            except Exception:
                continue
            res = rsp4.feed(item[2] if isinstance(item, tuple) else item)
            if res["kind"] == "data":
                sink.sendto(res["data"], fwd_addr)
            cnt[0] += 1
    th = threading.Thread(target=worker_q, daemon=True)
    th.start()
    t0 = time.perf_counter()
    for p in pkts4:
        q.put(("wg", None, p))
    while cnt[0] < N and time.perf_counter() - t0 < 30.0:
        time.sleep(0.01)
    wall = time.perf_counter() - t0
    done.set()
    print("[3c] очередь+поток: %d/%d пак. за %.3f c => ~%.0f пак/с"
          % (cnt[0], N, wall, cnt[0] / wall if wall else 0), flush=True)


if __name__ == "__main__":
    main()
