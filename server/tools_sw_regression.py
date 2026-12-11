#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_sw_regression.py — единый софт-регресс (№ 60): одна команда перед
коммитом и обязательно перед приездом платы. Запускает:
  [1] tools_selfcheck.py    — DLL-крипта (MGM+WG), WG-сессия, envload;
  [2] tools_stage4_test.py  — конфиг-канал Socket 7 (8 фаз, живой TCP);
  [3] tools_gwctl_test.py   — канал управления внутри туннеля (11 фаз);
  [4] tests/test_gwcfg.exe + tools_gwcfg_cross.py — кросс-приёмка C↔PY
      (если нативный тест собран winlibs-gcc, иначе шаг помечается SKIP).

Требует свободных портов стенда (этап [2] поднимает эмулятор на
UDP :5006 / TCP :9999 / HTTP :8086) — панелей стенда быть не должно.
Выход: 0 = все PASS, 1 = есть FAIL.
"""
import os
import subprocess
import sys

SERVER = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SERVER)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def run(name, cmd, cwd):
    print("\n=== [%s] %s" % (name, " ".join(cmd)))
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}  # кириллица в пайпе
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    out = (p.stdout or "").strip().splitlines()
    shown = set()
    for i, line in enumerate(out):            # все FAIL-строки с контекстом
        if "FAIL" in line and i not in shown:
            for j in range(max(0, i - 1), min(len(out), i + 2)):
                if j not in shown:
                    print("  " + out[j])
                    shown.add(j)
    for line in out[-3:]:                     # плюс хвост (RESULT/итоги)
        if line not in shown:
            print("  " + line)
    if p.returncode != 0 and p.stderr:
        for line in p.stderr.strip().splitlines()[-4:]:
            print("  [err] " + line)
    ok = p.returncode == 0
    print("  -> %s (rc=%d)" % ("PASS" if ok else "FAIL", p.returncode))
    return ok



def main():
    res = []
    res.append(run("selfcheck", [sys.executable, "tools_selfcheck.py"],
                   SERVER))
    res.append(run("stage4", [sys.executable, "tools_stage4_test.py"],
                   SERVER))
    res.append(run("gwctl", [sys.executable, "tools_gwctl_test.py"], SERVER))
    res.append(run("star", [sys.executable, "tools_star_test.py"], SERVER))

    exe = os.path.join(ROOT, "tests", "test_gwcfg.exe")
    if os.path.exists(exe):
        out = os.path.join(ROOT, "tests", "out_gwcfg")
        os.makedirs(out, exist_ok=True)
        res.append(run("gwcfg-native", [exe, out], ROOT))
        res.append(run("gwcfg-cross",
                       [sys.executable, "tools_gwcfg_cross.py", out], SERVER))
    else:
        print("\n=== [gwcfg-native+cross] SKIP: tests/test_gwcfg.exe не "
              "собран (winlibs-gcc, правило в tests/Makefile)")

    exe = os.path.join(ROOT, "tests", "test_gwctl.exe")
    if os.path.exists(exe):
        out = os.path.join(ROOT, "tests", "out_gwctl")
        os.makedirs(out, exist_ok=True)
        res.append(run("gwctl-native", [exe, out], ROOT))
        res.append(run("gwctl-cross",
                       [sys.executable, "tools_gwctl_cross.py", out], SERVER))
    else:
        print("\n=== [gwctl-native+cross] SKIP: tests/test_gwctl.exe не "
              "собран (winlibs-gcc, правило в tests/Makefile)")

    exe = os.path.join(ROOT, "tests", "test_gwctl_node.exe")
    if os.path.exists(exe):
        out = os.path.join(ROOT, "tests", "out_gwctl")
        res.append(run("gwctl-node-native", [exe, out], ROOT))
        res.append(run("gwctl-node-cross",
                       [sys.executable, "tools_gwctl_node_cross.py", out],
                       SERVER))
    else:
        print("\n=== [gwctl-node-native+cross] SKIP: tests/test_gwctl_node."
              "exe не собран (winlibs-gcc, правило в tests/Makefile)")

    exe = os.path.join(ROOT, "tests", "test_slots.exe")
    if os.path.exists(exe):
        out = os.path.join(ROOT, "tests", "out_slots")
        os.makedirs(out, exist_ok=True)
        res.append(run("slots-native", [exe, out], ROOT))
    else:
        print("\n=== [slots-native] SKIP: tests/test_slots.exe не собран "
              "(winlibs-gcc, правило в tests/Makefile)")

    # № 71: ключевая пара МК (артефактов не пишет — аргументов не требует)
    exe = os.path.join(ROOT, "tests", "test_keypair.exe")
    if os.path.exists(exe):
        res.append(run("keypair-native", [exe], ROOT))
    else:
        print("\n=== [keypair-native] SKIP: tests/test_keypair.exe не собран "
              "(winlibs-gcc, правило в tests/Makefile)")

    good = sum(1 for r in res if r)
    print("\n" + "=" * 72)
    print("ИТОГ СОФТ-РЕГРЕССА: %d/%d PASS%s"
          % (good, len(res), "" if good == len(res) else "  <<< ЕСТЬ FAIL"))
    return 0 if good == len(res) else 1


if __name__ == "__main__":
    sys.exit(main())
