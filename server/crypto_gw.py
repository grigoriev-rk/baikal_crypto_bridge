#!/usr/bin/env python3
"""
crypto_gw.py — криптографический модуль тракта (Этап 2, software-прототип).

AEAD MGM на «Кузнечике» (ГОСТ Р 34.13) через wg_bridge.dll, собранную из
ИСХОДНИКОВ ПРОШИВКИ (firmware/wg/mgm.c + kuznyechik.c) — тот же код, что
встанет на Core 1 платы (development_history № 36).

Формат пакета (software-прототип Этапа 2):
    [1Б тип 0xC1][16Б nonce][шифртекст][16Б тег MGM]
    nonce = 8Б session_id (случайный при старте сессии) + 8Б counter (BE)
    AAD пуст (AAD введёт WG-транспорт на Этапе 3)
    типы != 0xC1 СШ пропускает как есть (задел: пакеты хендшейка WG)

Anti-replay на приёме: по session_id последний counter; строго возрастающий,
пакеты «назад» отбрасываются (replay_drop). Окно 2048 (wg_replay) — Этап 3.

Ключ: server/crypto/key.json {"key": hex64}; env BAIKAL_CRYPTO_KEY (64 hex)
имеет приоритет. При отсутствии файла ключ генерируется и сохраняется
(на Этапе 4 ключи раздаёт АРМ инициализации).
"""
import ctypes
import json
import os
import secrets
import struct
import threading

_CRYPTO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crypto")
KEY_PATH = os.path.join(_CRYPTO_DIR, "key.json")
DLL_PATH = os.path.join(_CRYPTO_DIR, "wg_bridge.dll")

PKT_TYPE = 0xC1
NONCE_SIZE = 16
TAG_SIZE = 16
HDR_SIZE = 1 + NONCE_SIZE          # тип + nonce
OVERHEAD = HDR_SIZE + TAG_SIZE     # всё, что добавляется к payload

_R = threading.Lock()
_lib = None
_key = None
_key_fp = None


def _load_lib():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL(DLL_PATH)
        lib.gw_seal.restype = ctypes.c_int
        lib.gw_seal.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                ctypes.c_char_p, ctypes.c_int,
                                ctypes.c_char_p, ctypes.c_int,
                                ctypes.c_char_p]
        lib.gw_open.restype = ctypes.c_int
        lib.gw_open.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                ctypes.c_char_p, ctypes.c_int,
                                ctypes.c_char_p, ctypes.c_int,
                                ctypes.c_char_p]
        lib.gw_selftest.restype = ctypes.c_int
        if lib.gw_selftest() != 0:
            raise RuntimeError("wg_bridge.dll selftest FAIL")
        # --- v2: хендшейк + транспорт; контексты — opaque-буферы ---
        lib.gw_hs_size.restype = ctypes.c_int
        lib.gw_hs_size.argtypes = []
        lib.gw_tr_kp_size.restype = ctypes.c_int
        lib.gw_tr_kp_size.argtypes = []
        _PTR = ctypes.c_char_p
        _U32P = ctypes.POINTER(ctypes.c_uint32)
        lib.gw_hs_init.restype = ctypes.c_int
        lib.gw_hs_init.argtypes = [_PTR, _PTR, _PTR, _PTR]
        lib.gw_hs_set_ephemeral.restype = None
        lib.gw_hs_set_ephemeral.argtypes = [_PTR, _PTR]
        lib.gw_hs_create_initiation.restype = ctypes.c_int
        lib.gw_hs_create_initiation.argtypes = [_PTR, ctypes.c_uint32, _PTR, _PTR]
        lib.gw_hs_consume_response.restype = ctypes.c_int
        lib.gw_hs_consume_response.argtypes = [_PTR, _PTR]
        lib.gw_hs_derive_keys.restype = ctypes.c_int
        lib.gw_hs_derive_keys.argtypes = [_PTR, _PTR, _PTR]
        lib.gw_hs_consume_initiation.restype = ctypes.c_int
        lib.gw_hs_consume_initiation.argtypes = [_PTR, _PTR, _PTR]
        lib.gw_hs_create_response.restype = ctypes.c_int
        lib.gw_hs_create_response.argtypes = [_PTR, ctypes.c_uint32, _PTR]
        lib.gw_tr_keypair_init.restype = ctypes.c_int
        lib.gw_tr_keypair_init.argtypes = [_PTR, _PTR, _PTR,
                                           ctypes.c_uint32, ctypes.c_uint32]
        lib.gw_tr_seal.restype = ctypes.c_int
        lib.gw_tr_seal.argtypes = [_PTR, _PTR, ctypes.c_size_t,
                                   _PTR, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
        lib.gw_tr_open.restype = ctypes.c_int
        lib.gw_tr_open.argtypes = [_PTR, _PTR, ctypes.c_size_t,
                                   _PTR, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t),
                                   ctypes.POINTER(ctypes.c_uint64)]
        lib.gw_zeroize.restype = None
        lib.gw_zeroize.argtypes = [_PTR, ctypes.c_int]
        # LS-таблицы «Кузнечика» (M5, x50): сгенерировать один раз на процесс
        lib.gw_tables_init.restype = ctypes.c_int
        lib.gw_tables_init.argtypes = []
        if lib.gw_tables_init() != 1:
            raise RuntimeError("LS tables init FAIL")
        lib.gw_hs_selftest.restype = ctypes.c_int
        if lib.gw_hs_selftest() != 0:
            raise RuntimeError("wg_bridge.dll hs selftest FAIL (%d)" %
                               lib.gw_hs_selftest())
        _lib = lib
    return _lib


