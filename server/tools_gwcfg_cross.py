#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_gwcfg_cross.py — кросс-верификация C->PY (№ 58).

Читает бинарники, записанные tests/test_gwcfg.exe в каталог argv[1]
(по умолчанию tools/out/gwcfg), и прогоняет через ЗОЛОТОЙ python-кодек:
  c_out_config_full.bin   -> decode OK, значения = тестовым константам;
  c_out_config_nopps.bin  -> decode OK, значения = NOPPS-константам;
  c_out_response.bin      -> decode_response OK, поля совпадают.

Реверсивная часть PY->C покрывается vectors_gwcfg.h внутри test_gwcfg.c.
Выход: 0 = OK, 1 = FAIL.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gwcfg_pb  # noqa: E402

FULL = {
    "src_ip": "10.50.1.100", "src_udp_port": 70000,
    "eth1": "10.50.1.10", "eth2": "10.50.2.10", "mask": "255.255.0.0",
    "srv_ip": "192.168.7.3", "data_port": 5010, "wg_port": 51820,
    "mtu": 1500, "pps": 300, "passthrough": True, "dev": True,
}
NOPPS = {
    "src_ip": "172.16.4.9", "src_udp_port": 1,
    "eth1": "172.16.4.1", "eth2": "172.16.4.2", "mask": "255.255.255.0",
    "srv_ip": "8.8.4.4", "data_port": 65535, "wg_port": 12345,
    "mtu": 576, "pps": 0, "passthrough": False, "dev": True,
}


def check_cfg(c, e, label, fails):
    def eq(cond, what):
        if not cond:
            print("  FAIL %s: %s" % (label, what))
            fails.append(what)
    eq(c["version"] == 1, "version")
    eq(c["source"]["ip"] == e["src_ip"], "src_ip (%r)" % c["source"]["ip"])
    eq(c["source"]["udp_port"] == e["src_udp_port"], "src_port")
    eq(c["self_eth1_ip"] == e["eth1"], "eth1")
    eq(c["self_eth2_ip"] == e["eth2"], "eth2")
    eq(c["mask"] == e["mask"], "mask")
    eq(c["server"]["ip"] == e["srv_ip"], "srv_ip")
    eq(c["server"]["data_port"] == e["data_port"], "data_port")
    eq(c["server"]["wg_port"] == e["wg_port"], "wg_port")
    eq(c["flow"]["mtu"] == e["mtu"], "mtu")
    eq(c["flow"].get("pps_limit", 0) == e["pps"], "pps")
    eq(c["mode"]["passthrough_enabled"] == e["passthrough"], "passthrough")
    eq(c["mode"]["dev_mode"] == e["dev"], "dev_mode")


def main():
    d = sys.argv[1] if len(sys.argv) > 1 else "out/gwcfg"
    fails = []

    def load(name):
        p = os.path.join(d, name)
        with open(p, "rb") as f:
            return f.read()

    print("[cross] full config")
    try:
        c = gwcfg_pb.decode_config(load("c_out_config_full.bin"))
    except Exception as e:
        c = None
        print("  FAIL: decode exception: %r" % e)
        fails.append("full decode")
    if c is not None:
        check_cfg(c, FULL, "full", fails)

    print("[cross] nopps config")
    try:
        c = gwcfg_pb.decode_config(load("c_out_config_nopps.bin"))
    except Exception as e:
        c = None
        print("  FAIL: decode exception: %r" % e)
        fails.append("nopps decode")
    if c is not None:
        check_cfg(c, NOPPS, "nopps", fails)

    print("[cross] response")
    try:
        r = gwcfg_pb.decode_response(load("c_out_response.bin"))
        # python-кодек отдаёт pub_key/fingerprint как hex-строки
        if r["status"] != 0 or r["crc"] != 0x11223344 or \
           r["build_id"] != "emu-gwcfg-stage4" or \
           r["pub_key"] != "ab" * 32 or \
           r["fingerprint"] != bytes(range(1, 9)).hex():
            print("  FAIL: поля response не совпали: %r" % r)
            fails.append("response fields")
    except Exception as e:
        print("  FAIL: decode_response exception: %r" % e)
        fails.append("response decode")

    if fails:
        print("RESULT: FAIL (%d)" % len(fails))
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
