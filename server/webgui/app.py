#!/usr/bin/env python3
"""
webgui/app.py — веб-панель «Криптошлюз Baikal» (стиль Рутокен CLM).

Три приложения на трех портах (все локальные):
  :8082 — Приёмник (сейчас): метрики, таблица событий, статус потока
  :8081 — Сервер шлюза (заготовка, Этап 1: passthrough-режим)
  :8080 — АРМ инициализации (заготовка, реализуется на Этапе 4)

Запуск:  python -m webgui          (из папки server/)
Зависимости: pip install -r requirements.txt  (из корня проекта; fastapi+uvicorn)
ffmpeg: НЕ из pip — положить в %LOCALAPPDATA%\baikal_tools (см. requirements.txt)
"""
import threading
import os
import sys
import subprocess
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from receiver_core import ReceiverCore
import board_config         # noqa: E402 — канонический конфиг платы (№ 42)
import gs_config            # noqa: E402 — allowlist звезды СШ (№ 63)
import wg_session           # noqa: E402 — ключи GS/GW для АРМ
try:
    from .video import MjpegStreamer, TAP_PORT      # запуск как пакета: python -m webgui
except ImportError:
    from video import MjpegStreamer, TAP_PORT       # прямой запуск app.py

# Порт приёмника конфигурируется: тракт без платы на одном ПК занимает :5006
# эмулятором шлюза, приёмнику оставляем :5008 (BAIKAL_RX_PORT).
RX_PORT = int(os.environ.get("BAIKAL_RX_PORT", "5006"))

STATIC = Path(__file__).parent / "static"


def load_page(name):
    return (STATIC / name).read_text(encoding="utf-8")


def mount_static(app):
    """Раздача /static/* (css) из папки static."""
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


