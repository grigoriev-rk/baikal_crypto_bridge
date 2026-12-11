#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools_soak_prepare.py — сбор контекста перед soak: как включаются WG и
pipe-пейсер, где статистика СШ, живые процессы/порты."""
import os
import re
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)


def grep(fname, patterns, limit=30):
    print("=" * 20, fname, "=" * 20)
    try:
        with open(fname, "r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f, 1):
                if any(p in line for p in patterns):
                    print("%d: %s" % (i, line.rstrip()[:150]))
                    limit -= 1
                    if limit <= 0:
                        break
    except Exception as e:
        print("ERR", e)


grep("gateway_emu.py", ["BAIKAL_WG", "WgLink", "passthrough_enabled",
                        "dev_mode", "policy", "wg=", "self.wg"])
grep("gateway_server_core.py", ["BAIKAL_WG", "WgLink", "passthrough_enabled",
                                "dev_mode", "policy", "HTTP_PORT",
                                "make_api", "uvicorn"])
grep("streamer_core.py", ["PACER_TRANSPORT", "pipe:1", "_pacer_pipe_loop",
                          "wall_bitrate", "image2pipe"])
grep("webgui_start_run.bat", ["set "])
grep("sg_start_run.bat", ["set "])
grep(os.path.join("..", ".env"), ["BAIKAL"])

print("=" * 20, "PROCS", "=" * 20)
r = subprocess.run(
    ["powershell", "-NoProfile", "-Command",
     "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR "
     "Name='ffmpeg.exe'\" | ForEach-Object { \"{0} {1}\" -f "
     "$_.ProcessId, $_.CommandLine }"],
    capture_output=True, timeout=30)
print(r.stdout.decode("utf-8", errors="replace"))
r = subprocess.run(
    ["powershell", "-NoProfile", "-Command",
     "netstat -ano -p UDP | Select-String ':5006|:5008|:5010|:50060'"],
    capture_output=True, timeout=30)
print(r.stdout.decode("utf-8", errors="replace"))
print("DONE")
