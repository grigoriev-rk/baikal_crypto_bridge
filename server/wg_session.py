#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wg_session.py — WG-сессия (Noise IKpsk2-GOST) поверх wg_bridge.dll v2.

Мост между software-трактом (эмулятор шлюза / СШ) и ГОТОВОЙ криптобиблиотекой
прошивки (firmware/wg/): хендшейк-машина, транспорт type 4 и окно anti-replay —
те же исходники, что встанут на Core 1 (№ 36/№ 39).

Роли:
  initiator (эмулятор шлюза) — сам начинает хендшейк, rekey-таймер;
  responder (СШ) — принимает Initiation в любой момент (как настоящий WG).

Ключи: crypto/wg_keys.json (аналог eFlash-слотов, key_management.md):
  {"GS": {"priv": hex64, "pub": hex66}, "GW": {...}, "psk": hex|null}
Генерируются при первом запуске (на Этапе 4 раздаёт АРМ инициализации).

Фрейминг: WG-транспорт не несёт длину payload (паддинг до 16) — перед seal
данные предваряются 2Б длиной BE; после open длина восстанавливается.

Seamless rekey: dict index->keypair; инициатор на rekey создаёт новую сессию,
ответчик держит старый кейпар до истечения grace — пакеты на границе rekey
не теряются.
"""
import ctypes
import json
import os
import secrets
import struct
import threading
import time

import crypto_gw

CRYPTO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crypto")
KEYS_PATH = os.path.join(CRYPTO_DIR, "wg_keys.json")

HS_INIT_SIZE = 182
HS_RESP_SIZE = 125
DEFAULT_REKEY_S = float(os.environ.get("BAIKAL_WG_REKEY_S", "120"))
RX_GRACE_S = 60.0          # сколько держать старый кейпар на приёме (rekey)
RETRY_S = 1.0              # повтор Initiation, если нет Response

# Типы WG-пакетов (первый байт; тип — u32 LE)
WG_TYPE_INIT = 1
WG_TYPE_RESP = 2
WG_TYPE_DATA = 4


def make_pair():
    """Новая ключевая пара (через DLL); {'priv': hex, 'pub': hex}."""
    lib = crypto_gw._load_lib()
    priv = secrets.token_bytes(32)
    pub = (ctypes.c_char * 33)()
    rc = lib.gw_pubkey_from_prv(priv, pub)
    if rc != 0:
        raise RuntimeError("gw_pubkey_from_prv rc=%d" % rc)
    return {"priv": priv.hex(), "pub": bytes(pub).hex()}


def _load_keys():
    """wg_keys.json; генерация пар GS/GW при отсутствии (через DLL).

    Также досоздаёт cfg_mac_key (ключ имитовставки GatewayConfig, № 43),
    если его ещё нет в существующем файле."""
    d = None
    if os.path.exists(KEYS_PATH):
        try:
            with open(KEYS_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            d = None
    if d is not None and "GS" in d and "GW" in d:
        if d.get("cfg_mac_key"):
            return d
        d["cfg_mac_key"] = secrets.token_bytes(32).hex()
        d["note"] = (d.get("note") or "") + \
            " | cfg_mac_key: имитовставка GatewayConfig (АРМ↔плата, № 43)"
        tmp = KEYS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2, ensure_ascii=False)
        os.replace(tmp, KEYS_PATH)
        return d

    d = {"GS": make_pair(), "GW": make_pair(), "psk": None,
         "cfg_mac_key": secrets.token_bytes(32).hex(),
         "note": "Аналог eFlash-слотов (прототип); Этап 4: ключи раздаёт АРМ. "
                 "cfg_mac_key: имитовставка GatewayConfig (№ 43)"}
    with open(KEYS_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    return d


def regenerate_keys():
    """Перегенерация пар GS/GW (АРМ, шаги 1/6 в прототипе).

    Файл wg_keys.json перезаписывается. Работающие процессы (эмулятор, СШ)
    держат ключи в памяти WgLink и применят новые после своего рестарта —
    АРМ предупреждает об этом оператора.
    """
    if os.path.exists(KEYS_PATH):
        os.remove(KEYS_PATH)
    return _load_keys()


class WgLink:
    """Одна сторона WG-туннеля-прототипа. Потокобезопасна (внутренний lock).

    Инициатор (эмулятор):
        wg = WgLink("initiator", "GW", "GS")
        for pkt in wg.tick(): send(pkt)        # Initiation + retries/rekey
        res = wg.feed(pkt_from_gs)             # Response -> kind="session"
        pkt = wg.seal(data)                    # None, пока сессии нет
    Ответчик (СШ):
        wg = WgLink("responder", "GS", "GW")
        res = wg.feed(init_from_gw)            # -> out=Response, kind="session"
        data = wg.open(wg_data_pkt)
    """

    def __init__(self, role, own_id, remote_id, rekey_s=None, log=None,
                 own_keys=None, remote_pub=None):
        assert role in ("initiator", "responder")
        self.role = role
        self.own_id, self.remote_id = own_id, remote_id
        self.rekey_s = DEFAULT_REKEY_S if rekey_s is None else float(rekey_s)
        self._log = log or (lambda s: None)
        self._lib = crypto_gw._load_lib()
        self._lock = threading.RLock()
        keys = _load_keys()
        # № 63: явные ключи (тесты звезды / allowlist-ответчик) имеют
        # приоритет над id-lookup'ом в wg_keys.json
        self._own = own_keys if own_keys is not None else keys[own_id]
        if remote_pub is not None:
            self._remote = {"pub": remote_pub}
        else:
            self._remote = keys[remote_id]
        self._psk = bytes.fromhex(keys["psk"]) if keys.get("psk") else None
        self._hs_size = self._lib.gw_hs_size()
        self._kp_size = self._lib.gw_tr_kp_size()
        self._hs = None                        # контекст хендшейка (инициатор)
        self._kp_by_index = {}                 # local_index -> (keypair, t)
        self._tx_kp = None                     # активный keypair отправки
        self._tx_index = None
        self._prev_rx = {}                     # старые кейпары (rekey grace)
        self._pending_init = None              # (init_bytes, our_index)
        self._pending_at = 0.0
        self._session_started = 0.0
        self._sessions = 0
        self.st = {"hs_ok": 0, "hs_fail": 0, "retries": 0, "rekeys": 0,
                   "sealed": 0, "opened": 0, "auth_fail": 0,
                   "replay_drop": 0, "pre_hs_drop": 0, "opened_prev": 0}

    # ---------- служебные ----------

    def _new_hs_ctx(self):
        buf = (ctypes.c_char * self._hs_size)()
        prv = bytes.fromhex(self._own["priv"])
        pub = bytes.fromhex(self._remote["pub"])
        rc = self._lib.gw_hs_init(buf, prv, pub, self._psk)
        if rc != 0:
            raise RuntimeError("wg_hs_init rc=%d" % rc)
        return buf

    def _derive(self, hs):
        send = (ctypes.c_char * 32)()
        recv = (ctypes.c_char * 32)()
        rc = self._lib.gw_hs_derive_keys(hs, send, recv)
        if rc != 0:
            raise RuntimeError("wg_hs_derive_keys rc=%d" % rc)
        return bytes(send), bytes(recv)

    def _make_keypair(self, send, recv, local_idx, remote_idx):
        kp = (ctypes.c_char * self._kp_size)()
        self._lib.gw_tr_keypair_init(kp, send, recv, local_idx, remote_idx)
        return kp

    # ---------- инициатор: хендшейк / rekey ----------

    def begin_handshake(self):
        """Новая попытка хендшейка (или rekey). Возвращает Initiation-пакет."""
        with self._lock:
            self._hs = self._new_hs_ctx()
            self._lib.gw_hs_set_ephemeral(self._hs, secrets.token_bytes(32))
            our_idx = secrets.randbits(31) + 1     # ненулевой u32
            ts = struct.pack(">Q", int(time.time())).ljust(12, b"\x00")
            msg = (ctypes.c_char * HS_INIT_SIZE)()
            rc = self._lib.gw_hs_create_initiation(self._hs, our_idx, ts, msg)
            if rc != 0:
                self.st["hs_fail"] += 1
                raise RuntimeError("create_initiation rc=%d" % rc)
            self._pending_init = (bytes(msg), our_idx)
            self._pending_at = time.time()
            return bytes(msg)

    def tick(self, now=None):
        """Что отправить сейчас (retries/rekey). Вызывать периодически (~0.5 с)."""
        now = now or time.time()
        out = []
        with self._lock:
            if self.role != "initiator":
                return out
            if self._pending_init is not None:
                if now - self._pending_at >= RETRY_S:
                    self.st["retries"] += 1
                    out.append(self.begin_handshake())
            elif self._tx_kp is None:
                out.append(self.begin_handshake())
            elif (self.rekey_s > 0 and
                  now - self._session_started >= self.rekey_s):
                self.st["rekeys"] += 1
                out.append(self.begin_handshake())
        return out

    # ---------- приём (обе роли) ----------

    def feed(self, pkt):
        """Входящий WG-пакет -> dict(kind, out, data, reason).

        kind: 'session' (хендшейк завершён; out — Response у ответчика),
              'data' (открытый payload), 'drop' (причина в reason).
        """
        if not pkt:
            return {"kind": "drop", "reason": "empty"}
        t = pkt[0]
        with self._lock:
            if t == WG_TYPE_INIT and len(pkt) >= HS_INIT_SIZE:
                return self._on_initiation(pkt[:HS_INIT_SIZE])
            if t == WG_TYPE_RESP and len(pkt) >= HS_RESP_SIZE:
                return self._on_response(pkt[:HS_RESP_SIZE])
            if t == WG_TYPE_DATA:
                return self._on_data(pkt)
            return {"kind": "drop", "reason": "type=%d" % t}

    def _on_initiation(self, msg):
        """Ответчик: Initiation -> Response; сессия готова."""
        if self.role != "responder":
            return {"kind": "drop", "reason": "init при роли инициатора"}
        hs = self._new_hs_ctx()
        self._lib.gw_hs_set_ephemeral(hs, secrets.token_bytes(32))
        ts_out = (ctypes.c_char * 12)()
        rc = self._lib.gw_hs_consume_initiation(hs, msg, ts_out)
        if rc != 0:
            self.st["hs_fail"] += 1
            self._log("WG: Initiation отклонён (rc=%d)" % rc)
            return {"kind": "drop", "reason": "init rc=%d" % rc}
        our_idx = secrets.randbits(31) + 1
        resp = (ctypes.c_char * HS_RESP_SIZE)()
        rc = self._lib.gw_hs_create_response(hs, our_idx, resp)
        if rc != 0:
            self.st["hs_fail"] += 1
            return {"kind": "drop", "reason": "response rc=%d" % rc}
        remote_idx = struct.unpack("<I", msg[4:8])[0]   # Sender из Initiation
        send, recv = self._derive(hs)
        kp = self._make_keypair(send, recv, our_idx, remote_idx)
        if self._tx_kp is not None and self._tx_index is not None:
            self._prev_rx[self._tx_index] = (self._tx_kp, time.time())
        self._kp_by_index[our_idx] = (kp, time.time())
        self._tx_kp, self._tx_index = kp, our_idx
        self._session_started = time.time()
        self._sessions += 1
        self.st["hs_ok"] += 1
        self._log("WG: сессия #%d установлена (init=%d, resp=%d)" %
                  (self._sessions, remote_idx, our_idx))
        return {"kind": "session", "out": bytes(resp), "data": None}

    def _on_response(self, msg):
        """Инициатор: Response -> ключи; сессия готова."""
        if self.role != "initiator":
            return {"kind": "drop", "reason": "resp при роли ответчика"}
        if self._pending_init is None or self._hs is None:
            return {"kind": "drop", "reason": "resp без Initiation"}
        rc = self._lib.gw_hs_consume_response(self._hs, msg)
        if rc != 0:
            self.st["hs_fail"] += 1
            self._log("WG: Response отклонён (rc=%d) — новая попытка" % rc)
            self._pending_init = None     # tick начнёт новую попытку
            return {"kind": "drop", "reason": "resp rc=%d" % rc}
        _, our_idx = self._pending_init
        remote_idx = struct.unpack("<I", msg[4:8])[0]   # Sender ответа
        send, recv = self._derive(self._hs)
        kp = self._make_keypair(send, recv, our_idx, remote_idx)
        if self._tx_kp is not None and self._tx_index is not None:
            self._prev_rx[self._tx_index] = (self._tx_kp, time.time())
        self._kp_by_index[our_idx] = (kp, time.time())
        self._tx_kp, self._tx_index = kp, our_idx
        self._session_started = time.time()
        self._sessions += 1
        self.st["hs_ok"] += 1
        self._pending_init = None
        self._hs = None
        self._log("WG: сессия #%d установлена (init=%d, resp=%d)" %
                  (self._sessions, our_idx, remote_idx))
        return {"kind": "session", "out": None, "data": None}

    def _on_data(self, pkt):
        idx = struct.unpack("<I", pkt[4:8])[0]
        entry = self._kp_by_index.get(idx) or self._prev_rx.get(idx)
        if entry is None:
            self.st["auth_fail"] += 1
            return {"kind": "drop", "reason": "нет keypair idx=%d" % idx}
        kp = entry[0]
        out = (ctypes.c_char * len(pkt))()
        olen = ctypes.c_size_t(0)
        ctr = ctypes.c_uint64(0)
        rc = self._lib.gw_tr_open(kp, pkt, len(pkt), out, len(pkt),
                                  ctypes.byref(olen), ctypes.byref(ctr))
        if rc == -5:
            self.st["replay_drop"] += 1
            return {"kind": "drop", "reason": "replay"}
        if rc != 0:
            self.st["auth_fail"] += 1
            return {"kind": "drop", "reason": "open rc=%d" % rc}
        raw = bytes(out)[:olen.value]
        if len(raw) < 2:
            self.st["auth_fail"] += 1
            return {"kind": "drop", "reason": "короткий фрейм"}
        n = struct.unpack(">H", raw[:2])[0]
        if n > len(raw) - 2:
            self.st["auth_fail"] += 1
            return {"kind": "drop", "reason": "битый фрейм"}
        self.st["opened"] += 1
        if idx in self._prev_rx:
            self.st["opened_prev"] += 1
            if time.time() - self._prev_rx[idx][1] > RX_GRACE_S:
                del self._prev_rx[idx]      # grace истёк
        return {"kind": "data", "out": None, "data": raw[2:2 + n]}

    # ---------- отправка данных ----------

    def seal(self, data):
        """Payload -> WG-пакет type 4 (или None, если сессии ещё нет)."""
        with self._lock:
            if self._tx_kp is None:
                self.st["pre_hs_drop"] += 1
                return None
            frame = struct.pack(">H", len(data)) + data
            pkt = (ctypes.c_char * (len(frame) + 64))()
            olen = ctypes.c_size_t(0)
            rc = self._lib.gw_tr_seal(self._tx_kp, frame, len(frame),
                                      pkt, len(pkt), ctypes.byref(olen))
            if rc != 0:
                self.st["auth_fail"] += 1
                return None
            self.st["sealed"] += 1
            return bytes(pkt)[:olen.value]

    def open(self, pkt):
        """Совместимость: WG-пакет -> payload или None."""
        return self.feed(pkt).get("data")

    # ---------- статус ----------

    def status(self):
        with self._lock:
            return {
                "role": self.role,
                "sessions": self._sessions,
                "active": self._tx_kp is not None,
                "pending_hs": self._pending_init is not None,
                "session_age_s": round(time.time() - self._session_started, 1)
                                 if self._tx_kp is not None else None,
                "rekey_in_s": round(max(0.0, self.rekey_s -
                                        (time.time() - self._session_started)), 1)
                              if (self._tx_kp is not None and self.rekey_s > 0)
                              else None,
                "rx_keypairs": len(self._kp_by_index) + len(self._prev_rx),
                "own_fp": self._own["pub"][:8],
                "remote_fp": self._remote["pub"][:8],
                "stats": dict(self.st),
            }

    def has_session(self):
        with self._lock:
            return self._tx_kp is not None

