#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
envload.py — загрузка .env из корня проекта (только stdlib, без python-dotenv).

Формат .env (см. .env.example в корне):
  KEY=value          # пробелы вокруг = игнорируются, кавычки снимаются
  # комментарий      # пустые строки пропускаются

Правила:
  * уже установленные переменные окружения НЕ перекрываются
    (приоритет: реальный env > .env) — так же работает python-dotenv;
  * файл ищется в корне проекта (../ от server/);
  * отсутствующий файл — не ошибка (молча пропускается).

Вызов в entrypoint (webgui/__main__.py, streamgui/__main__.py,
gateway_emu.py) ДО чтения BAIKAL_*-переменных:
    import envload; envload.load()
"""
import os

_DONE = False


def _project_root():
    """Корень проекта: server/envload.py -> ../"""
    return os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".."))


def load(path=None):
    """Читает .env, возвращает dict применённых переменных (для отладки)."""
    global _DONE
    if path is None:
        if _DONE:
            return {}
        _DONE = True
        path = os.path.join(_project_root(), ".env")
    applied = {}
    if not os.path.isfile(path):
        return applied
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val
                applied[key] = val
    return applied
