#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gwctl.py — протокол канала управления Шлюз <-> СШ ВНУТРИ WG-туннеля (№ 60).

По initialization_process.md шаг 11 и config_formats.md разд. 4 после
финализации прямой Socket 7 платы закрыт: «управление шлюзом — только
внутри туннеля» (architecture.md разд. 2 п. 3: команды, конфигурация,
телеметрия/логи).

Транспорт: payload WG type-4. Маркер первого байта 0xC2 отделяет
управляющие кадры от медиа (MPEG-TS начинается с 0x47, RTP — 0x80,
MGM-прототип — 0xC1). Аутентичность/целостность даёт сам WG (AEAD),
CRC не нужен.

Кадр: [0xC2][ver=1][type][seq u32 LE][len u16 LE][JSON utf-8]

Типы:
  шлюз -> СШ:  0x01 HELLO, 0x02 TELEMETRY, 0x03 LOG
  СШ -> шлюз:  0x10 CMD_PING, 0x11 CMD_STATUS, 0x12 CMD_RECONFIG
  ответы:      0x20 PONG (эхо seq), 0x21 STATUS, 0x22 ACK
"""
import json
import struct

MARK = 0xC2
VERSION = 1

T_HELLO = 0x01
T_TELEMETRY = 0x02
T_LOG = 0x03
T_CMD_PING = 0x10
T_CMD_STATUS = 0x11
T_CMD_RECONFIG = 0x12
T_PONG = 0x20
T_STATUS = 0x21
T_ACK = 0x22

HDR = struct.Struct("<BBBIH")           # mark, ver, type, seq u32, len u16
HDR_SIZE = HDR.size                     # 9
MAX_JSON = 1400                         # с запасом внутри 1472 (imu_max)

TYPE_NAMES = {
    T_HELLO: "HELLO", T_TELEMETRY: "TELEMETRY", T_LOG: "LOG",
    T_CMD_PING: "CMD_PING", T_CMD_STATUS: "CMD_STATUS",
    T_CMD_RECONFIG: "CMD_RECONFIG",
    T_PONG: "PONG", T_STATUS: "STATUS", T_ACK: "ACK",
}


def build(type_id, seq, payload=None):
    """Кадр gwctl: 8Б заголовок + JSON. payload — dict или None."""
    blob = b"" if not payload else json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(blob) > MAX_JSON:
        raise ValueError("gwctl: payload %d > %d Б" % (len(blob), MAX_JSON))
    return HDR.pack(MARK, VERSION, type_id, seq & 0xFFFFFFFF, len(blob)) + blob


def is_ctl(payload):
    """Расшифрованный payload — управляющий кадр? (первый байт == 0xC2)"""
    return bool(payload) and payload[0] == MARK and len(payload) >= HDR_SIZE


def parse(payload):
    """Кадр -> dict(type, type_name, seq, payload) или None (битый).

    Чужой ver/битая длина = None (молчаливый счётчик ошибок на вызывающем).
    """
    if not is_ctl(payload):
        return None
    mark, ver, type_id, seq, ln = HDR.unpack(payload[:HDR_SIZE])
    if ver != VERSION or HDR_SIZE + ln != len(payload) or ln > MAX_JSON:
        return None
    body = payload[HDR_SIZE:]
    try:
        obj = json.loads(body.decode("utf-8")) if ln else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return {"type": type_id, "type_name": TYPE_NAMES.get(type_id,
                                                           "0x%02X" % type_id),
            "seq": seq, "payload": obj}
