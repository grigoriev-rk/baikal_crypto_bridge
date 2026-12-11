#!/usr/bin/env python3
"""
gateway_emu.py — программный эмулятор криптошлюза BE-U1000 (Этап 1, без платы).

Повторяет поведение прошивки v7/v8 (main.c):
  * UDP-приём на порту ETH1 (:5006) — источники шлют сюда, шлюз для них
    «изображает приёмник»;
  * переотправка payload «на ETH2» -> на Сервер шлюза (127.0.0.1:5010);
  * МОДЕЛЬ RX-буфера Socket 0 W5500: датаграмма сначала ложится в буфер
    (8 КБ = v7, 14 КБ = v8), CPU «дренирует» со скоростью SPI (6,3 Мбит/с).
    Что не влезло — чип молча discard'ит (грабль № 26: пачка кадра VBR
    в 8 КБ буфер не помещается -> ~50% потерь);
  * NAT-семантика обратного тракта: помнит последнего отправителя (v6);
  * телеметрия в формате платы: RX / TX / Drop / BUSY%.

Тракт без платы целиком на одном ПК:
  streamgui (:5006) -> gateway_emu -> (:5010) СШ -> (:5008) webgui-приёмник.

HTTP API :8086: /api/stats (телеметрия), /api/config (buffer_kb), /api/reset.
Запуск: python gateway_emu.py   (из папки server/)
"""
import os
import queue
import secrets
import socket
import threading
import time
import sys
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envload          # noqa: E402 — .env из корня, ДО чтения BAIKAL_*
envload.load()
import board_config     # noqa: E402 — канонический конфиг платы (№ 42)
import crypto_gw
import gwcfg_channel    # noqa: E402 — Socket 7, конфиг-канал АРМ (№ 58)
import gwctl            # noqa: E402 — канал управления внутри WG (№ 60)
import wg_session

# ---------- модель платы ----------
LISTEN_PORT = int(os.environ.get("BAIKAL_EMU_PORT", "5006"))
DST_ADDR = ("127.0.0.1", int(os.environ.get("BAIKAL_EMU_DST", "5010")))
HTTP_PORT = 8086

# Эффективный дрен = SPI-шина (запись+чтение удваивают трафик на шине).
# v8: SPI 12.5 МГц -> 6.3 Мбит/с эффективных; v9 (№ 34): 25 МГц -> 12.6.
# Переменная BAIKAL_EMU_SPI=12.5 возвращает модель v8 для сравнения.
SPI_MBPS = float(os.environ.get("BAIKAL_EMU_SPI", "25"))
SPI_EFF_MBPS = SPI_MBPS / 2.0                 # чтение+запись на шине
DRAIN_B_PER_MS = SPI_EFF_MBPS * 1e6 / 8 / 1000  # v9: ~1562 Б/мс
DEFAULT_BUFFER_KB = 14               # v8+ (прошивка № 26); 8 = v7
FW_LABEL = "gateway_emu (v9 model, SPI %.1f MHz)" % SPI_MBPS


