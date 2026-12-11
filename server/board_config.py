#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
board_config.py — каноническая конфигурация шлюза (АРМ → плата/эмулятор/СШ).

JSON-прототип protobuf-схемы GatewayConfig (config_formats.md, разд. 2):
поля схемы 1–7 + блок mode (схемные поля 8–9) + целостность:

  {
    "version": 1,
    "generated_at": "...",
    "source":  {"ip": "10.50.1.100", "udp_port": 5006},
    "self_eth1_ip": "10.50.1.10",
    "self_eth2_ip": "10.50.2.10",
    "mask": "255.255.0.0",
    "server": {"ip": "127.0.0.1", "data_port": 5010, "wg_port": 5010},
    "flow": {"mtu": 1500, "pps_limit": 0},
    "mode": {"passthrough_enabled": true, "dev_mode": true},
    "board": {"buffer_kb": 14, "wg_rekey_s": 120},
    "crc32": "........",     // контроль целостности (шаг 5, ConfigResponse)
    "cfg_mac": "32 hex"      // имитовставка MGM «Кузнечик» (№ 43, задел Этапа 5)
  }

Семантика флагов (запрос от 22.11.2026, запись № 42):
  * passthrough_enabled=true  — шлюз пропускает незашифрованный UDP как есть
    (текущий отладочный режим Этапа 1);
  * passthrough_enabled=false — ТОЛЬКО защищённый WG-туннель: plain-датаграммы
    от шлюза к СШ отклоняются (не-plaintext-политика);
  * dev_mode=true  — конфиг-канал (Socket 7 в бою; HTTP :8086 в эмуляторе)
    остаётся открыт: конфиг можно править/перекидывать на ходу;
  * dev_mode=false — после применения конфига конфиг-канал ЗАКРЫВАЕТСЯ
    (боевой режим OPERATIONAL, initialization_process.md шаг 11); возврат
    в CONFIG — сервисная процедура (в прототипе: правка файла + рестарт).

