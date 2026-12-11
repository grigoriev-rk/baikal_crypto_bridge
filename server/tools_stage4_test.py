#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_stage4_test.py — тест конфиг-канала Socket 7 (Этап 4, № 58).

Без webgui и СШ: поднимает эмулятор (subprocess) и проверяет:
  [1] кодек protobuf: roundtrip, дефолты mode, статус 1 (версия), 2 (формат);
  [2] кадр: frame/deframe, порча payload -> CRC-ошибка;
  [3] Socket 7: валидный GatewayConfig -> status 0, эхо CRC32 == файлу,
      отпечаток == SHA-256(GW pub)[:8];
  [4] Socket 7: версия схемы 2 -> status 1;
  [5] Socket 7: порченый кадр -> status 2;
  [6] закрытие канала: конфиг dev_mode=false -> status 0, далее status 4;
  [7] политика эмулятора после apply (passthrough=false, OPERATIONAL);
  [8] восстановление CONFIG (board_config.json dev_mode=true) для рестарта.
"""
import json
import os
import subprocess
import sys
import time

SERVER = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SERVER)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import board_config      # noqa: E402
import gwcfg_pb          # noqa: E402
import gwcfg_channel     # noqa: E402 (константа порта)


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def tcp_roundtrip(payload_bytes):
    """Кадр -> Socket 7 -> кадр ответа (одиночный запрос-ответ)."""
    import socket
    s = socket.create_connection(("127.0.0.1", gwcfg_channel.TCP_PORT),
                                 timeout=6)
    s.sendall(gwcfg_pb.frame(payload_bytes))
    data = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
    s.close()
    pos = {"i": 0}

    def read_exact(n):
        out = data[pos["i"]:pos["i"] + n]
        pos["i"] += n
        return out

    return gwcfg_pb.decode_response(gwcfg_pb.deframe(read_exact))


def main():
    # ---------- [1] кодек ----------
    print("[1] Кодек protobuf: roundtrip + статусы ошибок")
    cfg = json.loads(json.dumps(board_config.DEFAULTS))
    cfg["source"]["udp_port"] = 70000          # uint32-поля без сужения
    cfg["server"]["wg_pub_key"] = "ab" * 32
    blob = gwcfg_pb.encode_config(cfg)
    back = gwcfg_pb.decode_config(blob)
    assert back["version"] == 1, back
    assert back["source"]["udp_port"] == 70000, back
    assert back["server"]["wg_pub_key"] == "ab" * 32, back
    assert back["self_eth1_ip"] == cfg["self_eth1_ip"], back
    assert back["mode"]["passthrough_enabled"] is True, back
    empty = gwcfg_pb.decode_config(b"\x08\x01")   # только version=1
    assert empty["mode"] == {"passthrough_enabled": False,
                             "dev_mode": False}, empty
    bad_v = gwcfg_pb.encode_config(dict(cfg, version=2))
    try:
        gwcfg_pb.decode_config(bad_v)
        fail("version=2 принят")
    except gwcfg_pb.GwcfgError as e:
        assert e.status == 1, e.status
    try:
        gwcfg_pb.decode_config(b"\x0a\x05\x01\x02")   # LEN обрезан
        fail("усечённый кадр принят")
    except gwcfg_pb.GwcfgError as e:
        assert e.status == 2, e.status
    print("    ок (roundtrip, uint32-порт, дефолты mode, status 1/2)")

    # ---------- [2] кадр ----------
    print("[2] Кадр: frame/deframe + контроль CRC32")
    wire = gwcfg_pb.frame(blob)
    assert wire[0] == len(blob) and wire[1] == 0, "len LE"
    pos = {"i": 0}

    def consume(n):
        out = wire[pos["i"]:pos["i"] + n]
        pos["i"] += n
        return out

    assert gwcfg_pb.deframe(consume) == blob
    corrupt = bytes(bytearray(wire[:6]) + bytearray([wire[6] ^ 0xFF]) +
                    bytearray(wire[7:]))
    try:
        gwcfg_pb.deframe(lambda n: corrupt[:n])   # не-потребляющий ок:
        fail("испорченный кадр принят")           # CRC всё равно не сойдётся
    except gwcfg_pb.GwcfgError as e:
        assert e.status == 2, e.status
    print("    ок (len LE, CRC32 ловит порчу)")

    # ---------- [3..8] живой Socket 7 против эмулятора ----------
    print("[3] Старт эмулятора (subprocess)...")
    board_config.save(board_config.DEFAULTS, author="stage4_test")  # CONFIG
    emu = subprocess.Popen(
        [sys.executable, "gateway_emu.py"], cwd=SERVER,
        stdout=open(os.path.join(SERVER, "stage4_emu.log"), "w"),
        stderr=subprocess.STDOUT)
    try:
        import urllib.request
        for _ in range(40):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:8086/api/stats", timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                continue
        else:
            fail("эмулятор не поднялся (stage4_emu.log)")

        print("[4] Socket 7: валидный GatewayConfig -> status 0")
        resp = tcp_roundtrip(blob)
        assert resp["status"] == 0, resp
        live = board_config.load()
        assert resp["crc"] == int(live["crc32"], 16), (resp, live["crc32"])
        import hashlib
        import wg_session
        pub = bytes.fromhex(wg_session._load_keys()["GW"]["pub"])
        assert resp["fingerprint"] == hashlib.sha256(pub).digest()[:8].hex()
        print("    crc=%08x fp=%s..." % (resp["crc"],
                                         resp["fingerprint"][:8]))

        print("[5] Socket 7: версия схемы 2 -> status 1")
        resp = tcp_roundtrip(gwcfg_pb.encode_config(dict(cfg, version=2)))
        assert resp["status"] == 1, resp

        print("[6] Socket 7: порченый кадр -> status 2")
        bad = bytearray(gwcfg_pb.frame(gwcfg_pb.encode_config(cfg)))
        bad[4] ^= 0xFF
        import socket
        s = socket.create_connection(
            ("127.0.0.1", gwcfg_channel.TCP_PORT), timeout=6)
        s.sendall(bytes(bad))
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        resp = gwcfg_pb.decode_response(gwcfg_pb.deframe(consume_of(data)))
        assert resp["status"] == 2, resp

        print("[7] Закрытие канала: dev_mode=false -> 0, затем status 4")
        strict = json.loads(json.dumps(cfg))
        strict["mode"] = {"passthrough_enabled": False, "dev_mode": False}
        resp = tcp_roundtrip(gwcfg_pb.encode_config(strict))
        assert resp["status"] == 0, resp
        resp = tcp_roundtrip(gwcfg_pb.encode_config(cfg))
        assert resp["status"] == 4, resp

        print("[8] Политика эмулятора после apply (OPERATIONAL)")
        with urllib.request.urlopen("http://127.0.0.1:8086/api/stats",
                                    timeout=3) as r:
            pol = json.load(r)["policy"]
        assert pol["passthrough_enabled"] is False and \
            pol["dev_mode"] is False, pol
        print("    passthrough=false, dev_mode=false — канал закрыт платой")
    finally:
        emu.terminate()
        time.sleep(1.0)
        board_config.save(board_config.DEFAULTS, author="stage4_restore")
        print("[+] board_config.json восстановлен в CONFIG (dev_mode=true);"
              " эмулятор при рестарте подхватит")

    print("RESULT: PASS")
    return 0


def consume_of(data):
    pos = {"i": 0}

    def read_exact(n):
        out = data[pos["i"]:pos["i"] + n]
        pos["i"] += n
        return out

    return read_exact


if __name__ == "__main__":
    sys.exit(main())