def free_tap_port(port):
    """Убивает зомби-ffmpeg от предыдущего (жёстко завершённого) запуска
    панели, если он всё ещё держит tap-порт (грабли № 25, п. 3: транскодер
    переживает родителя и занимает :5007, новые спавны падают на bind)."""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "UDP"],
                             capture_output=True, text=True, timeout=5).stdout
        pids = set()
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[1].endswith(":%d" % port):
                pids.add(parts[-1])
        for pid in pids:
            ti = subprocess.run(
                ["tasklist", "/FI", "PID eq %s" % pid, "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5).stdout
            if "ffmpeg.exe" in ti.lower():
                subprocess.run(["taskkill", "/F", "/PID", pid],
                               capture_output=True, timeout=5)
                print("[*] Убит зомби-ffmpeg (PID %s), держал порт %d" % (pid, port))
    except Exception as e:
        print("[!] Очистка tap-порта %d: %s" % (port, e))


# ---------- Приёмник (:8082) ----------

receiver = ReceiverCore(port=RX_PORT, tap_addr=("127.0.0.1", TAP_PORT))
mjpeg = MjpegStreamer()


def make_receiver_app():
    app = FastAPI(title="Receiver GUI")
    mount_static(app)

    @app.get("/", response_class=HTMLResponse)
    def page():
        return load_page("receiver.html")

    @app.get("/api/stats")
    def stats():
        return JSONResponse(receiver.tick_stats())

    @app.get("/api/video")
    def video_status():
        return JSONResponse(mjpeg.status())

    @app.post("/api/reset")
    def reset():
        # стартовый всплеск mpegts-муксера портит накопительную метрику:
        # пользователь смотрит «текущее» качество с чистого листа
        return JSONResponse(receiver.reset_stats())

    @app.get("/video/mjpeg")
    def video_mjpeg():
        from fastapi.responses import StreamingResponse
        return StreamingResponse(
            mjpeg.frames(),
            media_type="multipart/x-mixed-replace; boundary=baikalframe",
            headers={"Cache-Control": "no-store"})

    return app


# ---------- Сервер шлюза (:8081, Этап 1: passthrough) ----------

try:
    from gateway_server_core import GatewayServerCore, FWD_PORT
except ImportError:
    from .gateway_server_core import GatewayServerCore, FWD_PORT

# Ядро СШ поднимается вместе с панелью: тракт без платы
# streamgui(:5006) -> gateway_emu -> СШ(:5010) -> приёмник(BAIKAL_RX_PORT)
gs = GatewayServerCore()

import json as _json
import urllib.request as _urlreq

_EMU_URL = "http://127.0.0.1:8086/api/stats"
_emu_cache = {"t": 0.0, "data": None}


def poll_emu():
    """Телеметрия эмулятора шлюза (кэш 1 с); плата недоступна -> None."""
    now = time.time()
    if now - _emu_cache["t"] < 1.0:
        return _emu_cache["data"]
    try:
        raw = _urlreq.urlopen(_EMU_URL, timeout=1.0).read()
        _emu_cache["data"] = _json.loads(raw)
        _emu_cache["t"] = now
    except Exception:
        _emu_cache["data"] = None
        _emu_cache["t"] = now
    return _emu_cache["data"]


def make_gateway_server_app():
    app = FastAPI(title="Gateway Server GUI")
    mount_static(app)

    @app.get("/", response_class=HTMLResponse)
    def page():
        return load_page("gateway_server.html")

    @app.get("/api/state")
    def state():
        # Этап 2/3: СШ = конечная точка туннеля. WG-режим (№ 39): ответчик
        # Noise IKpsk2-GOST, транспорт type 4, anti-replay из библиотеки
        # прошивки; BAIKAL_WG=0 — прежний MGM-прототип (0xC1)
        wg = bool(getattr(gs, "wg_mode", False))
        return JSONResponse({
            "mode": "etap3_wg" if wg else "etap2_crypto_proto",
            "gs": gs.tick_stats(),
            "emu": poll_emu(),
            "note": ("Шлюз шифрует WG type 4 (Noise IKpsk2-GOST, "
                     "wg_bridge.dll из исходников прошивки); СШ отвечает "
                     "на хендшейк, расшифровывает и передаёт приёмнику"
                     if wg else
                     "Этап 2: шлюз шифрует payload (MGM «Кузнечик», "
                     "wg_bridge.dll из исходников прошивки), СШ расшифровывает "
                     "и передаёт приёмнику. Пакеты не-0xC1 проходят как есть."),
        })

    # ---------- № 60: команды шлюзу ВНУТРИ WG-туннеля ----------
    # Ответы (PONG/STATUS/ACK) приходят асинхронно и появляются в
    # /api/state -> gs.gwctl (last_pong / last_cmd_reply).

    @app.post("/api/gwctl/ping")
    def gwctl_ping():
        seq = gs.gwctl_ping()
        if seq is False:
            return JSONResponse(
                {"ok": False, "error": "нет WG-сессии с шлюзом"},
                status_code=409)
        return JSONResponse({"ok": True, "seq": seq})

    @app.post("/api/gwctl/status")
    def gwctl_status():
        seq = gs.gwctl_status()
        if seq is False:
            return JSONResponse(
                {"ok": False, "error": "нет WG-сессии с шлюзом"},
                status_code=409)
        return JSONResponse({"ok": True, "seq": seq})

    @app.post("/api/gwctl/reconfig")
    def gwctl_reconfig(body: dict = None):
        """Реконфигурация шлюза внутри туннеля (№ 60; работает и в
        OPERATIONAL — это единственный способ управления после шага 11)."""
        seq = gs.gwctl_reconfig((body or {}).get("patch"))
        if seq is False:
            return JSONResponse(
                {"ok": False, "error": "нет WG-сессии с шлюзом"},
                status_code=409)
        return JSONResponse({"ok": True, "seq": seq})

    return app


# ---------- АРМ (:8080, мастер инициализации, № 42) ----------

ARM_STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "arm_init_state.json")
ARM_STEPS = [
    "СШ: генерация ключевой пары (wg_keys.json: GS)",
    "СШ → АРМ: K_pub_GS, адреса, параметры",
    "АРМ: формирование GatewayConfig",
    "АРМ → Шлюз: конфиг (в прототипе — HTTP эмулятора; в бою Socket 7)",
    "Шлюз: проверка и запись конфига (CRC32, ответ ConfigResponse)",
    "Шлюз: генерация ключевой пары (wg_keys.json: GW)",
    "Шлюз → АРМ: K_pub_GW + отпечаток",
    "АРМ: подтверждение доставки",
    "АРМ → СШ: K_pub_GW (allowlist)",
    "СШ: применение политики (passthrough_enabled)",
    "СШ ↔ Шлюз: WG-туннель; боевой режим (dev_mode=false, канал закрыт)",
]


def _arm_state_load():
    import json as _json
    try:
        with open(ARM_STATE_PATH, "r", encoding="utf-8") as f:
            return _json.load(f)
    except Exception:
        return {"step": 0, "done": {}, "history": []}


def _arm_state_save(st):
    import json as _json
    tmp = ARM_STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _json.dump(st, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ARM_STATE_PATH)


def _keys_view():
    try:
        keys = wg_session._load_keys()
        return {
            "gs": {"fp": keys["GS"]["pub"][:8], "pub": keys["GS"]["pub"]},
            "gw": {"fp": keys["GW"]["pub"][:8], "pub": keys["GW"]["pub"]},
            "psk": bool(keys.get("psk")),
        }
    except Exception as e:
        return {"error": str(e)}


def _cfg_mac_present():
    """№ 43: наличие ключа имитовставки конфига в wg_keys.json."""
    try:
        return bool(wg_session._load_keys().get("cfg_mac_key"))
    except Exception:
        return False


def _emu_post(path, body=None, timeout=5):
    """POST к конфиг-каналу эмулятора (в бою — Socket 7, шаг 4)."""
    import json as _json
    import urllib.request
    data = _json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request("http://127.0.0.1:8086" + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"code": r.status, "body": _json.loads(r.read().decode())}
    except urllib.error.HTTPError as e:
        try:
            body = _json.loads(e.read().decode())
        except Exception:
            body = {}
        return {"code": e.code, "body": body}
    except Exception as e:
        return {"code": 0, "body": {"error": str(e)}}


_TCP_STATUS_TEXT = {
    1: "отклонён платой: версия схемы (status=1)",
    2: "отклонён платой: формат кадра/CRC (status=2)",
    3: "отклонён платой: ошибка записи/валидации (status=3)",
    4: "конфиг-канал закрыт платой (status=4, OPERATIONAL)",
    5: "отклонён платой: имитовставка конфига (status=5)",
}


def _board_send(cfg):
    """Шаги 4–5: GatewayConfig → плата. Транспорт — Socket 7 (TCP :9999,
    кадры protobuf+CRC32, № 58); при недоступном канале — фолбэк на
    HTTP-прототип эмулятора (№ 43), фиксируем via в ответе."""
    try:
        import socket as _socket
        import gwcfg_pb
        port = int(gwcfg_channel_port())
        req = gwcfg_pb.frame(gwcfg_pb.encode_config(cfg))
        s = _socket.create_connection((gwcfg_channel_host(), port), timeout=5)
        s.sendall(req)
        # № 65: плата отвечает кадром и НЕ закрывает соединение — читаем
        # ровно один кадр (len+pb+crc), а не «до EOF» (ловушка таймаута)
        data = b""
        head = b""
        need = 0
        s.settimeout(8)
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
            if need == 0 and len(data) >= 2:
                need = 2 + int.from_bytes(data[:2], "big")
            if need and len(data) >= need:
                break
        s.close()
        pos = {"i": 0}

        def read_exact(n):
            out = data[pos["i"]:pos["i"] + n]
            pos["i"] += n
            return out

        resp = gwcfg_pb.decode_response(gwcfg_pb.deframe(read_exact))
        if resp["status"] == 0:
            return {"code": 200, "via": "socket7",
                    "body": {"ok": True,
                             "crc32": "%08x" % resp["crc"],
                             "fingerprint": resp["fingerprint"],
                             "pub_key": resp["pub_key"]}}
        return {"code": 502, "via": "socket7",
                "body": {"ok": False, "status": resp["status"],
                         "error": _TCP_STATUS_TEXT.get(
                             resp["status"], "status=%d" % resp["status"])}}
    except OSError as e:
        return _emu_post("/api/board-config", cfg) | \
            {"via": "http-fallback",
             "note": "Socket 7 недоступен (%s) — HTTP-прототип" % e}


def gwcfg_channel_port():
    import gwcfg_channel
    return gwcfg_channel.TCP_PORT


def gwcfg_channel_host():
    """Хост конфиг-канала: 127.0.0.1 — эмулятор (№ 58), для живой платы —
    ETH2 шлюза (10.50.2.10, Socket 7 :9999, № 65). Override: .env."""
    return os.environ.get("BAIKAL_CFG_TCP_HOST", "127.0.0.1")


def make_arm_app():
    app = FastAPI(title="ARM GUI")
    mount_static(app)

    @app.get("/", response_class=HTMLResponse)
    def page():
        return load_page("arm.html")

    @app.get("/api/state")
    def state():
        import board_config
        emu = poll_emu()
        cfg = board_config.load()
        arm = _arm_state_load()
        gs_state = gs.tick_stats()
        return JSONResponse({
            "steps": ARM_STEPS,
            "arm": arm,
            "keys": _keys_view(),
            "cfg_mac_ok": bool(_keys_view().get("gs")) and
                          _cfg_mac_present(),
            "board_config": board_config.public_view(cfg),
            "board_config_full": cfg,
            "emu": emu,
            "gs": {
                "listening": gs_state.get("listening"),
                "crypto": gs_state.get("crypto"),
                "policy": gs_state.get("policy"),
                "rx": gs_state.get("rx"),
                "events": gs_state.get("events", [])[:5],
            },
        })

    @app.post("/api/keys/generate")
    def keys_generate(body: dict = None):
        # Шаги 1/6 прототипа: перегенерация пар в wg_keys.json.
        if not (body or {}).get("confirm"):
            return JSONResponse(
                {"ok": False,
                 "error": "Требуется confirm=true: старые сессии слетят, "
                          "эмулятор и СШ потребуют рестарта"},
                status_code=400)
        wg_session.regenerate_keys()
        st = _arm_state_load()
        st["done"]["1"] = st["done"]["6"] = True
        st["step"] = max(int(st.get("step", 0)), 6)
        st["history"].append({"t": time.time(),
                              "event": "Ключевые пары GS/GW перегенерированы"})
        _arm_state_save(st)
        return JSONResponse({"ok": True, "keys": _keys_view(),
                             "warning": "Перезапустите эмулятор и webgui, "
                                        "чтобы новые ключи вступили в силу"})

    @app.post("/api/board-config")
    def draft(body: dict = None):
        # Шаг 3: АРМ формирует GatewayConfig (валидация + запись файла).
        try:
            cfg = board_config.save(body or {})
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)},
                                status_code=400)
        st = _arm_state_load()
        st["done"]["3"] = True
        st["step"] = max(int(st.get("step", 0)), 3)
        st["history"].append({"t": time.time(),
                              "event": "Сформирован GatewayConfig (crc=%s)"
                                       % cfg["crc32"]})
        _arm_state_save(st)
        return JSONResponse({"ok": True, "crc32": cfg["crc32"], "cfg": cfg})

    @app.post("/api/arm/allowlist")
    def arm_allowlist(body: dict = None):
        """Шаг 9: K_pub_GW -> allowlist СШ (gs_config.json, № 63)."""
        pub = (body or {}).get("pub_key")
        if not pub:
            try:
                pub = wg_session._load_keys()["GW"]["pub"]
            except Exception as e:
                return JSONResponse(
                    {"ok": False, "error": "K_pub_GW недоступен: %s" % e},
                    status_code=502)
        cfg, added = gs_config.ensure_peer(pub, (body or {}).get("name"))
        peer_name = next((p["name"] for p in cfg["peers"]
                          if p.get("pub_key") == pub), "?")
        st = _arm_state_load()
        st["done"]["9"] = True
        st["step"] = max(int(st.get("step", 0)), 9)
        st["history"].append({
            "t": time.time(),
            "event": "Шаг 9: K_pub_GW %s allowlist СШ (%s); всего пиров %d"
                     % ("добавлен в" if added else "уже был в",
                        peer_name, len(cfg["peers"]))})
        _arm_state_save(st)
        return JSONResponse({"ok": True, "added": added,
                             "peer_name": peer_name,
                             "peers": len(cfg["peers"])})

    @app.post("/api/apply")
    def apply():
        # Шаги 4–5 (АРМ → Шлюз, проверка/запись) + шаг 10 (политика СШ).
        cfg = board_config.load()
        if cfg is None:
            return JSONResponse({"ok": False,
                                 "error": "Сначала сформируйте конфиг "
                                          "(шаг 3)"}, status_code=400)
        r = _board_send(cfg)
        if r["code"] != 200:
            st = _arm_state_load()
            st["history"].append({"t": time.time(),
                                  "event": "Шлюз отклонил конфиг: %s"
                                           % r["body"].get("error", r["code"])})
            _arm_state_save(st)
            return JSONResponse({"ok": False, "emu": r}, status_code=502)
        gs.set_policy(cfg["mode"]["passthrough_enabled"])
        st = _arm_state_load()
        st["done"]["4"] = st["done"]["5"] = st["done"]["10"] = True
        st["step"] = max(int(st.get("step", 0)), 10)
        st["history"].append({"t": time.time(),
                              "event": "Конфиг применён к шлюзу и СШ "
                                       "(crc=%s, via %s)"
                                       % (cfg["crc32"], r.get("via", "?"))})
        _arm_state_save(st)
        return JSONResponse({"ok": True, "crc32": cfg["crc32"],
                             "via": r.get("via", "?"),
                             "emu": r["body"]})

    @app.post("/api/finalize")
    def finalize(body: dict = None):
        # Шаг 11: боевой режим — dev_mode=false, конфиг-канал закрывается.
        cfg = board_config.load()
        if cfg is None:
            return JSONResponse({"ok": False, "error": "Конфиг не создан"},
                                status_code=400)
        cfg["mode"]["dev_mode"] = False
        if (body or {}).get("strict_passthrough"):
            cfg["mode"]["passthrough_enabled"] = False
        cfg = board_config.save(cfg)
        r = _board_send(cfg)
        if r["code"] != 200:
            return JSONResponse({"ok": False, "emu": r}, status_code=502)
        gs.set_policy(cfg["mode"]["passthrough_enabled"])
        st = _arm_state_load()
        st["done"]["11"] = True
        st["step"] = 11
        st["mode"] = "OPERATIONAL"
        st["history"].append({"t": time.time(),
                              "event": "Боевой режим: dev_mode=false "
                                       "(конфиг-канал закрыт), crc=%s"
                                       % cfg["crc32"]})
        _arm_state_save(st)
        return JSONResponse({"ok": True, "crc32": cfg["crc32"],
                             "mode": "OPERATIONAL",
                             "via": r.get("via", "?")})

    @app.get("/api/export-cfg")
    def export_cfg():
        # № 43: C-заголовок eFlash-слота платы из текущего конфига.
        cfg = board_config.load()
        if cfg is None:
            return JSONResponse({"ok": False, "error": "Конфиг не создан"},
                                status_code=400)
        from fastapi.responses import Response
        txt = board_config.export_c_header(cfg)
        return Response(txt, media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition":
                                 "attachment; filename=baikal_cfg_slot.h"})

    @app.post("/api/step")
    def mark_step(body: dict = None):
        n = str((body or {}).get("step", ""))
        if n not in [str(i) for i in range(1, 12)]:
            return JSONResponse({"ok": False, "error": "шаг 1..11"},
                                status_code=400)
        st = _arm_state_load()
        st["done"][n] = True
        st["step"] = max(int(st.get("step", 0)), int(n))
        st["history"].append({"t": time.time(),
                              "event": "Шаг %s отмечен выполненным" % n})
        _arm_state_save(st)
        return JSONResponse({"ok": True})

    @app.post("/api/reset-progress")
    def reset_progress():
        _arm_state_save({"step": 0, "done": {}, "history": []})
        return JSONResponse({"ok": True})

    return app


