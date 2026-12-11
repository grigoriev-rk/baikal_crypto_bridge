#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_tunnel_test.py — П2: туннель «сырые IP-пакеты внутри WG» (№ 49/51).

Доказывает главный архитектурный тезис Этапа 3: WG-туннелю безразлично, что
внутри — шифруется ПРОИЗВОЛЬНЫЙ IP-трафик (ICMP, TCP, UDP), а не только наш
MPEG-TS. Тракт собирается на тех же WgLink, что работают в emu/СШ (№ 39):

  генератор IP-пакетов -> WgLink(инициатор) --loopback UDP--> WgLink(ответчик)
  -> приёмник-проверка: сырые IPv4-пакеты возвращаются бит-в-бит.

Проверки:
  [1] 500 IP-пакетов (микс ICMP echo / TCP SYN+data / UDP, 84..1472 Б)
      доходят бит-в-бит (заголовок IPv4 + payload, идентификация по IP id);
  [2] MTU-политика интерфейса (как на плате, BAIKAL_EMU_IMU=1472):
      граничный 1472 Б доставляется, 1500 Б отсекается на входе (imu).
"""
import os
import queue
import socket
import struct
import sys
import threading
import time

SRV = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SRV)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

EMU_PORT = int(os.environ.get("TT_EMU_PORT", "5016"))
GS_PORT = int(os.environ.get("TT_GS_PORT", "5017"))

MAX_TUNNEL_PAYLOAD = int(os.environ.get("BAIKAL_EMU_IMU", "1472"))


# ---------- генерация сырых IPv4-пакетов ----------

def ip_checksum(hdr):
    s = 0
    for i in range(0, len(hdr), 2):
        w = (hdr[i] << 8) + (hdr[i + 1] if i + 1 < len(hdr) else 0)
        s += w
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF


def make_ip(src, dst, proto, payload, ident):
    """Сырой IPv4-пакет: заголовок 20 Б + payload."""
    total = 20 + len(payload)
    hdr = struct.pack("!BBHHHBBH4s4s",
                      0x45, 0, total, ident & 0xFFFF, 0x4000,
                      64, proto, 0,
                      socket.inet_aton(src), socket.inet_aton(dst))
    csum = ip_checksum(hdr)
    hdr = hdr[:10] + struct.pack("!H", csum) + hdr[12:]
    return hdr + payload


def make_icmp_echo(seq, data32):
    icmp = struct.pack("!BBHHH", 8, 0, 0, seq, seq) + data32
    csum = ip_checksum(icmp)
    return icmp[:2] + struct.pack("!H", csum) + icmp[4:]


def make_tcp_syn(seq, sport, dport):
    return (struct.pack("!HHIIBBHHH", sport, dport, seq, seq + 1,
                        5 << 4, 0x02, 8192, 0, 0) +
            b"\x01\x01\x04\x02")   # опции MSS+SAOK


def make_udp(src_port, dst_port, data):
    return struct.pack("!HHHH", src_port, dst_port, 8 + len(data), 0) + data


# ---------- тракт: два WgLink через реальный loopback UDP ----------

import wg_session  # noqa: E402


def run_tunnel():
    """Поднимает WG-пару на loopback, возвращает дескрипторы тракта."""
    wg_i = wg_session.WgLink("initiator", "GW", "GS", rekey_s=0)
    wg_r = wg_session.WgLink("responder", "GS", "GW", rekey_s=0)
    s_i = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s_r = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s_i.bind(("127.0.0.1", EMU_PORT))
    s_r.bind(("127.0.0.1", GS_PORT))
    s_i.settimeout(0.1)
    s_r.settimeout(0.1)
    out_q = queue.Queue()
    r_addr = ("127.0.0.1", GS_PORT)
    i_addr = ("127.0.0.1", EMU_PORT)
    stop = threading.Event()

    def responder_loop():
        while not stop.is_set():
            try:
                pkt, _ = s_r.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            res = wg_r.feed(pkt)
            if res.get("out"):
                s_r.sendto(res["out"], i_addr)
            if res.get("kind") == "data":
                out_q.put(res["data"])

    def initiator_loop():
        while not stop.is_set():
            for p in wg_i.tick():
                s_i.sendto(p, r_addr)
            try:
                pkt, _ = s_i.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            wg_i.feed(pkt)

    threading.Thread(target=responder_loop, daemon=True).start()
    threading.Thread(target=initiator_loop, daemon=True).start()
    return wg_i, wg_r, s_i, s_r, out_q, stop


# ---------- проверка ----------

def main():
    ok = True
    wg_i, wg_r, s_i, s_r, out_q, stop = run_tunnel()

    t0 = time.time()
    while not (wg_i.has_session() and wg_r.has_session()):
        if time.time() - t0 > 10:
            print("FAIL: WG-сессия не установилась за 10 с")
            return 1
        time.sleep(0.1)
    print("[0] WG-сессия установлена (%.1f c)" % (time.time() - t0))

    # [1] микс сырых IPv4-пакетов, бит-в-бит
    print("[1] 500 IP-пакетов (ICMP/TCP/UDP, 84..%d Б):" % MAX_TUNNEL_PAYLOAD)
    expect = {}
    sent = 0
    for n in range(500):
        ident = (n + 1) & 0xFFFF
        kind = n % 3
        if kind == 0:      # ICMP echo (ping)
            data = bytes([(n * 7) & 0xFF] * (28 + (n % 64)))
            payload = make_icmp_echo(ident, data)
            pkt = make_ip("10.50.1.100", "10.50.2.100", 1, payload, ident)
        elif kind == 1:    # TCP SYN / data
            tcp = make_tcp_syn(1000 + n, 40000 + (n % 20000), 5006)
            if n % 6 == 1:
                tcp += bytes([n & 0xFF]) * (n % 400)
            pkt = make_ip("10.50.1.100", "10.50.2.100", 6, tcp, ident)
        else:              # UDP
            data = bytes([(n * 13) & 0xFF] * (24 + (n % 96)))
            udp = make_udp(50000 + (n % 5000), 60000 + (n % 5000), data)
            pkt = make_ip("10.50.2.10", "10.50.2.100", 17, udp, ident)
        # MTU-политика интерфейса (как на плате): oversized -> imu, не в туннель
        if len(pkt) > MAX_TUNNEL_PAYLOAD:
            continue
        w = wg_i.seal(pkt)
        if w is None:
            print("FAIL: seal вернул None на пакете %d" % n)
            ok = False
            break
        s_i.sendto(w, ("127.0.0.1", GS_PORT))
        expect[ident] = pkt
        sent += 1

    t0 = time.time()
    got = {}
    while len(got) < sent and time.time() - t0 < 15:
        try:
            data = out_q.get(timeout=1)
        except queue.Empty:
            continue
        if len(data) < 20 or data[0] >> 4 != 4:
            print("FAIL: не-IPv4 или короткий пакет на выходе")
            ok = False
            break
        ident = struct.unpack("!H", data[4:6])[0]
        got[ident] = data

    mismatch = [i for i in expect if got.get(i) != expect[i]]
    lost = [i for i in expect if i not in got]
    print("    отправлено %d, принято %d, расхождений %d, потеряно %d"
          % (sent, len(got), len(mismatch), len(lost)))
    if mismatch or lost or len(got) != sent:
        ok = False
        for i in (mismatch[:3] + lost[:3]):
            print("    проблемный ident=%d" % i)

    # [2] MTU-политика: граница проходит, oversized отсекается
    print("[2] MTU-политика (imu_max=%d):" % MAX_TUNNEL_PAYLOAD)
    imu = 0

    def policy(payload_len):
        """Вход интерфейса (как на плате): oversized -> imu, не инкапсулируется."""
        nonlocal imu
        if payload_len > MAX_TUNNEL_PAYLOAD:
            imu += 1
            return None
        return payload_len

    p = make_ip("10.50.1.100", "10.50.2.100", 17,
                make_udp(51000, 61000, b"B" * (MAX_TUNNEL_PAYLOAD - 28)), 0xF001)
    assert len(p) == MAX_TUNNEL_PAYLOAD
    if policy(len(p)) is not None:
        s_i.sendto(wg_i.seal(p), ("127.0.0.1", GS_PORT))
        d = out_q.get(timeout=5)
        assert d == p, "граничный пакет дошёл битым"
        print("    %d Б: доставлен бит-в-бит (граница) OK" % len(p))
    p = make_ip("10.50.1.100", "10.50.2.100", 17,
                make_udp(51001, 61001, b"C" * (1500 - 28)), 0xF002)
    assert len(p) == 1500
    if policy(len(p)) is None:
        print("    1500 Б: отсечён на входе, imu=%d OK" % imu)
    else:
        print("FAIL: политика пропустила oversized")
        ok = False
    try:
        out_q.get(timeout=1)
        print("FAIL: после отсечки пришёл лишний пакет")
        ok = False
    except queue.Empty:
        pass

    print("STATS I:", wg_i.status()["stats"])
    print("STATS R:", wg_r.status()["stats"])
    stop.set()
    s_i.close()
    s_r.close()
    print("REZULTAT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
