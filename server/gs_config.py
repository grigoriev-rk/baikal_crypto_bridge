#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gs_config.py — конфиг Сервера шлюза (№ 63): allowlist пиров WG-звезды.

Спека: config_formats.md разд. 4 (адаптация под прототип: priv_key/
listen_port опциональны — по умолчанию СШ берёт пару GS из wg_keys.json;
gs_config добавляет allowlist peers). ensure_peer() — шаг 9 АРМ.

Путь файла переопределяется env BAIKAL_GS_CONFIG (для тестов).
"""
import json
import os
import time

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.environ.get(
    "BAIKAL_GS_CONFIG", os.path.join(SERVER_DIR, "gs_config.json"))

DEFAULTS = {"version": 1, "wg": {}, "peers": [], "data": {}}


def load():
    """gs_config.json -> dict (мерж с DEFAULTS; None при отсутствии)."""
    if not os.path.exists(CFG_PATH):
        return None
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    cfg = {**DEFAULTS, **(d or {})}
    cfg["peers"] = list((d or {}).get("peers") or [])
    return cfg


def save(cfg):
    """Атомарная запись (с ретраем replace — ловушка Windows № 62)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    for attempt in range(5):
        try:
            os.replace(tmp, CFG_PATH)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.04)
    return cfg


def peer_pubkeys():
    """Список K_pub_GW (hex) из allowlist; [] если конфига нет."""
    cfg = load()
    if not cfg:
        return []
    out = []
    for p in cfg.get("peers") or []:
        pk = p.get("pub_key")
        if pk:
            out.append(pk)
    return out


def ensure_peer(pub_hex, name=None):
    """Шаг 9 АРМ: внести K_pub_GW в allowlist. Возвращает (cfg, added)."""
    cfg = load() or {**DEFAULTS}
    peers = cfg.setdefault("peers", [])
    for p in peers:
        if p.get("pub_key") == pub_hex:
            if name and not p.get("name"):
                p["name"] = name
                cfg = save(cfg)
            return cfg, False
    peers.append({"name": name or ("gw-%02d" % (len(peers) + 1)),
                  "pub_key": pub_hex})
    cfg = save(cfg)
    return cfg, True