# ---------- точка входа: три uvicorn-сервера в потоках ----------

def run_uvicorn(app, port):
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def _port_holder_text(port):
    """PID и имя процесса, держащего UDP-порт (для диагностики 10048)."""
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "UDP"],
                           capture_output=True, text=True, timeout=15)
        for line in (r.stdout or "").splitlines():
            if (":%d " % port) in line:
                pid = line.split()[-1]
                if pid.isdigit():
                    name = ""
                    try:
                        t = subprocess.run(
                            ["tasklist", "/FI", "PID eq %s" % pid, "/FO", "CSV"],
                            capture_output=True, text=True, timeout=15)
                        parts = (t.stdout or "").splitlines()
                        if len(parts) > 1:
                            name = parts[1].split('","')[0].lstrip('"')
                    except Exception:
                        pass
                    return "PID %s%s" % (pid, " (%s)" % name if name else "")
    except Exception:
        pass
    return "не удалось определить"


def main():
    # Windows: принудительно UTF-8 stdout (консоль/pipe могут быть в cp1252)
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    apps = [
        (make_arm_app(), 8080, "АРМ инициализации"),
        (make_gateway_server_app(), 8081, "Сервер шлюза"),
        (make_receiver_app(), 8082, "Приёмник"),
    ]
    free_tap_port(TAP_PORT)  # зомби-ffmpeg от прошлого запуска держит :5007
    try:
        receiver.start()   # UDP-приём (нужен и для метрик, и для окна видео)
        gs.start()         # СШ: приём от шлюза/эмулятора -> форвард приёмнику
    except OSError as e:
        if getattr(e, "winerror", None) == 10048 or "10048" in str(e):
            print("[!] Не удалось занять UDP-порт: он уже занят.")
            print("    Приёмник слушает :%d (BAIKAL_RX_PORT), СШ — :5010." % RX_PORT)
            holder = _port_holder_text(RX_PORT)
            print("    Держатель :%d -> %s" % (RX_PORT, holder))
            print("    Если это python -m webgui — панель уже запущена")
            print("    (открой http://127.0.0.1:8082, второй экземпляр не нужен).")
            print("    Если это gateway_emu — останови его: этот ПК принимает")
            print("    поток напрямую от платы. Остановить держателя:")
            print("    taskkill /F /PID <PID из строки выше>")
            return
        raise
    for app, port, name in apps:
        t = threading.Thread(target=run_uvicorn, args=(app, port), daemon=True)
        t.start()
        print(f"[*] {name}: http://127.0.0.1:{port}")
    print("[*] Панель запущена. Ctrl+C — остановка.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        receiver.stop()
        gs.stop()
        mjpeg.stop()
        print("[*] Остановлено.")


if __name__ == "__main__":
    main()