def _load_key():
    """Ключ из env BAIKAL_CRYPTO_KEY или key.json; генерация при отсутствии."""
    global _key, _key_fp
    if _key is not None:
        return _key
    env = os.environ.get("BAIKAL_CRYPTO_KEY")
    if env and len(env) == 64:
        key = bytes.fromhex(env)
    elif os.path.exists(KEY_PATH):
        with open(KEY_PATH, "r", encoding="utf-8") as f:
            key = bytes.fromhex(json.load(f)["key"])
    else:
        key = secrets.token_bytes(32)
        with open(KEY_PATH, "w", encoding="utf-8") as f:
            json.dump({"key": key.hex(),
                       "note": "Этап 2 software-прототип; на Этапе 4 ключ "
                               "раздаёт АРМ инициализации"}, f, indent=2)
    if len(key) != 32:
        raise ValueError("ключ должен быть 32 байта (64 hex)")
    _load_lib()
    _key, _key_fp = key, key.hex()[:16]
    return _key


def key_fingerprint():
    _load_key()
    return _key_fp


def enabled():
    """Крипта активна, если DLL на месте и selftest прошёл."""
    try:
        _load_key()
        return True
    except Exception:
        return False


def seal(payload: bytes, session_id: bytes, counter: int) -> bytes:
    """[0xC1][nonce][ct][tag] из payload. counter — 8Б BE."""
    assert len(session_id) == 8
    nonce = session_id + struct.pack(">Q", counter)
    _load_key()
    dst = ctypes.create_string_buffer(len(payload) + TAG_SIZE)
    with _R:
        rc = _lib.gw_seal(_key, nonce, payload, len(payload), None, 0, dst)
    if rc != 0:
        raise RuntimeError("gw_seal rc=%d" % rc)
    return bytes([PKT_TYPE]) + nonce + dst.raw


def open_pkt(packet: bytes):
    """Разбор пакета -> (payload, session_id, counter) или None при отказе."""
    if len(packet) < OVERHEAD or packet[0] != PKT_TYPE:
        return None
    nonce = packet[1:1 + NONCE_SIZE]
    ct = packet[1 + NONCE_SIZE:]
    _load_key()
    dst = ctypes.create_string_buffer(len(ct) - TAG_SIZE)
    with _R:
        rc = _lib.gw_open(_key, nonce, ct, len(ct), None, 0, dst)
    if rc != 0:
        return None
    return dst.raw[:len(ct) - TAG_SIZE], nonce[:8], \
        struct.unpack(">Q", nonce[8:])[0]


class ReplayWindow:
    """Anti-replay: строго возрастающий counter на сессию (прототип).

    Полноценное окно 2048 (firmware/wg/wg_replay.c) — Этап 3; на loopback
    датаграммы не приходят задом наперёд, контроля «после последнего»
    достаточно, а нарушения считаются явно.
    """

    def __init__(self):
        self._last = {}   # session_id(bytes) -> counter
        self._lock = threading.Lock()

    def check_accept(self, session_id: bytes, counter: int) -> bool:
        with self._lock:
            last = self._last.get(session_id)
            if last is not None and counter <= last:
                return False
            self._last[session_id] = counter
            return True


def selftest():
    """Криптомодуль целиком: roundtrip, подмена, replay."""
    _load_key()
    sid = b"\x01" * 8
    pt = b"test-payload-" * 12
    pkt = seal(pt, sid, 1)
    out = open_pkt(pkt)
    assert out and out[0] == pt, "roundtrip FAIL"
    bad = bytearray(pkt)
    bad[20] ^= 1   # испортить шифртекст
    assert open_pkt(bytes(bad)) is None, "подмена не отвергнута"
    w = ReplayWindow()
    assert w.check_accept(sid, 1) and w.check_accept(sid, 2)
    assert not w.check_accept(sid, 2), "replay пропущен"
    return True