#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gwcfg_pb.py — кодек protobuf (proto3) GatewayConfig / ConfigResponse
(config_formats.md, разд. 2–3; Этап 4, запись № 58).

Только stdlib (без python-protobuf): компактный writer/reader, правила
ЗЕРКАЛЬНЫ к firmware/wg/gwcfg.c, чтобы вердикты АРМ и МК совпадали бит-в-бит:
  * версия схемы != 1 (или отсутствует -> proto3 default 0) -> status 1;
  * структурная ошибка/усечение/чужой wire-тип              -> status 2;
  * неизвестные поля пропускаются по wire-типу (семантика proto3);
  * последнее вхождение скаляра выигрывает (proto3);
  * порты хранятся как есть (uint32-поля схемы, без сужения в uint16).

IPv4 в fixed32: значение = int(dotted-quad) (10.50.1.10 -> 0x0A32010A),
на проводе — little-endian 4 Б (стандарт proto3 fixed32).

Кадр канала Socket 7 (TCP :9999; транспорт, не кодек):
  [len u32 LE][payload <= 1024 Б][crc32 u32 LE], crc = zlib.crc32(payload).
"""
import ipaddress
import struct
import zlib

MAX_CFG_BYTES = 1024            # лимит полезной нагрузки кадра (спец. разд. 5)
WT_VARINT, WT_I64, WT_LEN, WT_I32 = 0, 1, 2, 5


class GwcfgError(Exception):
    """Ошибка декодирования: .status == 1 (версия) или 2 (формат)."""

    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = int(status)


# ---------- примитивы IPv4 ----------

def ip_to_f32(s):
    return int(ipaddress.ip_address(s))


def f32_to_ip(v):
    return str(ipaddress.ip_address(int(v) & 0xFFFFFFFF))


# ---------- writer ----------

def _varint(n):
    n = int(n)
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _tag(field, wt):
    return _varint((field << 3) | wt)


def _vfield(field, n):
    return _tag(field, WT_VARINT) + _varint(n)


def _lfield(field, data):
    return _tag(field, WT_LEN) + _varint(len(data)) + bytes(data)


def _ffield(field, u32):
    return _tag(field, WT_I32) + struct.pack("<I", int(u32) & 0xFFFFFFFF)


def encode_config(cfg):
    """dict (форма board_config) -> protobuf GatewayConfig.

    Секции вне wire-схемы (board: buffer_kb/wg_rekey_s, generated_at,
    crc32/cfg_mac/author) в protobuf не попадают — это словарь АРМ/эмулятора.
    """
    out = bytearray()
    out += _vfield(1, cfg.get("version", 1))

    src = cfg.get("source", {})
    sub = bytearray()
    sub += _ffield(1, ip_to_f32(src.get("ip", "0.0.0.0")))
    mac = src.get("mac")
    if mac:
        sub += _lfield(2, bytes.fromhex(mac))
    sub += _vfield(3, src.get("udp_port", 0))
    out += _lfield(2, bytes(sub))

    out += _ffield(3, ip_to_f32(cfg["self_eth1_ip"]))
    out += _ffield(4, ip_to_f32(cfg["self_eth2_ip"]))
    out += _ffield(5, ip_to_f32(cfg["mask"]))

    srv = cfg.get("server", {})
    sub = bytearray()
    sub += _ffield(1, ip_to_f32(srv.get("ip", "0.0.0.0")))
    sub += _vfield(2, srv.get("data_port", 0))
    sub += _vfield(3, srv.get("wg_port", 0))
    key = srv.get("wg_pub_key")
    if key:
        sub += _lfield(4, bytes.fromhex(key))
    out += _lfield(6, bytes(sub))

    fl = cfg.get("flow", {})
    sub = bytearray()
    sub += _vfield(1, fl.get("mtu", 0))
    pl = int(fl.get("pps_limit", 0))
    if pl:
        sub += _vfield(2, pl)
    out += _lfield(7, bytes(sub))

    md = cfg.get("mode", {})
    sub = bytearray()
    if md.get("passthrough_enabled"):
        sub += _vfield(1, 1)
    if md.get("dev_mode"):
        sub += _vfield(2, 1)
    out += _lfield(8, bytes(sub))

    if len(out) > MAX_CFG_BYTES:
        raise ValueError("GatewayConfig %d Б > лимита %d"
                         % (len(out), MAX_CFG_BYTES))
    return bytes(out)


def encode_response(status, pub_key=b"", fingerprint=b"", crc=0,
                    build_id=b""):
    """ConfigResponse (шаги 5–8): status, ключ/отпечаток шлюза, эхо CRC."""
    out = bytearray()
    out += _vfield(1, int(status) & 0xFFFFFFFF)
    if pub_key:
        out += _lfield(2, pub_key)
    if fingerprint:
        out += _lfield(3, fingerprint)
    out += _ffield(4, int(crc) & 0xFFFFFFFF)
    if build_id:
        out += _lfield(5, build_id)
    return bytes(out)

# ---------- reader ----------

def _read_varint(buf, i):
    shift = 0
    res = 0
    while True:
        if i >= len(buf) or shift > 63:
            raise IndexError("varint обрезан")
        b = buf[i]
        i += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, i
        shift += 7


def _walk(buf):
    """Генератор (field, wire_type, value) с пропуском неизвестных полей."""
    i, n = 0, len(buf)
    while i < n:
        key, i = _read_varint(buf, i)
        field, wt = key >> 3, key & 7
        if field == 0:
            raise ValueError("номер поля 0")
        if wt == WT_VARINT:
            v, i = _read_varint(buf, i)
        elif wt == WT_I64:
            if i + 8 > n:
                raise IndexError("fixed64 обрезан")
            v = struct.unpack_from("<Q", buf, i)[0]
            i += 8
        elif wt == WT_LEN:
            ln, i = _read_varint(buf, i)
            if i + ln > n:
                raise IndexError("LEN обрезан")
            v = buf[i:i + ln]
            i += ln
        elif wt == WT_I32:
            if i + 4 > n:
                raise IndexError("fixed32 обрезан")
            v = struct.unpack_from("<I", buf, i)[0]
            i += 4
        else:
            raise ValueError("wire type %d" % wt)
        yield field, wt, v


def _endpoint(sub):
    ep = {}
    for field, wt, v in _walk(sub):
        if field == 1 and wt == WT_I32:
            ep["ip"] = f32_to_ip(v)
        elif field == 2 and wt == WT_LEN:
            ep["mac"] = bytes(v).hex()
        elif field == 3 and wt == WT_VARINT:
            ep["udp_port"] = v
        else:
            raise ValueError("endpoint: поле %d/тип %d" % (field, wt))
    return ep


def _server(sub):
    srv = {}
    for field, wt, v in _walk(sub):
        if field == 1 and wt == WT_I32:
            srv["ip"] = f32_to_ip(v)
        elif field == 2 and wt == WT_VARINT:
            srv["data_port"] = v
        elif field == 3 and wt == WT_VARINT:
            srv["wg_port"] = v
        elif field == 4 and wt == WT_LEN:
            srv["wg_pub_key"] = bytes(v).hex()
        else:
            raise ValueError("server: поле %d/тип %d" % (field, wt))
    return srv

# ---------- decode ----------

def decode_config(blob):
    """protobuf -> dict формы полей wire-схемы (patch для board_config.save).
    GwcfgError(1|2) — по правилам шапки модуля."""
    blob = bytes(blob)
    if len(blob) > MAX_CFG_BYTES:
        raise GwcfgError(2, "кадр %d Б > лимита %d"
                         % (len(blob), MAX_CFG_BYTES))
    cfg = {"version": 0}
    version_bad = False
    try:
        for field, wt, v in _walk(blob):
            if field == 1 and wt == WT_VARINT:
                cfg["version"] = v
                version_bad = v != 1
            elif field == 2 and wt == WT_LEN:
                cfg["source"] = _endpoint(v)
            elif field == 3 and wt == WT_I32:
                cfg["self_eth1_ip"] = f32_to_ip(v)
            elif field == 4 and wt == WT_I32:
                cfg["self_eth2_ip"] = f32_to_ip(v)
            elif field == 5 and wt == WT_I32:
                cfg["mask"] = f32_to_ip(v)
            elif field == 6 and wt == WT_LEN:
                cfg["server"] = _server(v)
            elif field == 7 and wt == WT_LEN:
                fl = {}
                for f2, w2, v2 in _walk(v):
                    if f2 == 1 and w2 == WT_VARINT:
                        fl["mtu"] = v2
                    elif f2 == 2 and w2 == WT_VARINT:
                        fl["pps_limit"] = v2
                    else:
                        raise ValueError("flow: поле %d/тип %d" % (f2, w2))
                cfg["flow"] = fl
            elif field == 8 and wt == WT_LEN:
                md = {}
                for f2, w2, v2 in _walk(v):
                    if f2 == 1 and w2 == WT_VARINT:
                        md["passthrough_enabled"] = bool(v2)
                    elif f2 == 2 and w2 == WT_VARINT:
                        md["dev_mode"] = bool(v2)
                    else:
                        raise ValueError("mode: поле %d/тип %d" % (f2, w2))
                cfg["mode"] = md
            else:
                raise ValueError("GatewayConfig: поле %d/тип %d"
                                 % (field, wt))
    except (IndexError, ValueError, struct.error) as e:
        raise GwcfgError(1 if version_bad else 2, "структура: %s" % e)
    if cfg["version"] != 1:
        raise GwcfgError(1, "version=%s (ожидается 1)" % cfg["version"])
    # proto3: отсутствующий bool = false. Пустой submessage mode (все флаги
    # false) декодируется в {} — дозаполняем false, ИНАЧЕ merge с DEFAULTS
    # платы молча вернул бы True/True (ловлено тестом № 58, фаза [7]).
    md = cfg.get("mode", {})
    md.setdefault("passthrough_enabled", False)
    md.setdefault("dev_mode", False)
    cfg["mode"] = md
    return cfg


def decode_response(blob):
    """ConfigResponse -> dict {status, pub_key, fingerprint, crc, build_id}."""
    blob = bytes(blob)
    res = {"status": 0, "pub_key": "", "fingerprint": "", "crc": 0,
           "build_id": ""}
    for field, wt, v in _walk(blob):
        if field == 1 and wt == WT_VARINT:
            res["status"] = v
        elif field == 2 and wt == WT_LEN:
            res["pub_key"] = bytes(v).hex()
        elif field == 3 and wt == WT_LEN:
            res["fingerprint"] = bytes(v).hex()
        elif field == 4 and wt == WT_I32:
            res["crc"] = v
        elif field == 5 and wt == WT_LEN:
            res["build_id"] = bytes(v).decode("utf-8", "replace")
        else:
            raise ValueError("ConfigResponse: поле %d/тип %d" % (field, wt))
    return res


# ---------- кадр канала Socket 7 ----------

def frame(payload):
    """[len u32 LE][payload][crc32 u32 LE]."""
    payload = bytes(payload)
    if not payload or len(payload) > MAX_CFG_BYTES:
        raise ValueError("размер кадра %d вне 1..%d"
                         % (len(payload), MAX_CFG_BYTES))
    return struct.pack("<I", len(payload)) + payload + \
        struct.pack("<I", zlib.crc32(payload) & 0xFFFFFFFF)


def deframe(read_exact):
    """Читает один кадр через callable read_exact(n); возвращает payload.
    GwcfgError(2) при плохой длине/CRC. Блокирующий — таймаут задаёт сокет."""
    hdr = read_exact(4)
    if len(hdr) != 4:
        raise GwcfgError(2, "заголовок кадра обрезан")
    (ln,) = struct.unpack("<I", hdr)
    if ln == 0 or ln > MAX_CFG_BYTES:
        raise GwcfgError(2, "длина кадра %d вне 1..%d" % (ln, MAX_CFG_BYTES))
    payload = read_exact(ln)
    if len(payload) != ln:
        raise GwcfgError(2, "payload обрезан")
    tail = read_exact(4)
    if len(tail) != 4:
        raise GwcfgError(2, "CRC кадра обрезан")
    (crc,) = struct.unpack("<I", tail)
    if crc != (zlib.crc32(payload) & 0xFFFFFFFF):
        raise GwcfgError(2, "CRC32 кадра не сошлась")
    return payload
