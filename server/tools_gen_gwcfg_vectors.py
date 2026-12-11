#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_gen_gwcfg_vectors.py — генератор tests/vectors_gwcfg.h для нативного
теста C-кодека gwcfg.c (№ 58). Векторы производит ЗОЛОТОЙ python-кодек
gwcfg_pb.py: PY→C (ожидаемые значения и статусы) + фузз-таблица статусов.

Ограничение генератора: известные uint32-поля заполняются значениями
<= 0xFFFFFFFF (порт 2^33 python примет как bigint, C сузит — статус равен,
но вектор стал бы неоднозначным; для проверки СТАТУСОВ ограничение не нужно).

Запуск: python tools_gen_gwcfg_vectors.py  (из server/, пишет в tests/)
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gwcfg_pb  # noqa: E402

SEED = 58
N_FUZZ = 500
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "tests", "vectors_gwcfg.h")

CFG_FULL = {
    "version": 1,
    "source": {"ip": "10.50.1.100", "mac": "aabbccddeeff",
               "udp_port": 70000},
    "self_eth1_ip": "10.50.1.10",
    "self_eth2_ip": "10.50.2.10",
    "mask": "255.255.0.0",
    "server": {"ip": "192.168.7.3", "data_port": 5010, "wg_port": 51820,
               "wg_pub_key": "ab" * 32},
    "flow": {"mtu": 1500, "pps_limit": 300},
    "mode": {"passthrough_enabled": True, "dev_mode": True},
}

CFG_NOPPS = {
    "version": 1,
    "source": {"ip": "172.16.4.9", "udp_port": 1},
    "self_eth1_ip": "172.16.4.1",
    "self_eth2_ip": "172.16.4.2",
    "mask": "255.255.255.0",
    "server": {"ip": "8.8.4.4", "data_port": 65535, "wg_port": 12345},
    "flow": {"mtu": 576, "pps_limit": 0},
    "mode": {"passthrough_enabled": False, "dev_mode": True},
}

CFG_STRICT = {  # ловушка пустого submessage mode (оба false)
    "version": 1,
    "source": {"ip": "10.0.0.1", "udp_port": 5006},
    "self_eth1_ip": "10.0.0.10",
    "self_eth2_ip": "10.0.0.11",
    "mask": "255.0.0.0",
    "server": {"ip": "10.9.9.9", "data_port": 5007, "wg_port": 51820},
    "flow": {"mtu": 1500, "pps_limit": 0},
    "mode": {"passthrough_enabled": False, "dev_mode": False},
}


def status_of(blob):
    """Вердикт золотого кодека (0/1/2)."""
    try:
        gwcfg_pb.decode_config(blob)
        return 0
    except gwcfg_pb.GwcfgError as e:
        return e.status
    except Exception:
        return 2


def fuzz_blobs():
    """500 кривых/случайных кадров со статусами золотого кодека."""
    rng = random.Random(SEED)
    valid = gwcfg_pb.encode_config(CFG_FULL)
    blobs = []
    # 200 случайных
    for _ in range(200):
        blobs.append(bytes(rng.getrandbits(8)
                           for _ in range(rng.randint(0, 48))))
    # 150 мутаций валидного кадра
    for _ in range(150):
        b = bytearray(valid)
        kind = rng.randint(0, 3)
        if kind == 0 and len(b) > 2:                # бит-флип
            p = rng.randrange(len(b))
            b[p] ^= 1 << rng.randrange(8)
        elif kind == 1:                             # усечение
            b = b[:rng.randrange(len(b))]
        elif kind == 2:                             # приписка мусора
            b += bytes(rng.getrandbits(8)
                       for _ in range(rng.randint(1, 8)))
        else:                                       # подстановка байта
            p = rng.randrange(len(b))
            b[p] = rng.choice((0x00, 0xFF, 0x01, 0x02, 0x0A))
        blobs.append(bytes(b))
    # 150 структурных
    for _ in range(150):
        b = bytearray(valid)
        kind = rng.randint(0, 6)
        if kind == 0:                               # версия 0/2/3/120
            b[1] = rng.choice((0, 2, 3, 120))
        elif kind == 1:                             # чужой wire-type
            p = rng.randrange(len(b))
            b[p] = (b[p] & 0xF8) | rng.choice((3, 4, 6, 7))
        elif kind == 2:                             # поле 0 / неизвестное
            b = bytearray([rng.choice((0x00, 0x48, 0x78))]) + b[2:]
        elif kind == 3:                             # врёт LEN-длина
            for i in range(len(b) - 1):
                if b[i] == 0x12:                    # tag поля 2 (LEN)
                    b[i + 1] = rng.choice((0, 0x7F, 0xFF))
                    break
        elif kind == 4:                             # varint 10x0xFF
            p = rng.randrange(max(1, len(b) - 12))
            b = b[:p] + bytearray([0xFF] * 10 + [0x01]) + b[p + 2:]
        elif kind == 5:                             # port 0 / 0xFFFFFFFF
            b[-2:] = rng.choice((b"\x00\x00", b"\xff\xff"))
        else:                                       # дублирование скаляра
            b = b + bytes(valid[:4])
        blobs.append(bytes(b))
    return blobs


def hexline(blob, per=16, indent="    "):
    return ["%s%s," % (indent,
                       ",".join("0x%02X" % b for b in blob[i:i + per]))
            for i in range(0, len(blob), per)]


