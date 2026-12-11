import ctypes
import os

dll = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wg_bridge.dll")
lib = ctypes.CDLL(dll)
lib.gw_selftest.restype = ctypes.c_int
rc = lib.gw_selftest()

# дополнительно: GOST-вектор блочного шифра через DLL невозможен напрямую
# (нет экспорта блока) — MGM-roundtrip уже покрыт selftest (rc 0/-1/-2/-3)
open(r"c:\Users\Grigoryev\Documents\baikal_project\server\crst.txt", "w").write(
    "selftest rc=%d -> %s" % (rc, "OK" if rc == 0 else "FAIL"))