class GatewayEmu:
    """UDP-ретранслятор с моделью переполнения RX-буфера W5500."""

    def __init__(self):
        self.buffer_kb = DEFAULT_BUFFER_KB
        # MTU-политика интерфейса: максимум полезной нагрузки датаграммы,
        # проходящей в туннель (1500 - 28 IP/UDP носителя). Больше -> imu_reject.
        self.imu_max = int(os.environ.get("BAIKAL_EMU_IMU", "1472"))
        self.imu_reject = 0
        self.rx = 0
        self.tx = 0
        self.drop = 0
        self.drop_bytes = 0
        self.bytes_in = 0
        self.bytes_out = 0
        self.used = 0                    # занято буфера (байт)
        self.max_used = 0                # водяная метка (диагностика пачек)
        self.busy_ms = 0                 # буфер непустой
        self.elapsed_ms = 0
        self.last_src = None
        self.started_at = time.time()
        self.events = deque(maxlen=50)
        self.bitrate_kbps = 0.0
        self._bw_bytes = 0
        self._bw_t = time.time()
        self._lock = threading.Lock()
        self._sock = None
        self._stop = threading.Event()
        self._last_ok = False
        # --- Этап 2/3: криптография (роль Core 1) ---
        # WG-режим (№ 39): Noise IKpsk2-GOST + транспорт из библиотеки
        # прошивки (firmware/wg). BAIKAL_WG=0 возвращает MGM-прототип (0xC1).
        self.wg_mode = os.environ.get("BAIKAL_WG", "1") != "0"
        self.crypto_on = False
        self._key_fp = None
        self._crypto_err_init = None
        self._wg_pre_hs = 0
        if self.wg_mode:
            try:
                self.wg = wg_session.WgLink("initiator", "GW", "GS",
                                            log=self.log)
                self._key_fp = self.wg.status()["own_fp"]
                self.crypto_on = True
            except Exception as e:
                self._crypto_err_init = "WG: %s" % e
                self.wg_mode = False
        if not self.crypto_on:
            try:
                self._key_fp = crypto_gw.key_fingerprint()
                self.crypto_on = True
            except Exception as e:
                self._crypto_err_init = str(e)
        self._sid = secrets.token_bytes(8)   # session_id этой сессии шлюза
        self._counter = 0                    # nonce-счётчик датаграмм
        self.enc_ok = 0
        self.enc_err = 0
        self._cfg_ch = None                  # Socket 7 (№ 58), стартует в main()
        # --- № 60: канал управления внутри WG-туннеля (СШ <-> шлюз) ---
        self._gwctl_seq = 0
        self._gwctl = {"rx": 0, "tx": 0, "errors": 0, "last_cmd": None}
        # --- № 42: канонический конфиг платы (АРМ → шлюз) ---
        _bc = board_config.load()
        self.board_cfg = _bc or board_config.DEFAULTS
        _m = self.board_cfg.get("mode", {})
        self.passthrough_enabled = bool(_m.get("passthrough_enabled", True))
        self.dev_mode = bool(_m.get("dev_mode", True))
        if _bc:
            self.buffer_kb = int(self.board_cfg["board"].get(
                "buffer_kb", DEFAULT_BUFFER_KB))
            self.log("Конфигурация от АРМ применена (crc=%s, passthrough=%s,"
                     " dev_mode=%s)" % (self.board_cfg.get("crc32"),
                                        self.passthrough_enabled,
                                        self.dev_mode))
        if self.wg_mode and self.wg is not None:
            self._apply_rekey()

    def _apply_rekey(self):
        """rekey: board_config.json, НО BAIKAL_WG_REKEY_S приоритетнее.
        № 71: env, который ставит tools_regression_pw.py, раньше молча
        игнорировался (emu жил по wg_rekey_s=120) -> C1 regression FAIL."""
        self.wg.rekey_s = int(self.board_cfg["board"].get("wg_rekey_s", 120))
        v = os.environ.get("BAIKAL_WG_REKEY_S")
        if v:
            self.wg.rekey_s = int(v)

    # ---------- жизненный цикл ----------

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Буфер приёма ОС: absorbs пограничные пачки (замер № 45, leg2)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF,
                                  1 * 1024 * 1024)
        except OSError:
            pass
        self._sock.bind(("0.0.0.0", LISTEN_PORT))
        # Windows: отключаем WSAECONNRESET — иначе sendto в закрытый порт
        # (перезапуск СШ) ставит на сокет ошибку, и recvfrom умирает,
        # тихо останавливая приём (грабль № 33/34)
        try:
            self._sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (AttributeError, OSError):
            pass
        self._sock.settimeout(0.2)
        # Архитектура платы (architecture.md): Core 0 = чистый I/O,
        # Core 1 = крипта. RX-поток только вычитывает W5500 (быстро),
        # крипта+отправка — в отдельном потоке через очередь. Иначе
        # MGM в цикле приёма тормозит дренаж пачек источника и датаграммы
        # теряются в OS-буфере сокета (№ 36).
        self._txq = queue.SimpleQueue()
        threading.Thread(target=self._rx_loop, daemon=True).start()
        threading.Thread(target=self._tx_loop, daemon=True).start()
        threading.Thread(target=self._drain_loop, daemon=True).start()
        threading.Thread(target=self._bw_loop, daemon=True).start()
        if self.wg_mode:
            threading.Thread(target=self._wg_tick_loop, daemon=True).start()
            threading.Thread(target=self._gwctl_loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._sock:
            self._sock.close()

    def log(self, text):
        self.events.appendleft((time.time(), text))

    # ---------- модель ----------

    def _rx_loop(self):
        """Core 0: только вычитка из W5500 (максимально быстрый дренаж
        пачек источника). Крипта и sendto — в _tx_loop (Core 1)."""
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(65536)
            except ConnectionResetError:
                continue   # WSAECONNRESET — не смерть приёма (Windows-ловушка)
            except socket.timeout:
                continue
            except OSError:
                break
            # --- MTU-политика интерфейса (как на плате): датаграмма больше
            # допустимой не попадает в буфер и не шифруется — только счётчик
            # (аналог "int imax" W5500: oversized frame отбрасывается чипом)
            if len(data) > self.imu_max:
                with self._lock:
                    self.imu_reject += 1
                continue
            # --- WG-управление от СШ: Response (тип 2) — не медиаданные (№ 39)
            if (self.wg_mode and data and data[0] == 2
                    and len(data) >= wg_session.HS_RESP_SIZE):
                self.wg.feed(data)
                continue
            # --- № 60: WG type 4 ОТ СШ (команды внутри туннеля): открыть
            # сессией и передать в gwctl. Медиа-путь не трогаем: медиа в
            # эмуляторе ходит только шлюз -> СШ, тип 4 в обратную сторону
            # СШ сейчас шлёт исключительно для gwctl.
            if self.wg_mode and data and data[0] == 4 and len(data) >= 48:
                res = self.wg.feed(data)
                if res["kind"] == "data":
                    self._gwctl_on_msg(res["data"])
                continue
            with self._lock:
                self._arrival(len(data), addr)
                self._bw_bytes += len(data)
                ok = self._last_ok
            if ok:
                self._txq.put(data)

    def _tx_loop(self):
        """Core 1: crypto_transform_packet + отправка на СШ."""
        while not self._stop.is_set():
            try:
                data = self._txq.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                if self.wg_mode:
                    # WG type 4 из библиотеки прошивки (№ 39): payload с
                    # 2Б-фреймом длины -> Noise-транспорт. До установления
                    # сессии датаграммы отбрасываются (pre_hs, как в WG).
                    out = self.wg.seal(data)
                    if out is None:
                        with self._lock:
                            self._wg_pre_hs += 1
                        continue
                    self.enc_ok += 1
                elif self.crypto_on:
                    # MGM-прототип (№ 36): payload -> [0xC1][nonce][ct][tag]
                    with self._lock:
                        self._counter += 1
                        ctr = self._counter
                    out = crypto_gw.seal(data, self._sid, ctr)
                    self.enc_ok += 1
                else:
                    out = data
                self._sock.sendto(out, DST_ADDR)
                with self._lock:
                    self.tx += 1
                    self.bytes_out += len(out)
            except OSError as e:
                self.enc_err += 1
                self.log("Ошибка отправки на СШ: %s" % e)

    def _wg_tick_loop(self):
        """Хендшейк/ретрансмиссии/rekey WG: период ~0.5 c (№ 39)."""
        while not self._stop.is_set():
            try:
                for pkt in self.wg.tick():
                    try:
                        self._sock.sendto(pkt, DST_ADDR)
                    except OSError:
                        pass
            except Exception:
                pass
            self._stop.wait(0.5)

    # ---------- № 60: канал управления внутри туннеля ----------

    def _gwctl_send(self, type_id, payload=None):
        """Кадр управления шлюз -> СШ (внутри WG). False = нет сессии."""
        with self._lock:
            self._gwctl_seq = (self._gwctl_seq + 1) & 0xFFFFFFFF
            seq = self._gwctl_seq
        pkt = self.wg.seal(gwctl.build(type_id, seq, payload))
        if pkt is None:
            return False
        try:
            self._sock.sendto(pkt, DST_ADDR)
        except OSError:
            return False
        with self._lock:
            self._gwctl["tx"] += 1
        return True

    def _gwctl_reply(self, type_id, seq, payload=None):
        """Ответ на команду СШ: в заголовке ЭХО seq команды (корреляция
        запрос-ответ), а не собственный счётчик шлюза (поймано тестом № 60)."""
        pkt = self.wg.seal(gwctl.build(type_id, seq, payload))
        if pkt is None:
            return False
        try:
            self._sock.sendto(pkt, DST_ADDR)
        except OSError:
            return False
        with self._lock:
            self._gwctl["tx"] += 1
        return True

    def _gwctl_loop(self):
        """Периодика управления: HELLO 2 с, TELEMETRY 5 с (при сессии WG)."""
        hello_t = tel_t = 0.0
        while not self._stop.is_set():
            now = time.time()
            if self.wg.has_session():
                if now - hello_t >= 2.0:
                    hello_t = now
                    self._gwctl_send(gwctl.T_HELLO, {
                        "fw": FW_LABEL,
                        "cfg_crc32": self.board_cfg.get("crc32"),
                        "uptime_s": round(now - self.started_at, 1),
                        "dev_mode": self.dev_mode,
                        "passthrough_enabled": self.passthrough_enabled})
                if now - tel_t >= 5.0:
                    tel_t = now
                    with self._lock:
                        tel = {"rx": self.rx, "tx": self.tx,
                               "drop": self.drop,
                               "buffer_kb": self.buffer_kb,
                               "buffer_used": self.used,
                               "busy_pct": round(self.busy_ms * 100.0 /
                                                 max(1, self.elapsed_ms), 1),
                               "bitrate_kbps": round(self.bitrate_kbps, 1)}
                    self._gwctl_send(gwctl.T_TELEMETRY, tel)
            self._stop.wait(0.5)

    def _gwctl_on_msg(self, payload):
        """Расшифрованный кадр от СШ: команды (PING/STATUS/RECONFIG)."""
        fr = gwctl.parse(payload)
        if fr is None:
            with self._lock:
                self._gwctl["errors"] += 1
            return
        with self._lock:
            self._gwctl["rx"] += 1
            self._gwctl["last_cmd"] = {"type": fr["type_name"],
                                       "seq": fr["seq"], "at": time.time()}
        if fr["type"] == gwctl.T_CMD_PING:
            self._gwctl_reply(gwctl.T_PONG, fr["seq"],
                              {"echo": (fr["payload"] or {}).get("t")})
        elif fr["type"] == gwctl.T_CMD_STATUS:
            with self._lock:
                st = {"fw": FW_LABEL,
                      "uptime_s": round(time.time() - self.started_at, 1),
                      "rx": self.rx, "tx": self.tx, "drop": self.drop,
                      "buffer_kb": self.buffer_kb,
                      "buffer_used": self.used,
                      "cfg_crc32": self.board_cfg.get("crc32"),
                      "dev_mode": self.dev_mode,
                      "passthrough_enabled": self.passthrough_enabled}
            self._gwctl_reply(gwctl.T_STATUS, fr["seq"], st)
        elif fr["type"] == gwctl.T_CMD_RECONFIG:
            try:
                res = self.apply_tunnel_config(
                    (fr["payload"] or {}).get("patch"))
            except ValueError as e:
                res = {"ok": False, "status": 2, "error": str(e)}
            except PermissionError as e:
                res = {"ok": False, "status": 4, "error": str(e)}
            self._gwctl_reply(gwctl.T_ACK, fr["seq"],
                              dict(res, cmd_seq=fr["seq"]))
        else:
            with self._lock:
                self._gwctl["errors"] += 1

    def _arrival(self, size, addr):
        """Датаграмма пришла: не влезает в свободный буфер -> Drop (как чип)."""
        cap = self.buffer_kb * 1024
        self._last_ok = self.used + size <= cap
        if not self._last_ok:
            self.drop += 1
            self.drop_bytes += size
            return
        self.used += size
        self.rx += 1
        self.bytes_in += size
        self.last_src = "%s:%d" % addr

    def _drain_loop(self):
        """CPU вычитывает буфер по SPI: ~787 Б/мс, НЕПРЕРЫВНО по реальному
        времени (perf_counter). Шаг sleep на Windows ~15.6 мс — константный
        вычет «787 Б за итерацию» давал эффективный дрен в ~15 раз ниже
        SPI и искусственные дропы (грабль № 34)."""
        last = time.perf_counter()
        while not self._stop.is_set():
            time.sleep(0.001)
            now = time.perf_counter()
            dt_ms = (now - last) * 1000.0
            last = now
            with self._lock:
                self.elapsed_ms += dt_ms
                if self.used > 0:
                    self.busy_ms += dt_ms
                    self.used = max(0, self.used -
                                    int(DRAIN_B_PER_MS * dt_ms))
                    if self.used > self.max_used:
                        self.max_used = self.used

    def _bw_loop(self):
        while not self._stop.is_set():
            time.sleep(1)
            with self._lock:
                t = time.time()
                self.bitrate_kbps = self._bw_bytes * 8 / (t - self._bw_t) / 1000
                self._bw_bytes = 0
                self._bw_t = t

    # ---------- управление моделью ----------

    def apply_board_config(self, patch):
        """АРМ → Шлюз (шаг 4 протокола): применить конфиг и сохранить его.

        Доступен только при dev_mode=true (№ 42): в боевом режиме
        конфиг-канал закрыт. Возвращает dict результата либо кидает
        ValueError с текстом ошибок валидации.
        """
        if not self.dev_mode:
            raise PermissionError("dev_mode=false: конфиг-канал закрыт "
                                  "(OPERATIONAL)")
        return self._apply_config_common(patch)

    def apply_tunnel_config(self, patch):
        """СШ → Шлюз ВНУТРИ туннеля (№ 60): реконфигурация в OPERATIONAL.

        В отличие от внешнего Socket 7, dev_mode-гейта НЕТ (внутритуннельное
        управление — единственный способ после шага 11), но MAC/CRC-проверки
        те же. Возврат в CONFIG (dev_mode=true) запрещён: по
        initialization_process.md — сервисная процедура с физическим доступом.
        """
        patch = dict(patch or {})
        if bool((patch.get("mode") or {}).get("dev_mode", False)) \
                and not self.dev_mode:
            return {"ok": False, "status": 5,
                    "error": "возврат в CONFIG через туннель запрещён "
                             "(сервисная процедура с физическим доступом)"}
        return self._apply_config_common(patch)

    def _apply_config_common(self, patch):
        cfg = board_config.save(patch)
        # № 43: модель проверки платы — конфиг без верной имитовставки
        # отклоняется (в бою MAC проверяет МК по ключу из eFlash-слота)
        if not board_config.verify_mac(cfg):
            raise ValueError("cfg_mac не сошлась: конфиг отклонён")
        _m = cfg["mode"]
        with self._lock:
            self.board_cfg = cfg
            self.passthrough_enabled = bool(_m["passthrough_enabled"])
            self.dev_mode = bool(_m["dev_mode"])
            kb = int(cfg["board"]["buffer_kb"])
            self.buffer_kb = kb
            self.used = min(self.used, kb * 1024)
        if self.wg_mode and self.wg is not None:
            self._apply_rekey()
        self.log("Конфиг применён (crc=%s, passthrough=%s, dev_mode=%s)"
                 % (cfg["crc32"], self.passthrough_enabled, self.dev_mode))
        return {"ok": True, "crc32": cfg["crc32"],
                "board_config": board_config.public_view(cfg)}

    def set_buffer(self, kb):
        with self._lock:
            self.buffer_kb = int(kb)
            self.used = min(self.used, self.buffer_kb * 1024)
        self.log("Буфер RX = %d КБ (%s)" % (kb, "v8" if kb >= 14 else "v7"))

    def reset(self):
        with self._lock:
            self.rx = self.tx = self.drop = 0
            self.drop_bytes = self.bytes_in = self.bytes_out = 0
            self.used = 0
            self.max_used = 0
            self.busy_ms = self.elapsed_ms = 0
        self.log("Счётчики сброшены")

    # ---------- статус ----------

    def status(self):
        with self._lock:
            up = time.time() - self.started_at
            return {
                "fw": FW_LABEL,
                "running": True,
                "uptime_s": round(up, 1),
                "listen": "0.0.0.0:%d" % LISTEN_PORT,
                "dst": "%s:%d" % DST_ADDR,
                "buffer_kb": self.buffer_kb,
                "imu_max": self.imu_max,
                "imu_reject": self.imu_reject,
                "buffer_used": self.used,
                "buffer_max_used": self.max_used,
                "spi_mbps": SPI_MBPS,
                "rx": self.rx,
                "tx": self.tx,
                "drop": self.drop,
                "drop_bytes": self.drop_bytes,
                "rx_bytes": self.bytes_in,
                "tx_bytes": self.bytes_out,
                "bitrate_kbps": round(self.bitrate_kbps, 1),
                "crypto": {
                    "enabled": self.crypto_on,
                    "key_fp": self._key_fp,
                    "algo": ("Noise IKpsk2-GOST + WG type 4 (wg_bridge.dll из прошивки)"
                             if self.wg_mode else
                             "MGM «Кузнечик» (wg_bridge.dll из прошивки)"),
                    "mode": "WG" if self.wg_mode else "MGM",
                    "wg_pre_hs": self._wg_pre_hs,
                    "session_id": self._sid.hex(),
                    "counter": self._counter,
                    "enc_ok": self.enc_ok,
                    "enc_err": self.enc_err,
                },
                "wg": self.wg.status() if self.wg_mode else None,
                "policy": {
                    "passthrough_enabled": self.passthrough_enabled,
                    "dev_mode": self.dev_mode,
                    "config_crc32": self.board_cfg.get("crc32"),
                    "config_at": self.board_cfg.get("generated_at"),
                },
                "socket7": (dict(self._cfg_ch.stats)
                            if self._cfg_ch is not None else None),
                "gwctl": {
                    "rx": self._gwctl["rx"],
                    "tx": self._gwctl["tx"],
                    "errors": self._gwctl["errors"],
                    "last_cmd": self._gwctl["last_cmd"],
                },
                "busy_pct": round(self.busy_ms * 100.0 /
                                  max(1, self.elapsed_ms), 1),
                "last_src": self.last_src,
                "events": [list(e) for e in list(self.events)[:10]],
            }


emu = GatewayEmu()


def make_api():
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    app = FastAPI(title="Gateway Emulator API")

    @app.get("/api/stats")
    def stats():
        return JSONResponse(emu.status())

    @app.post("/api/config")
    def config(body: dict = None):
        # № 42: в боевом режиме (dev_mode=false) конфиг-канал закрыт
        if not emu.dev_mode:
            return JSONResponse(
                {"ok": False,
                 "error": "dev_mode=false: конфиг-канал закрыт (OPERATIONAL)"},
                status_code=403)
        body = body or {}
        if "buffer_kb" in body:
            emu.set_buffer(body["buffer_kb"])
        return JSONResponse({"ok": True, "buffer_kb": emu.buffer_kb})

    @app.post("/api/board-config")
    def board_cfg(body: dict = None):
        """АРМ → Шлюз: применить GatewayConfig (шаг 4; dev_mode=true only)."""
        if not emu.dev_mode:
            return JSONResponse(
                {"ok": False, "status": 4,
                 "error": "dev_mode=false: конфиг-канал закрыт (OPERATIONAL)"},
                status_code=403)
        try:
            res = emu.apply_board_config(body or {})
        except ValueError as e:
            return JSONResponse({"ok": False, "status": 1,
                                 "error": str(e)}, status_code=400)
        return JSONResponse(res)

    @app.post("/api/reset")
    def reset():
        if not emu.dev_mode:
            return JSONResponse(
                {"ok": False,
                 "error": "dev_mode=false: конфиг-канал закрыт (OPERATIONAL)"},
                status_code=403)
        emu.reset()
        return JSONResponse({"ok": True})

    return app


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    emu.log("Эмулятор шлюза запущен")
    try:
        emu.start()
    except OSError as e:
        if getattr(e, "winerror", None) == 10048 or "10048" in str(e):
            print("[!] UDP-порт %d уже занят." % LISTEN_PORT)
            print("    Скорее всего, эмулятор уже запущен, либо этот порт")
            print("    слушает webgui-приёмник (тогда задайте ему другой")
            print("    порт через BAIKAL_RX_PORT).")
            return
        raise
    # № 58: Socket 7 — конфиг-канал АРМ (TCP :9999, кадры protobuf+CRC32).
    # apply — тот же emu.apply_board_config, что у HTTP-прототипа (№ 43):
    # валидация/MAC/CRC/атомарная запись/политика — единый код платы.
    emu._cfg_ch = gwcfg_channel.GwcfgChannel(
        apply_patch=emu.apply_board_config,
        is_open=lambda: emu.dev_mode,
        log=emu.log)
    try:
        emu._cfg_ch.start()
    except OSError as e:
        print("[!] Socket 7 не поднят (%s): конфиг-канал АРМ будет недоступен" % e)
        emu._cfg_ch = None
    import uvicorn
    print("[*] Эмулятор шлюза: UDP %d -> СШ %s:%d (буфер %d КБ, SPI %.1f Мбит/с)"
          % (LISTEN_PORT, DST_ADDR[0], DST_ADDR[1],
             emu.buffer_kb, SPI_MBPS))
    print("[*] Телеметрия: http://127.0.0.1:%d/api/stats" % HTTP_PORT)
    print("[*] Конфиг-канал (Socket 7): tcp:%d (HTTP-прототип :8086 сохранён)"
          % gwcfg_channel.TCP_PORT)
    try:
        uvicorn.run(make_api(), host="127.0.0.1", port=HTTP_PORT,
                    log_level="warning")
    finally:
        if emu._cfg_ch is not None:
            emu._cfg_ch.stop()
        emu.stop()


if __name__ == "__main__":
    main()
