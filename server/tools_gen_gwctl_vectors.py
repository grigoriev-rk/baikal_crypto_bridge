#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_gen_gwctl_vectors.py — генератор tests/vectors_gwctl.h для нативного
теста C-реализации gwctl (№ 60/62). Золотой кодек — server/gwctl.py.
PY->C: целевые кадры всех типов (валид/битые) + фузз-таблица вердиктов.

Запуск: python tools_gen_gwctl_vectors.py  (из server/, пишет в tests/)
"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gwctl  # noqa: E402

SEED = 62
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "tests", "vectors_gwctl.h")


def env_valid(blob):
    """Золотой вердикт по КОНВЕРТУ (зеркало C gwctl_parse).

    ВАЖНО (№ 62): python gwctl.parse() дополнительно валидирует JSON-тело
    и возвращает None на битый JSON; C-фреймер проверяет только конверт —
    JSON на плате валидирует consumer. Поэтому кросс-контракт вердиктов
    применяется к конверту (mark/ver/длина), а не к корректности JSON.
    """
    if len(blob) < gwctl.HDR_SIZE or blob[0] != gwctl.MARK \
            or blob[1] != gwctl.VERSION:
        return False
    ln = int.from_bytes(blob[gwctl.HDR_SIZE - 2:gwctl.HDR_SIZE], "little")
    return gwctl.HDR_SIZE + ln == len(blob) and ln <= gwctl.MAX_JSON


def env_read(blob):
    """Поля конверта без валидации JSON (полное зеркало C gwctl_parse)."""
    return {"type": blob[2],
            "seq": int.from_bytes(blob[3:7], "little"),
            "json_len": int.from_bytes(blob[7:9], "little")}


CASES = [
    ("HELLO", gwctl.T_HELLO, 7,
     {"fw": "gw-emul", "cfg_crc32": "1a2b3c4d", "uptime_s": 12,
      "dev_mode": True}),
    ("TELEMETRY", gwctl.T_TELEMETRY, 8,
     {"rx": 152, "tx": 152, "drop": 0, "buffer_kb": 14, "busy_pct": 3.2}),
    ("LOG", gwctl.T_LOG, 9, {"text": "конфиг применён"}),
    ("CMD_PING", gwctl.T_CMD_PING, 1, {"t": 1690000000}),
    ("CMD_STATUS", gwctl.T_CMD_STATUS, 2, {}),
    ("CMD_RECONFIG", gwctl.T_CMD_RECONFIG, 3,
     {"patch": {"board": {"buffer_kb": 8}}}),
    ("PONG", gwctl.T_PONG, 1, {"echo": 1690000000}),
    ("STATUS", gwctl.T_STATUS, 2,
     {"rx": 10, "tx": 5, "buffer_kb": 8, "cfg_crc32": "deadbeef"}),
    ("ACK_OK", gwctl.T_ACK, 3, {"ok": True, "crc32": "00aa11bb",
                                "cmd_seq": 3}),
    ("ACK_DENY", gwctl.T_ACK, 4, {"ok": False, "status": 5, "cmd_seq": 4}),
    ("EMPTY", gwctl.T_CMD_STATUS, 99, None),
    ("UNKNOWN_TYPE", 0x7F, 5, {"x": 1}),  # валидная структура, тип вне словаря
]
BAD_VER = gwctl.build(gwctl.T_HELLO, 1, None)[:1] + b"\x07" + \
    gwctl.build(gwctl.T_HELLO, 1, None)[2:]
BAD_LEN = bytes(bytearray(gwctl.build(gwctl.T_HELLO, 1, {"a": 1}))[:7] +
                bytearray([5]) +
                bytearray(gwctl.build(gwctl.T_HELLO, 1, {"a": 1}))[8:])
BAD = [
    ("BAD_VER", BAD_VER),
    ("SHORT", b"\xc2\x01\x02"),
    ("ONLY_MARK", b"\xc2"),
    ("LEN_MISMATCH", BAD_LEN),
    ("BAD_JSON", gwctl.HDR.pack(gwctl.MARK, gwctl.VERSION, gwctl.T_LOG,
                                1, 3) + b"\xff\xfe\xfa"),
    ("WRONG_MARK", b"\x47" + gwctl.build(gwctl.T_HELLO, 1, None)[1:]),
    ("TRUNCATED", gwctl.build(gwctl.T_TELEMETRY, 8, {"rx": 1})[:10]),
]


