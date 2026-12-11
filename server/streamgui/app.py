#!/usr/bin/env python3
"""
streamgui/app.py — веб-панель источника (:8085), сторона ноутбука-источника.

Запуск:  python -m streamgui      (из папки server/)
Зависимости: pip install fastapi uvicorn

Кнопки: Старт/Стоп трансляции, «Проверить канал» (loopback-самотест),
«Список камер». Статистика ffmpeg — из -progress pipe:1 (streamer_core).
"""
import os
import sys
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

try:
    from streamer_core import StreamerCore, cleanup_zombies  # запуск из server/
except ImportError:
    from .streamer_core import StreamerCore, cleanup_zombies  # как пакет

PORT = 8085
STATIC = Path(__file__).parent / "static"
# Общий стиль берём из webgui/static (единый стиль Рутокен CLM для обеих панелей)
WEBGUI_STATIC = Path(__file__).resolve().parents[1] / "webgui" / "static"

streamer = StreamerCore()


def make_app():
    app = FastAPI(title="Stream GUI")
    app.mount("/static", StaticFiles(directory=str(WEBGUI_STATIC)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def page():
        return (STATIC / "stream.html").read_text(encoding="utf-8")

    @app.get("/api/stats")
    def stats():
        return JSONResponse(streamer.status())

    @app.post("/api/start")
    def start():
        return JSONResponse(streamer.start())

    @app.post("/api/stop")
    def stop():
        return JSONResponse(streamer.stop())

    @app.post("/api/config")
    def config(updates: dict = None):
        body = updates or {}
        allowed = ("target_ip", "target_port", "mode", "file_path",
                   "camera_name", "bitrate_kbps", "width", "height", "fps")
        upd = {k: body[k] for k in allowed if k in body}
        ok = streamer.save_config(upd)
        return JSONResponse({"ok": ok, "cfg": streamer.cfg})

    @app.post("/api/loopback")
    def loopback():
        # долгая (5 с) операция — выполняется синхронно, кнопка ждёт
        return JSONResponse(streamer.loopback_test(5.0))

    @app.get("/api/cameras")
    def cameras():
        return JSONResponse(streamer.list_cameras())

    @app.post("/api/preview/start")
    def preview_start():
        return JSONResponse(streamer.start_preview())

    @app.post("/api/preview/stop")
    def preview_stop():
        return JSONResponse(streamer.stop_preview())

    @app.get("/preview/mjpeg")
    def preview_mjpeg():
        from fastapi.responses import StreamingResponse
        return StreamingResponse(
            streamer.preview_frames(),
            media_type="multipart/x-mixed-replace; boundary=baikalpreview",
            headers={"Cache-Control": "no-store"})

    return app


def main():
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    cleanup_zombies()  # зомби-ffmpeg от прошлого жёстко убитого запуска
    import uvicorn
    print("[*] Панель источника: http://127.0.0.1:%d" % PORT)
    print("[*] ffmpeg: %s" % (streamer.ffmpeg or "НЕ НАЙДЕН"))
    print("[*] Цель трансляции: %s:%d (muxrate %dk)" %
          (streamer.cfg["target_ip"], streamer.cfg["target_port"],
           streamer.muxrate_kbps()))
    try:
        uvicorn.run(make_app(), host="127.0.0.1", port=PORT, log_level="warning")
    except OSError as e:
        if getattr(e, "winerror", None) == 10048 or "10048" in str(e):
            print("[!] Порт %d уже занят — панель источника уже запущена." % PORT)
            return
        raise


if __name__ == "__main__":
    main()
