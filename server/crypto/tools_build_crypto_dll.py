#!/usr/bin/env python3
"""
tools_build_crypto_dll.py — сборка server/crypto/wg_bridge.dll из исходников
прошивки (firmware/wg/*.c) через winlibs gcc из baikal_tools, затем
самопроверка из Python.

Криптокод СШ/эмулятора = криптокод будущей прошивки Core 1 (№ 36, № 39):
v2 добавляет хендшейк Noise IKpsk2-GOST + транспорт WG type 4.
"""
import ctypes
import glob
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", ".."))
WG = os.path.join(ROOT, "firmware", "wg")
CRYPTO = os.path.join(ROOT, "server", "crypto")
BT = os.path.expandvars(r"%LOCALAPPDATA%\baikal_tools")

SOURCES = ["wg_bridge.c", "kuznyechik.c", "kuznyechik_ls.c", "mgm.c",
           "streebog.c", "streebog_consts.c", "gost3410.c", "gost3410_params.c",
           "wg_handshake.c", "wg_transport.c", "wg_replay.c"]


def find_gcc():
    hits = glob.glob(os.path.join(BT, "winlibs", "**", "gcc.exe"),
                     recursive=True)
    if not hits:
        hits = glob.glob(os.path.join(BT, "**", "gcc.exe"), recursive=True)
    return hits[0] if hits else None


def build():
    gcc = find_gcc()
    if not gcc:
        print("FAIL: gcc не найден в baikal_tools")
        return 1
    dll = os.path.join(CRYPTO, "wg_bridge.dll")
    srcs = [os.path.join(WG, s) if s != "wg_bridge.c"
            else os.path.join(CRYPTO, s) for s in SOURCES]
    cmd = [gcc, "-O2", "-shared", "-static", "-DKUZ_LS_ENABLE", "-I" + WG] + srcs + ["-o", dll]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("FAIL: gcc rc=%d\n%s" % (r.returncode, r.stderr[-2000:]))
        return 1
    print("DLL: %s (%d Б)" % (dll, os.path.getsize(dll)))
    return 0


def selftest():
    dll = os.path.join(CRYPTO, "wg_bridge.dll")
    lib = ctypes.CDLL(dll)
    lib.gw_selftest.restype = ctypes.c_int
    rc = lib.gw_selftest()
    print("selftest MGM: rc=%d %s" % (rc, "OK" if rc == 0 else "FAIL"))
    lib.gw_hs_selftest.restype = ctypes.c_int
    rc2 = lib.gw_hs_selftest()
    print("selftest WG hs+transport: rc=%d %s" %
          (rc2, "OK" if rc2 == 0 else "FAIL (%d)" % rc2))
    return 0 if (rc == 0 and rc2 == 0) else 1


if __name__ == "__main__":
    rc = build()
    if rc == 0:
        rc = selftest()
    sys.exit(rc)