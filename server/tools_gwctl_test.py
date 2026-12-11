#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_gwctl_test.py — e2e тест канала управления Шлюз<->СШ внутри WG (№ 60).

In-process: GatewayServerCore + GatewayEmu на тестовых портах + sink-сокет
в роли приёмника. Проверяет:
  [1] кодек gwctl: roundtrip + битые кадры (ver/длина/JSON/короткий);
  [2] WG-сессия поднимается, СШ знает адрес шлюза;
  [3] HELLO доходит (периодика шлюза 2 с) с полями fw/crc/режимов;
  [4] TELEMETRY доходит (5 с) со счётчиками;
  [5] PING -> PONG (эхо seq);
  [6] CMD_STATUS -> STATUS;
  [7] CMD_RECONFIG buffer_kb=8 -> ACK ok, применился, CRC сменился;
  [8] OPERATIONAL через туннель ок; возврат в CONFIG -> отказ (status 5);
  [9] медиа форвардится приёмнику, а управляющие кадры — НЕТ;
  [10] в OPERATIONAL (passthrough=false) plain-медиа отбрасывается политикой.
"""
import json
import socket
import sys
import time

SERVER = __import__("os").path.dirname(__file__)
sys.path.insert(0, SERVER)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import board_config       # noqa: E402
import gwctl              # noqa: E402
import gateway_emu        # noqa: E402
import gateway_server_core  # noqa: E402

EMUP, GSP, SINKP = 5606, 5510, 5508
gateway_emu.LISTEN_PORT = EMUP
gateway_emu.DST_ADDR = ("127.0.0.1", GSP)
gateway_server_core.LISTEN_PORT = GSP
gateway_server_core.FWD_ADDR = ("127.0.0.1", SINKP)

FAILS = []


def check(cond, what):
    if cond:
        print("    ок: %s" % what)
    else:
        print("  FAIL: %s" % what)
        FAILS.append(what)


def wait_for(cond, timeout, step=0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(step)
    return False


def main():
    # ---------- [1] кодек ----------
    print("[1] Кодек gwctl: roundtrip + битые кадры")
    fr = gwctl.build(gwctl.T_TELEMETRY, 42, {"rx": 1, "drop": 2})
    p = gwctl.parse(fr)
    check(p and p["type"] == gwctl.T_TELEMETRY and p["seq"] == 42 and
          p["payload"] == {"rx": 1, "drop": 2} and
          p["type_name"] == "TELEMETRY", "roundtrip build/parse")
    check(gwctl.parse(b"\xc2") is None and
          gwctl.parse(b"\xc2\x01\x02") is None, "короткий кадр -> None")
    bad_ver = b"\xc2\x07\x02\x00" + b"\x00\x00\x00\x00"
    check(gwctl.parse(bad_ver) is None, "чужой ver -> None")
    bad_len = bytearray(fr)
    bad_len[7] = (bad_len[7] + 1) & 0xFF       # json_len +1
    check(gwctl.parse(bytes(bad_len)) is None, "несовпавшая длина -> None")
    bad_json = gwctl.HDR.pack(gwctl.MARK, gwctl.VERSION, gwctl.T_LOG,
                              1, 3) + b"\xff\xfe\xfa"
    check(gwctl.parse(bad_json) is None, "битый JSON -> None")
    check(not gwctl.is_ctl(b"\x47" + fr[1:]), "медиа 0x47 не ctl")

    # ---------- стенд ----------
    print("[2] Стенд: СШ :%d <- эмулятор :%d, sink :%d" % (GSP, EMUP, SINKP))
    board_config.save(board_config.DEFAULTS, author="gwctl_test")
    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", SINKP))
    sink.settimeout(0.5)
    gs = gateway_server_core.GatewayServerCore()
    e = gateway_emu.GatewayEmu()
    gs.start()
    e.start()
    try:
        ok = wait_for(lambda: e.wg.has_session() and
                      any(w.has_session() for w in gs.wg_links.values()), 20)
        check(ok, "WG-сессия установлена (обе стороны)")
        check(gs._gwctl["peer"] is not None, "СШ знает адрес шлюза")

        # ---------- [3] HELLO ----------
        print("[3] HELLO: периодика шлюза 2 с")
        check(wait_for(lambda: gs._gwctl["hello"] is not None, 12), "HELLO дошёл")
        h = gs._gwctl["hello"] or {}
        check(str(h.get("fw", "")).startswith("gateway_emu") and
              "cfg_crc32" in h and "dev_mode" in h, "поля HELLO")

        # ---------- [4] TELEMETRY ----------
        print("[4] TELEMETRY: периодика шлюза 5 с")
        check(wait_for(lambda: gs._gwctl["telemetry"] is not None, 20),
              "TELEMETRY дошёл")
        tel = gs._gwctl["telemetry"] or {}
        check(all(k in tel for k in ("rx", "tx", "drop", "buffer_kb",
                                     "busy_pct")), "поля TELEMETRY")

        # ---------- [5] PING -> PONG ----------
        print("[5] PING -> PONG (эхо seq)")
        seq = gs.gwctl_ping()
        check(isinstance(seq, int), "PING отправлен (seq=%r)" % seq)
        check(wait_for(lambda: (gs._gwctl["last_pong"] or {}).get("seq") == seq,
                       12), "PONG с эхо seq вернулся")

        # ---------- [6] CMD_STATUS -> STATUS ----------
        print("[6] CMD_STATUS -> STATUS")
        seq = gs.gwctl_status()
        ok = wait_for(lambda: ((gs._gwctl.get("last_cmd_reply") or {})
                               .get("seq") == seq and
                               gs._gwctl["last_cmd_reply"]["type"] == "STATUS"),
                      8)
        check(ok, "STATUS вернулся")
        stp = (gs._gwctl.get("last_cmd_reply") or {}).get("payload") or {}
        check("cfg_crc32" in stp and "buffer_kb" in stp and "rx" in stp,
              "поля STATUS")

        # ---------- [7] CMD_RECONFIG buffer_kb=8 ----------
        print("[7] CMD_RECONFIG: buffer_kb=8 -> ACK ok")
        crc_before = e.board_cfg.get("crc32")
        seq = gs.gwctl_reconfig({"board": {"buffer_kb": 8}})
        ok = wait_for(lambda: ((gs._gwctl.get("last_cmd_reply") or {})
                               .get("seq") == seq and
                               gs._gwctl["last_cmd_reply"]["type"] == "ACK"),
                      8)
        check(ok, "ACK вернулся")
        ack = (gs._gwctl.get("last_cmd_reply") or {}).get("payload") or {}
        check(ack.get("ok") is True and ack.get("cmd_seq") == seq, "ACK ok")
        check(e.buffer_kb == 8 and e.board_cfg.get("crc32") != crc_before,
              "конфиг применился (buffer_kb=8, CRC сменился)")

        # ---------- [8] демультиплекс: медиа -> приёмник, ctl — НЕТ ------
        print("[8] Демультиплекс: медиа -> приёмник, ctl-кадры -> нет")
        src = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        media = [b"\x47" + bytes([i % 256]) * 1311 for i in range(3)]
        fwd_before = gs.fwd
        for m in media:
            src.sendto(m, ("127.0.0.1", EMUP))
        got = []
        t0 = time.time()
        while len(got) < 3 and time.time() - t0 < 5:
            try:
                d, _a = sink.recvfrom(65536)
                got.append(d)
            except socket.timeout:
                pass
        check(len(got) == 3 and got == media, "медиа дошло до приёмника (3/3)")
        check(gs.fwd - fwd_before == 3, "СШ посчитал форвард")
        # дренаж: после медиа в приёмник не должно прийти ничего лишнего
        # (управляющие кадры, будь они форварднуты, всплыли бы здесь)
        extra = 0
        t0 = time.time()
        while time.time() - t0 < 1.5:
            try:
                sink.recvfrom(65536)
                extra += 1
            except socket.timeout:
                break
        check(extra == 0, "ctl-кадры приёмнику не форвардятся (лишних: %d)"
              % extra)

        # ---------- [8] OPERATIONAL через туннель; возврат в CONFIG — нет --
        print("[9] CMD_RECONFIG: OPERATIONAL ок; возврат в CONFIG запрещён")
        seq = gs.gwctl_reconfig(
            {"mode": {"passthrough_enabled": False, "dev_mode": False}})
        ok = wait_for(lambda: ((gs._gwctl.get("last_cmd_reply") or {})
                               .get("seq") == seq and
                               gs._gwctl["last_cmd_reply"]["type"] == "ACK"),
                      8)
        ack = (gs._gwctl.get("last_cmd_reply") or {}).get("payload") or {}
        check(ok and ack.get("ok") is True, "переход в OPERATIONAL (ACK ok)")
        check(e.dev_mode is False and e.passthrough_enabled is False,
              "шлюз в OPERATIONAL (dev_mode=false, passthrough=false)")
        seq = gs.gwctl_reconfig(
            {"mode": {"passthrough_enabled": True, "dev_mode": True}})
        ok = wait_for(lambda: ((gs._gwctl.get("last_cmd_reply") or {})
                               .get("seq") == seq and
                               gs._gwctl["last_cmd_reply"]["type"] == "ACK"),
                      8)
        ack = (gs._gwctl.get("last_cmd_reply") or {}).get("payload") or {}
        check(ok and ack.get("ok") is False and ack.get("status") == 5,
              "возврат в CONFIG отклонён (status 5)")
        check(e.dev_mode is False, "шлюз остался в OPERATIONAL")

        # ---------- [10] политика: plain в OPERATIONAL отбрасывается ------
        print("[10] OPERATIONAL: plain-датаграмма отбрасывается политикой")
        gs.set_policy(False)      # шаг 10: АРМ применяет политику к СШ
        plain_before = gs.plain_dropped
        fwd_before = gs.fwd
        src.sendto(b"\x47" + bytes(1311), ("127.0.0.1", GSP))  # СШ напрямую
        time.sleep(0.7)
        check(gs.fwd == fwd_before, "plain не форварднут")
        check(gs.plain_dropped == plain_before + 1,
              "plain посчитан как plain_dropped")

        # ---------- статистика gwctl в tick_stats ----------
        print("[11] tick_stats: секция gwctl")
        snap = gs.tick_stats()
        gw = snap.get("gwctl") or {}
        check(gw.get("peer") and gw.get("rx", 0) > 0 and gw.get("tx", 0) > 0,
              "секция gwctl заполнена (rx=%s tx=%s)" % (gw.get("rx"),
                                                        gw.get("tx")))
    finally:
        e.stop()
        gs.stop()
        sink.close()
        board_config.save(board_config.DEFAULTS, author="gwctl_restore")
        print("[+] board_config.json восстановлен в CONFIG (dev_mode=true)")

    print("RESULT: %s" % ("FAIL" if FAILS else "PASS"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())

