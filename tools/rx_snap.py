# -*- coding: utf-8 -*-
"""Снимок /api/stats webgui одной строкой — для дельт между прогонами (№ 55)."""
import json
import sys
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

URL = "http://127.0.0.1:8082/api/stats"

try:
    d = json.load(urllib.request.urlopen(URL, timeout=5))
    print(json.dumps(d, ensure_ascii=True, sort_keys=True))
except Exception as e:  # noqa: BLE001 — диагностический тул, печатаем anything
    print("ERR:", repr(e))
