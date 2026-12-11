#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_gwctl_node_cross.py — кросс-проверка кадров протокольного ядра gwctl
на МК (№ 66) золотым python-кодеком: HELLO/TELEMETRY/PONG/STATUS/ACK-deny
из tests/out_gwctl (argv[1]) парсятся gwctl.parse и проверяются на ключи.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gwctl  # noqa: E402

CASES = [
    ("node_hello.bin", gwctl.T_HELLO, 4, None,   # счётчик общий: h1+h2+tel+h4
     {"fw": "v13-ctrl-staged", "dev_mode": 1, "passthrough_enabled": 1}),
    ("node_pong.bin", gwctl.T_PONG, 1234, None, {"echo": 777}),
    ("node_status.bin", gwctl.T_STATUS, 7, None,
     {"fw": "v13-ctrl-staged", "buffer_kb": 14, "cfg_crc32": "11223344",
      "dev_mode": 1}),
    ("node_ack_deny.bin", gwctl.T_ACK, 11, None,
     {"ok": 0, "status": 5, "cmd_seq": 11}),
]


def main():
    d = sys.argv[1] if len(sys.argv) > 1 else "out/gwctl"
    fails = 0
    for name, t, seq, _, keys in CASES:
        with open(os.path.join(d, name), "rb") as f:
            fr = gwctl.parse(f.read())
        if fr is None or fr["type"] != t or fr["seq"] != seq:
            print("  FAIL %s: parse/type/seq (%r)" % (name, fr))
            fails += 1
            continue
        p = fr["payload"] or {}
        for k, v in keys.items():
            if p.get(k) != v:
                print("  FAIL %s: %s=%r (ждали %r)" % (name, k, p.get(k), v))
                fails += 1
                break
        else:
            print("  ок %s (type=0x%02X seq=%d)" % (name, fr["type"],
                                                    fr["seq"]))
    print("RESULT: %s" % ("FAIL (%d)" % fails if fails else "PASS"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