def fuzz(rng, valid):
    blobs = []
    for _ in range(150):
        blobs.append(bytes(rng.getrandbits(8)
                           for _ in range(rng.randint(0, 40))))
    for _ in range(150):
        b = bytearray(valid)
        k = rng.randint(0, 3)
        if k == 0 and len(b) > 2:
            p = rng.randrange(len(b))
            b[p] ^= 1 << rng.randrange(8)
        elif k == 1:
            b = b[:rng.randrange(len(b))]
        elif k == 2:
            b += bytes(rng.getrandbits(8) for _ in range(rng.randint(1, 6)))
        else:
            p = rng.randrange(len(b))
            b[p] = rng.choice((0x00, 0xFF, 0xC2, 0x47, 0x01))
        blobs.append(bytes(b))
    return blobs


def hexline(blob, per=16, indent="    "):
    return ["%s%s," % (indent,
                       ",".join("0x%02X" % b for b in blob[i:i + per]))
            for i in range(0, len(blob), per)]


def main():
    out = []
    A = out.append
    A("/* Автосгенерировано server/tools_gen_gwctl_vectors.py")
    A(" * (золотой кодек server/gwctl.py, seed=%d) — НЕ править руками." % SEED)
    A(" * PY->C: вердикты parse + поля валидных кадров. */")
    A("#pragma once")
    A("#include <stdint.h>")
    A("")
    A("typedef struct {")
    A("    const uint8_t *d; uint16_t n;")
    A("    uint8_t valid;             /* 1 = parse -> None (битый) */")
    A("    uint8_t type; uint32_t seq; uint16_t json_len;")
    A("} gwctl_vec_t;")
    A("")

    vecs = []
    for name, t, seq, payload in CASES:
        vecs.append((name, gwctl.build(t, seq, payload)))
    for name, blob in BAD:
        vecs.append((name, blob))
    for i, (name, blob) in enumerate(vecs):
        A("static const uint8_t GV_D%d[] = {" % i)
        out.extend(hexline(blob))
        A("};")
    A("")
    A("#define VEC_GWCTL_N %du" % len(vecs))
    A("static const gwctl_vec_t VEC_GWCTL[VEC_GWCTL_N] = {")
    for i, (name, blob) in enumerate(vecs):
        fr = env_read(blob) if env_valid(blob) else None
        if fr is None:
            A("    {GV_D%d, sizeof(GV_D%d), 1u, 0u, 0u, 0u}, /* %s */"
              % (i, i, name))
        else:
            A("    {GV_D%d, sizeof(GV_D%d), 0u, 0x%02Xu, %uu, %uu},"
              " /* %s */" % (i, i, fr["type"], fr["seq"],
                             fr["json_len"], name))
    A("};")
    A("")

    valid = gwctl.build(gwctl.T_TELEMETRY, 8, {"rx": 1, "drop": 2})
    fz = fuzz(random.Random(SEED), valid)
    for i, blob in enumerate(fz):
        A("static const uint8_t GF_D%d[] = {" % i)
        out.extend(hexline(blob))
        A("};")
    A("#define FUZZ_GWCTL_N %du" % len(fz))
    A("static const gwctl_vec_t FUZZ_GWCTL[FUZZ_GWCTL_N] = {")
    for i, blob in enumerate(fz):
        fr = env_read(blob) if env_valid(blob) else None
        if fr is None:
            A("    {GF_D%d, sizeof(GF_D%d), 1u, 0u, 0u, 0u}," % (i, i))
        else:
            A("    {GF_D%d, sizeof(GF_D%d), 0u, 0x%02Xu, %uu, %uu},"
              % (i, i, fr["type"], fr["seq"], fr["json_len"]))
    A("};")
    A("")

    # ожидаемые payload-словари для кросс-сверки C->PY живут в
    # server/tools_gwctl_cross.py
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out))
    nv = sum(1 for _, b in vecs if env_valid(b))
    nf = sum(1 for b in fz if env_valid(b))
    print("written:", os.path.normpath(OUT))
    print("vectors: %d (envelope-valid: %d)" % (len(vecs), nv))
    print("fuzz: %d (envelope-valid: %d)" % (len(fz), nf))
    return 0


if __name__ == "__main__":
    sys.exit(main())

