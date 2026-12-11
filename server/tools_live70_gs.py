#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_live70_gs.py — живая приёмка № 70: СШ = WG-ответчик на :5010,
ждёт Initiation от ПЛАТЫ (инициатор — МК, ключ из eFlash-рекорда).

Команды — через файл live70_cmd.txt (stdin недоступен у фоновой задачи):
  ping   -> core.gwctl_ping()        (PING в туннель, ждём PONG с эхо seq)
  dump   -> состояние: hs_ok/fail, wgctl hello/telemetry/last_pong
  quit   -> останов

Запуск: python tools_live70_gs.py   (лог -> live70_gs.log при фоновой задаче)
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envload
envload.load()
import gateway_server_core as gsc   # noqa: E402

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
CMD = os.path.join(SERVER_DIR, "live70_cmd.txt")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

core = gsc.GatewayServerCore()
print("allowlist: %s" % (core.allowlist_view,))
print("WG mode: %s (GS fp %s)" % (core.wg_mode, core._key_fp))
core.start()
print("СШ слушает :%d (WG-ответчик), жду Initiation от платы..."
      % gsc.LISTEN_PORT)

last_short = 0.0
while True:
    cmd = None
    if os.path.exists(CMD):
        try:
            with open(CMD, "r", encoding="utf-8") as f:
                cmd = f.read().strip()
            os.remove(CMD)
        except OSError:
            cmd = None
    if cmd == "ping":
        core.gwctl_ping()
        print("[%s] PING отправлен в туннель" % time.strftime("%H:%M:%S"))
    elif cmd == "dump":
        g = core._gwctl
        print("== dump %s ==" % time.strftime("%H:%M:%S"))
        print("rx=%s fwd=%s bytes_in=%s plain_dropped=%s hs_ok=%s hs_fail=%s "
              "auth_fail=%s dec_ok=%s links=%s"
              % (core.rx, core.fwd, core.bytes_in, core.plain_dropped,
                 core.hs_ok, core.hs_fail, core.auth_fail, core.dec_ok,
                 sorted(core.wg_links)))
        print("gwctl rx=%s tx=%s err=%s drop=%s" %
              (g["rx"], g["tx"], g["errors"], g["send_drop"]))
        print("hello:   %s" % (g["hello"],))
        print("telem:   %s" % (g["telemetry"],))
        print("pong:    %s" % (g["last_pong"],))
        print("reply:   %s" % (g["last_reply"],))
        for ts, text in list(core.events)[:8]:
            print("  ev: %s" % text)
    elif cmd == "quit":
        print("quit по команде")
        break
    if time.time() - last_short >= 3.0:
        last_short = time.time()
        g = core._gwctl
        print("[%s] hs_ok=%s hs_fail=%s gwctl rx=%s tx=%s hello=%s"
              % (time.strftime("%H:%M:%S"), core.hs_ok, core.hs_fail,
                 g["rx"], g["tx"], bool(g["hello"])))
    time.sleep(0.5)

core.stop()