Имитовставка cfg_mac (№ 43): MGM (ГОСТ 34.13) из wg_bridge.dll — ТЕХ ЖЕ
исходников, что прошивка Core 1. Ключ cfg_mac_key живёт в wg_keys.json
(в бою — eFlash-слот, раздаётся АРМ на шаге 1). Конфиг без верной cfg_mac
плата/СШ обязаны отклонить.
"""
import ctypes
import json
import os
import time
import zlib

CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "board_config.json")

DEFAULTS = {
    "version": 1,
    "generated_at": None,
    "source": {"ip": "10.50.1.100", "udp_port": 5006},
    "self_eth1_ip": "10.50.1.10",
    "self_eth2_ip": "10.50.2.10",
    "mask": "255.255.0.0",
    "server": {"ip": "127.0.0.1", "data_port": 5010, "wg_port": 5010},
    "flow": {"mtu": 1500, "pps_limit": 0},
    "mode": {"passthrough_enabled": True, "dev_mode": True},
    "board": {"buffer_kb": 14, "wg_rekey_s": 120},
}


def _merge(base, patch):
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            out[k] = _merge(base[k], v)
        else:
            out[k] = v
    return out


def crc32_of(cfg):
    """CRC32 канонической сериализации (без поля crc) — эхо в ConfigResponse."""
    clean = {k: v for k, v in cfg.items() if k != "crc32"}
    blob = json.dumps(clean, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    return "%08x" % (zlib.crc32(blob) & 0xffffffff)


# ---------- имитовставка конфига (№ 43, задел Этапа 5) ----------

_CFG_MAC_NONCE = b"\x00" * 15 + b"\x01"   # фикс. nonce: конфиг — не поток


def _cfg_mac_key():
    import wg_session
    keys = wg_session._load_keys()
    k = keys.get("cfg_mac_key")
    if not k:
        raise RuntimeError("cfg_mac_key отсутствует в wg_keys.json")
    return bytes.fromhex(k)


def _canon_blob(cfg, drop=("crc32", "cfg_mac")):
    clean = {k: v for k, v in cfg.items() if k not in drop}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def compute_mac(cfg):
    """Имитовставка MGM (16 Б -> 32 hex) от канонического JSON конфига.

    Тело конфига идёт как AD (аутентифицированные данные), plaintext пуст —
    тег аутентифицирует ровно содержимое конфига ключом cfg_mac_key."""
    lib = __import__("crypto_gw")._load_lib()
    blob = _canon_blob(cfg)
    key = _cfg_mac_key()
    dst = (ctypes.c_char * 16)()
    rc = lib.gw_seal(key, _CFG_MAC_NONCE, None, 0, blob, len(blob), dst)
    if rc != 0:
        raise RuntimeError("gw_seal(MAC) rc=%d" % rc)
    return bytes(dst).hex()


def verify_mac(cfg):
    """True, если cfg_mac конфига верна (или конфиг старого формата без MAC)."""
    mac = cfg.get("cfg_mac")
    if not mac:
        return True        # конфиги, созданные до № 43, не отвергаем
    try:
        return compute_mac(cfg) == mac
    except Exception:
        return False


def export_c_header(cfg):
    """C-заголовок с образом конфига для eFlash-слота (шаг заливки на плату).

    В бою плата читает слот и парсит тот же canonical JSON; CRC и MAC плата
    проверяет ДО применения (шаг 5 initialization_process.md)."""
    blob = json.dumps(cfg, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    lines = [
        "/* Автосгенерировано АРМ инициализации %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
        " * GatewayConfig -> eFlash-слот платы (прототип формата, № 43)",
        " * crc32 = %s   cfg_mac = %s" % (cfg.get("crc32"), cfg.get("cfg_mac")),
        " * Ключ проверки cfg_mac: cfg_mac_key (eFlash-слот ключей, шаг 1).",
        " */",
        "#pragma once",
        "#include <stdint.h>",
        "",
        "#define BAIKAL_CFG_LEN %du" % len(blob),
        "",
        "static const uint8_t baikal_cfg_json[BAIKAL_CFG_LEN] = {",
    ]
    for i in range(0, len(blob), 16):
        chunk = ", ".join("0x%02x" % b for b in blob[i:i + 16])
        lines.append("    %s," % chunk)
    lines += ["};", ""]
    return "\n".join(lines)


def validate(cfg):
    """Возвращает список ошибок (пустой = ок). Проверяем схему и диапазоны."""
    errs = []
    if int(cfg.get("version", 0)) != 1:
        errs.append("version != 1")
    for sec in ("source", "server", "flow", "mode", "board"):
        if not isinstance(cfg.get(sec), dict):
            errs.append("нет секции %s" % sec)
    mode = cfg.get("mode", {})
    for flag in ("passthrough_enabled", "dev_mode"):
        if not isinstance(mode.get(flag), bool):
            errs.append("mode.%s должен быть bool" % flag)
    kb = cfg.get("board", {}).get("buffer_kb", 14)
    if int(kb) not in (1, 2, 4, 8, 14, 16):
        errs.append("board.buffer_kb=%s вне допустимых (1/2/4/8/14/16)" % kb)
    srv = cfg.get("server", {})
    for f in ("ip", "data_port", "wg_port"):
        if f not in srv:
            errs.append("server.%s отсутствует" % f)
    return errs


def load():
    """Текущая конфигурация (файл поверх DEFAULTS); None, если файла нет."""
    if not os.path.exists(CFG_PATH):
        return None
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return _merge(DEFAULTS, cfg)
    except Exception:
        return None


def save(cfg, author="arm_init"):
    """Валидация + атомарная запись + CRC32 (эхо ConfigResponse, шаг 5)."""
    cfg = _merge(DEFAULTS, cfg)
    cfg["version"] = 1
    cfg["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    cfg["author"] = author
    errs = validate(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    cfg["cfg_mac"] = compute_mac(cfg)   # № 43: имитовставка до CRC
    cfg["crc32"] = crc32_of(cfg)
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    # № 62: Windows может кратковременно держать файл (AV-скан / читатель
    # процесса платы) — атомарный replace повторяем до 5 раз с паузой 40 мс.
    for attempt in range(5):
        try:
            os.replace(tmp, CFG_PATH)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.04)
    return cfg


def public_view(cfg):
    """Краткая форма для телеметрии (без адресных деталей)."""
    if not cfg:
        return None
    mode = cfg.get("mode", {})
    return {
        "version": cfg.get("version"),
        "crc32": cfg.get("crc32"),
        "generated_at": cfg.get("generated_at"),
        "passthrough_enabled": bool(mode.get("passthrough_enabled", True)),
        "dev_mode": bool(mode.get("dev_mode", True)),
        "buffer_kb": cfg.get("board", {}).get("buffer_kb"),
    }
