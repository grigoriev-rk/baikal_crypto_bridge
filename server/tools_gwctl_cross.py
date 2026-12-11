#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_gwctl_cross.py — кросс-верификация C->PY для gwctl (№ 62).

Кадры, собранные нативным тестом tests/test_gwctl.exe (JSON-билдер C),
читаются из каталога argv[1] и прогоняются через ЗОЛОТОЙ server/gwctl.py:
тип/seq/JSON-payload обязаны совпасть с ожидаемыми. PY->C-сторона
(вердикты/поля) покрыта vectors_gwctl.h внутри теста.
"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gwctl  # noqa: E402

EXPECT = [
    ("c_out_gwctl_hello.bin", gwctl.T_HELLO, 7,
     {"fw": "gw-emul", "cfg_crc32": "1a2b3c4d", "uptime_s": 12,
      "dev_mode": 1}),
    ("c_out_gwctl_telemetry.bin", gwctl.T_TELEMETRY, 8,
     {"rx": 152, "tx": 152, "drop": 0, "buffer_kb": 14}),
    ("c_out_gwctl_cmd_ping.bin", gwctl.T_CMD_PING, 1, {"t": 1690000000}),
    ("c_out_gwctl_pong.bin", gwctl.T_PONG, 1, {"echo": 1690000000}),
    ("c_out_gwctl_status.bin", gwctl.T_STATUS, 2,
     {"rx": 10, "tx": 5, "buffer_kb": 8, "cfg_crc32": "deadbeef"}),
]


def main():
    d = sys.argv[1] if len(sys.argv) > 1 else "out/gwctl"
    fails = []
    for name, t, seq, payload in EXPECT:
        with open(os.path.join(d, name), "rb") as f:
            blob = f.read()
        fr = gwctl.parse(blob)
        if fr is None:
            print("  FAIL %s: золотой parse -> None" % name)
            fails.append(name)
            continue
        # python-зеркало отдаёт payload уже разобранным объектом
        got = fr["payload"]
        if fr["type"] != t or fr["seq"] != seq or got != payload:
            print("  FAIL %s: type=%s seq=%s payload=%r (ждали type=%s "
                  "seq=%s %r)" % (name, fr["type"], fr["seq"], got,
                                  t, seq, payload))
            fails.append(name)
        else:
            print("  ок %s (type=0x%02X seq=%d)" % (name, fr["type"],
                                                    fr["seq"]))
    if fails:
        print("RESULT: FAIL (%d)" % len(fails))
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
