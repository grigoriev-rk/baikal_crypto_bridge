#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_apply_mode.py — apply конфига плате с заданным режимом (№ 70-M3):
  BAIKAL_APPLY_PASSTHROUGH=1/0  (по умолчанию 0 — боевой WG-режим)
  BAIKAL_APPLY_DEV=1/0          (по умолчанию 1 — канал Socket 7 открыт)
Несёт wg-поля: wg_port=5010, K_pub_GS из crypto/wg_keys.json.
"""
import json
import os
import socket
import sys
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envload
envload.load()
import gwcfg_pb

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

_wk = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "crypto", "wg_keys.json"), encoding="utf-8"))
HOST = os.environ.get("BAIKAL_CFG_TCP_HOST", "10.50.2.10")
PORT = int(os.environ.get("BAIKAL_CFG_TCP_PORT", "9999"))
passthrough = os.environ.get("BAIKAL_APPLY_PASSTHROUGH", "0") == "1"
dev_mode = os.environ.get("BAIKAL_APPLY_DEV", "1") == "1"

cfg = {
    "version": 1,
    # Боевая схема стенда: 10.50.x.x. Правка «схема хакатона 100.50.x.x»
    # полностью откатана (№ 80): WG-эндпоинт 100.50.2.100 вне подсети платы
    # 10.50.2.0/24 -> сетевой стек W5500 спамит ARP на шлюз 10.50.2.1,
    # sendto инициаций фейлится, WG не поднимается (te растёт, st:0).
    "self_eth1_ip": "10.50.1.10",
    "self_eth2_ip": "10.50.2.10",
    "mask": "255.255.255.0",
    "source": {"ip": "10.50.1.100", "port": 5006},
    "server": {"ip": "10.50.2.100", "port": 5010,
               "wg_port": int(os.environ.get("BAIKAL_APPLY_WG_PORT", "5010")),
               "wg_pub_key": _wk["GS"]["pub"]},
    "flow": {"channels": []},
    "mode": {"passthrough_enabled": passthrough, "dev_mode": dev_mode},
}
req = gwcfg_pb.frame(gwcfg_pb.encode_config(cfg))
s = socket.create_connection((HOST, PORT), timeout=8)
s.sendall(req)
acc = bytearray()


def _reader(n):
    """Читает ровно n байт из сокета (спека: плата не закрывает соединение)."""
    while len(acc) < n:
        chunk = s.recv(4096)
        if not chunk:
            raise ConnectionError("обрыв после %d Б" % len(acc))
        acc.extend(chunk)
    out = bytes(acc[:n])
    del acc[:n]
    return out


resp = gwcfg_pb.decode_response(gwcfg_pb.deframe(_reader))
s.close()
crc_req = zlib.crc32(req[4:-4]) & 0xFFFFFFFF
ok = resp.get("status") == 0 and resp.get("crc") == crc_req
print("apply: passthrough=%s dev_mode=%s -> status=%s crc_echo=%s -> %s"
      % (passthrough, dev_mode, resp.get("status"), resp.get("crc"),
         "OK" if ok else "MISMATCH"))
sys.exit(0 if ok else 2)