def main():
    out = []
    A = out.append
    A("/* Автосгенерировано server/tools_gen_gwcfg_vectors.py")
    A(" * (золотой кодек server/gwcfg_pb.py, seed=%d) — НЕ править руками." % SEED)
    A(" * PY->C: векторы значений + фузз-таблица статусов (№ 58). */")
    A("#pragma once")
    A("#include <stdint.h>")
    A("")
    A("typedef struct { uint16_t n; uint8_t status; const uint8_t *d; }")
    A("    gwcfg_fuzz_t;")
    A("")

    blobs = {
        "VEC_CFG_FULL": gwcfg_pb.encode_config(CFG_FULL),
        "VEC_CFG_NOPPS": gwcfg_pb.encode_config(CFG_NOPPS),
        "VEC_CFG_STRICT": gwcfg_pb.encode_config(CFG_STRICT),
        "VEC_CFG_MIN": b"\x08\x01",
        "VEC_CFG_EMPTY_MODE": bytes([0x08, 0x01, 0x42, 0x00]),
        "VEC_CFG_BAD_VERSION": bytes([0x08, 0x02]),
        "VEC_CFG_TRUNCATED": gwcfg_pb.encode_config(CFG_FULL)
        [:len(gwcfg_pb.encode_config(CFG_FULL)) // 2],
        "VEC_CFG_UNKNOWN_FIELD": bytes([0x08, 0x01, 0x48, 0x2A]),
        "VEC_CFG_WIRETYPE3": bytes([0x08, 0x01, 0x0B]),
        "VEC_CFG_FIELD0": bytes([0x00, 0x2A, 0x08, 0x01]),
        "VEC_CFG_REPEATED": bytes([0x08, 0x01, 0x12, 0x07, 0x18, 0xC8,
                                   0x01, 0x18, 0xD6, 0x86, 0x03]),
    }
    expect = {
        "VEC_CFG_FULL": 0, "VEC_CFG_NOPPS": 0, "VEC_CFG_STRICT": 0,
        "VEC_CFG_MIN": 0, "VEC_CFG_EMPTY_MODE": 0,
        "VEC_CFG_BAD_VERSION": 1, "VEC_CFG_TRUNCATED": 2,
        "VEC_CFG_UNKNOWN_FIELD": 2, "VEC_CFG_WIRETYPE3": 2,
        "VEC_CFG_FIELD0": 2, "VEC_CFG_REPEATED": 0,
    }
    for name, blob in blobs.items():
        got = status_of(blob)
        assert got == expect[name], (name, got, expect[name])
        A("static const uint8_t %s[] = {" % name)
        out.extend(hexline(blob))
        A("};")
        A("")

    # ---- ожидаемые значения VEC_CFG_FULL ----
    A("#define VEC_CFG_FULL_SRC_PORT 70000u")
    A("static const uint8_t VEC_CFG_FULL_SRC_MAC[] = "
      "{0xAA,0xBB,0xCC,0xDD,0xEE,0xFF};")
    A('#define VEC_CFG_FULL_SRC_IP "10.50.1.100"')
    A('#define VEC_CFG_FULL_ETH1 "10.50.1.10"')
    A('#define VEC_CFG_FULL_ETH2 "10.50.2.10"')
    A('#define VEC_CFG_FULL_MASK "255.255.0.0"')
    A('#define VEC_CFG_FULL_SRV_IP "192.168.7.3"')
    A("#define VEC_CFG_FULL_SRV_DATA 5010u")
    A("#define VEC_CFG_FULL_SRV_WG 51820u")
    A("#define VEC_CFG_FULL_MTU 1500u")
    A("#define VEC_CFG_FULL_PPS 300u")
    A("#define VEC_CFG_FULL_PASSTHROUGH 1")
    A("#define VEC_CFG_FULL_DEV 1")
    A("/* NOPPS: pps_limit отсутствует, passthrough=false, без mac/ключа */")
    A("#define VEC_CFG_NOPPS_PASSTHROUGH 0")
    A("#define VEC_CFG_NOPPS_DEV 1")
    A("#define VEC_CFG_NOPPS_SRC_PORT 1u")
    A("#define VEC_CFG_NOPPS_PPS 0u")
    A("#define VEC_CFG_NOPPS_MTU 576u")
    A("/* STRICT: пустое submessage mode -> оба флага false (ловушка proto3) */")
    A("#define VEC_CFG_STRICT_PASSTHROUGH 0")
    A("#define VEC_CFG_STRICT_DEV 0")
    A("/* REPEATED: последнее вхождение выигрывает */")
    A("#define VEC_CFG_REPEATED_SRC_PORT 50006u")
    A("")

    # ---- кадры ----
    frame_ok = gwcfg_pb.frame(blobs["VEC_CFG_FULL"])
    frame_bad = bytearray(frame_ok)
    frame_bad[6] ^= 0xFF
    A("static const uint8_t VEC_FRAME_OK[] = {")
    out.extend(hexline(frame_ok))
    A("};")
    A("static const uint8_t VEC_FRAME_BADCRC[] = {")
    out.extend(hexline(bytes(frame_bad)))
    A("};")
    A("#define VEC_FRAME_PAYLOAD_LEN %du" % len(blobs["VEC_CFG_FULL"]))
    A("")

    # ---- фузз ----
    fz = fuzz_blobs()
    A("#define VEC_FUZZ_N %du" % len(fz))
    for i, blob in enumerate(fz):
        A("static const uint8_t FUZZ_D%d[] = {" % i)
        out.extend(hexline(blob))
        A("};")
    A("static const gwcfg_fuzz_t VEC_FUZZ[VEC_FUZZ_N] = {")
    for i, blob in enumerate(fz):
        A("    {%du, %du, FUZZ_D%d}," % (len(blob), status_of(blob), i))
    A("};")
    A("")

    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out))
    st = [status_of(b) for b in fz]
    print("written:", os.path.normpath(OUT))
    print("fuzz blobs: %d (status0=%d status1=%d status2=%d)"
          % (len(fz), st.count(0), st.count(1), st.count(2)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

