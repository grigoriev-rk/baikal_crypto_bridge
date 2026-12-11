#!/usr/bin/env python3
"""
gateway_server_core.py — ядро Сервера шлюза (СШ), Этап 1 (passthrough).

Топология «звезда» (development_history № 24) на Этапе 1 без крипты:
приём потока от шлюза (реального или эмулятора) на :5010 и переотправка
приёмнику (:5008 по умолчанию, конфигурируется переменной BAIKAL_FWD_*).
На Этапе 3 здесь появится расшифровка (WG/MGM) — каркас и статистика уже
готовы: счётчики, битрейт, таблица пиров (последние отправители).
"""
import os
import queue
import socket
import sys
import threading
import time
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crypto_gw
import gs_config         # noqa: E402 — allowlist звезды (№ 63)
import gwctl            # noqa: E402 — канал управления внутри WG-туннеля (№ 60)
import wg_session
import board_config     # noqa: E402 — канонический конфиг платы (№ 42)

LISTEN_PORT = int(os.environ.get("BAIKAL_GS_PORT", "5010"))
FWD_PORT = int(os.environ.get("BAIKAL_FWD_PORT", "5008"))
FWD_ADDR = ("127.0.0.1", FWD_PORT)


class GatewayServerCore:
    """UDP-приём от шлюзов -> форвард приёмнику + статистика «звезды»."""

    def __init__(self):
        self.rx = 0
        self.fwd = 0
        self.fwd_err = 0
        self.bytes_in = 0
        self.bitrate_kbps = 0.0
        self.peers = {}                  # "ip:port" -> {packets, bytes, last}
        self.events = deque(maxlen=50)
        self.started_at = None
        self.listening = False
        self._lock = threading.Lock()
        self._sock = None
        self._stop = threading.Event()
        self._bw_bytes = 0
        self._bw_t = time.time()
        # --- Этап 2/3: расшифровка (СШ = конечная точка туннеля) ---
        # WG-режим (№ 39): СШ — ответчик Noise, сессия на каждый шлюз.
        # BAIKAL_WG=0 возвращает MGM-прототип (0xC1).
        self.wg_mode = os.environ.get("BAIKAL_WG", "1") != "0"
        self.crypto_on = False
        self._key_fp = None
        self._crypto_err_init = None
        self.wg_links = {}               # "ip:port" -> WgLink(responder)
        if self.wg_mode:
            try:
                keys = wg_session._load_keys()
                self._key_fp = keys["GS"]["pub"][:8]
                self.crypto_on = True
            except Exception as e:
                self._crypto_err_init = "WG: %s" % e
                self.wg_mode = False
        if not self.crypto_on:
            try:
                self._key_fp = crypto_gw.key_fingerprint()
                self.crypto_on = True
            except Exception:
                pass
        # --- № 63: allowlist звезды (gs_config.json) ---
        # Список непуст -> Initiation привязывается к пиру перебором
        # allowlist (Noise IKpsk2: responder знает K_pub заранее и
        # идентифицирует инициатора успехом consume_initiation).
        # Пусто/нет файла -> legacy: один пир GW из wg_keys.json.
        self.allowlist_view = []     # карточка панели СШ (№ 63/65)
        try:
            self.gs_peers = gs_config.peer_pubkeys()
            _gsc = gs_config.load() or {}
            _names = {p.get("pub_key"): p.get("name", "?")
                      for p in (_gsc.get("peers") or [])}
            for _pk in self.gs_peers:
                self.allowlist_view.append(
                    {"name": _names.get(_pk, "?"), "fp": _pk[:8]})
        except Exception:
            self.gs_peers = []
        self._replay = crypto_gw.ReplayWindow()
        self.hs_ok = 0
        self.hs_fail = 0
        self.dec_ok = 0
        self.auth_fail = 0
        self.replay_drop = 0
        self.passthrough = 0             # пакеты не-WG/не-0xC1 (форвард как есть)
        self.passthrough_enabled = True   # (переопределяется из конфига ниже)
        self.plain_dropped = 0
        # № 42: канонический конфиг (АРМ → все участникам). Не-plaintext-
        # политика: passthrough_enabled=false → plain от шлюза отклоняется.
        _bc = board_config.load()
        self.passthrough_enabled = bool(
            _bc["mode"]["passthrough_enabled"]) if _bc else True
        self.config_crc = _bc.get("crc32") if _bc else None
        # --- № 60: канал управления Шлюз<->СШ внутри WG-туннеля ---
        self._gwctl_seq = 0
        self._gwctl_peer = None            # addr шлюза (инициатор сессии WG)
        self._gwctl = {"rx": 0, "tx": 0, "errors": 0, "send_drop": 0,
                       "hello": None, "telemetry": None, "last_cmd": None,
                       "last_reply": None, "last_pong": None, "peer": None}
        self._gwctl_logs = deque(maxlen=30)

    def set_policy(self, passthrough_enabled):
        """АРМ → СШ (шаг 10): живое применение не-plaintext-политики."""
        with self._lock:
            self.passthrough_enabled = bool(passthrough_enabled)
        self.log("Политика СШ: passthrough_enabled=%s"
                 % self.passthrough_enabled)

    def log(self, text):
        self.events.appendleft((time.time(), text))

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("0.0.0.0", LISTEN_PORT))
        # Windows: WSAECONNRESET off — sendto в закрытый порт приёмника
        # (перезапуск панели) не должен убивать приём (грабль № 33/34)
        try:
            self._sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (AttributeError, OSError):
            pass
        # № 78: бёрст-буфер приёма (как в receiver.py). Без этого ОС роняет
        # хвост бёрста (64 КБ ~ 48 датаграмм), inline-тракт не успевает.
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF,
                                  4 * 1024 * 1024)
        except OSError:
            pass
        self._sock.settimeout(0.2)
        # № 78: приём и передача — РАЗНЫЕ сокеты. Winsock сериализует
        # неблокирующие send/recv на одном сокете: при активном sendto
        # (форвард приёмнику) recvfrom деградировал до ~50 пак/с
        # (профиль tools_rx_profile.py). RX живёт на _sock, весь TX — _tx.
        self._tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._tx.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (AttributeError, OSError):
            pass
        self.started_at = time.time()
        self.listening = True
        # Архитектура (№ 36): приём и крипта развязаны очередью —
        # recvfrom не должен ждать MGM-расшифровку.
        # № 78: развязка УДАЛЕНА. С LS-таблицами open = 0.4 мс/пакет, а GIL-
        # пинг-понг между потоками (rx/worker/bw/панели) ограничивал приём
        # ~40-50 пак/с (профиль tools_rx_profile.py: recvfrom 54 пак/с при
        # feed 2000+ пак/с). Теперь весь тракт ОДИН поток: recvfrom ->
        # demux -> wg.feed -> форвард. Очередь _workq оставлена как
        # совместимый атрибут (не используется).
        self._workq = queue.SimpleQueue()
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._bw_loop, daemon=True).start()
        self.log("СШ слушает :%d, форвард -> %s:%d" %
                 (LISTEN_PORT, FWD_ADDR[0], FWD_ADDR[1]))

    def stop(self):
        self._stop.set()
        self.listening = False
        if self._sock:
            self._sock.close()
        if getattr(self, "_tx", None):
            self._tx.close()

    def _loop(self):
        """Один поток: приём + демультиплексор + крипта + форвард (№ 78)."""
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(65536)
            except ConnectionResetError:
                continue   # WSAECONNRESET — не смерть приёма (Windows-ловушка)
            except socket.timeout:
                continue
            except OSError:
                break
            # учёт ВСЕХ датаграмм (и WG type 4 тоже — фикс № 45: раньше
            # rx не рос в WG-режиме, т.к. increment стоял после демультиплексора)
            with self._lock:
                self.rx += 1
                self.bytes_in += len(data)
                self._bw_bytes += len(data)
            # --- WG-демультиплексор (№ 39): Initiation -> Response, type 4 ---
            if self.wg_mode and data:
                t = data[0]
                if t == 1 and len(data) >= wg_session.HS_INIT_SIZE:
                    self._on_wg_initiation(data, addr)
                    continue
                if t == 4 and len(data) >= 48:
                    self._handle_wg_data(addr, data)
                    continue
            self._handle_plain(addr, data)

    def _handle_wg_data(self, addr, data):
        """WG type 4: открыть сессией шлюза-отправителя (№ 39) + форвард."""
        wg = self.wg_links.get("%s:%d" % addr)
        if wg is None:
            with self._lock:
                self.auth_fail += 1
            return              # data без установленной сессии
        res = wg.feed(data)
        if res["kind"] != "data":
            with self._lock:
                if res.get("reason") == "replay":
                    self.replay_drop += 1
                else:
                    self.auth_fail += 1
            return
        with self._lock:
            self.dec_ok += 1
            # № 63: учёт пиров и для WG-потока (таблица звезды)
            key = "%s:%d" % addr
            p = self.peers.setdefault(
                key, {"packets": 0, "bytes": 0, "last": None})
            p["packets"] += 1
            p["bytes"] += len(data)
            p["last"] = time.time()
        out = res["data"]
        # № 60: управляющие кадры внутри туннеля — приёмнику НЕ
        # форвардятся (приёмник получает только медиа)
        if gwctl.is_ctl(out):
            self._gwctl_feed(out)
            return
        self._forward(out)

    def _handle_plain(self, addr, data):
        """Не-WG датаграмма: MGM-прототип (0xC1) или passthrough-политика."""
        if self.crypto_on and data and data[0] == crypto_gw.PKT_TYPE:
            res = crypto_gw.open_pkt(data)
            if res is None:
                with self._lock:
                    self.auth_fail += 1
                return         # битый/подменённый пакет не форвардится
            payload, sid, ctr = res
            if not self._replay.check_accept(sid, ctr):
                with self._lock:
                    self.replay_drop += 1
                return         # повтор/откат счётчика
            with self._lock:
                self.dec_ok += 1
            out = payload
        elif data and data[0] != crypto_gw.PKT_TYPE:
            # № 42: не-plaintext-политика — при passthrough_enabled=false
            # plain-датаграммы шлюза отклоняются (только WG-туннель)
            if not self.passthrough_enabled:
                with self._lock:
                    self.plain_dropped += 1
                return
            with self._lock:
                self.passthrough += 1
            out = data
        else:
            out = data
        self._forward(out)

    def _forward(self, out):
        try:
            self._tx.sendto(out, FWD_ADDR)
            with self._lock:
                self.fwd += 1
        except OSError:
            with self._lock:
                self.fwd_err += 1

    def _on_wg_initiation(self, msg, addr):
        """Ответчик WG: Initiation -> Response отправителю (№ 39/63)."""
        key = "%s:%d" % addr
        wg = self.wg_links.get(key)
        if wg is None and self.gs_peers:
            bound = self._bind_peer(msg, key)
            if bound is None:
                with self._lock:
                    self.hs_fail += 1
                self.log("WG: Initiation от %s отклонён "
                         "(ключ не в allowlist)" % key)
                return
            wg, res = bound
            if res["kind"] == "session":
                self._session_ready(wg, res, addr)
            return
        if wg is None:
            wg = wg_session.WgLink("responder", "GS", "GW", rekey_s=0,
                                   log=self.log)
            self.wg_links[key] = wg
            self.log("WG: новый шлюз %s" % key)
            # № 60: адрес шлюза для команд внутри туннеля
            self._gwctl_peer = addr
            self._gwctl["peer"] = key
        res = wg.feed(msg)
        if res["kind"] == "session":
            self._session_ready(wg, res, addr)
        else:
            with self._lock:
                self.hs_fail += 1

    def _bind_peer(self, msg, key):
        """№ 63: идентификация инициатора перебором allowlist.

        Возвращает (WgLink, res-сессии) или None, если ключ не найден.
        Ответ Response отправляет _session_ready().
        """
        try:
            keys = wg_session._load_keys()
        except Exception:
            return None
        gs = keys["GS"]
        for pub_hex in self.gs_peers:
            try:
                cand = wg_session.WgLink(
                    "responder", "GS", "GW", rekey_s=0, log=self.log,
                    own_keys=gs, remote_pub=pub_hex)
                res = cand.feed(msg)
            except Exception as e:
                # № 70: битая/урезанная запись allowlist (wg_hs_init rc!=0)
                # не должна убивать приёмный поток СШ — просто не наш пир
                self.log("WG: кандидат %s... отклонён (%s)"
                         % (pub_hex[:8], e))
                continue
            if res["kind"] == "session":
                self.wg_links[key] = cand
                self.log("WG: новый шлюз %s (allowlist)" % key)
                self._gwctl_peer = (key.rsplit(":", 1)[0],
                                    int(key.rsplit(":", 1)[1]))
                self._gwctl["peer"] = key
                return cand, res
        return None

    def _session_ready(self, wg, res, addr):
        with self._lock:
            self.hs_ok += 1
        try:
            self._tx.sendto(res["out"], addr)
        except OSError:
            pass

    def _bw_loop(self):
        while not self._stop.is_set():
            time.sleep(1)
            with self._lock:
                t = time.time()
                self.bitrate_kbps = self._bw_bytes * 8 / (t - self._bw_t) / 1000
                self._bw_bytes = 0
                self._bw_t = t

    # ---------- № 60: канал управления внутри туннеля ----------

    def _gwctl_feed(self, payload):
        """Управляющий кадр от шлюза (уже расшифрован, demux по 0xC2)."""
        fr = gwctl.parse(payload)
        if fr is None:
            with self._lock:
                self._gwctl["errors"] += 1
            return
        with self._lock:
            self._gwctl["rx"] += 1
            self._gwctl["last_reply"] = (time.time(), fr["type_name"])
            if fr["type"] == gwctl.T_HELLO:
                self._gwctl["hello"] = dict(fr["payload"] or {},
                                            at=time.time())
            elif fr["type"] == gwctl.T_TELEMETRY:
                self._gwctl["telemetry"] = dict(fr["payload"] or {},
                                                at=time.time())
            elif fr["type"] == gwctl.T_LOG:
                self._gwctl_logs.appendleft(
                    (time.time(), str((fr["payload"] or {}).get("text", ""))))
            elif fr["type"] == gwctl.T_PONG:
                self._gwctl["last_pong"] = {"seq": fr["seq"],
                                            "at": time.time()}
                self.log("gwctl: PONG seq=%d от шлюза" % fr["seq"])
            elif fr["type"] in (gwctl.T_STATUS, gwctl.T_ACK):
                self._gwctl["last_cmd_reply"] = {
                    "type": fr["type_name"], "seq": fr["seq"],
                    "payload": fr["payload"], "at": time.time()}
            else:
                self._gwctl["errors"] += 1

    def _gwctl_send(self, type_id, payload=None):
        """Команда шлюзу внутри туннеля. False = нет сессии/адреса/ошибки."""
        wg = None
        with self._lock:
            addr = self._gwctl_peer
            self._gwctl_seq = (self._gwctl_seq + 1) & 0xFFFFFFFF
            seq = self._gwctl_seq
        if addr is not None:
            wg = self.wg_links.get("%s:%d" % addr)
        if wg is None or not wg.has_session():
            with self._lock:
                self._gwctl["send_drop"] += 1
            return False
        try:
            pkt = wg.seal(gwctl.build(type_id, seq, payload))
        except Exception:
            pkt = None
        if pkt is None:
            with self._lock:
                self._gwctl["send_drop"] += 1
            return False
        try:
            self._tx.sendto(pkt, addr)
        except OSError:
            with self._lock:
                self._gwctl["send_drop"] += 1
            return False
        with self._lock:
            self._gwctl["tx"] += 1
            self._gwctl["last_cmd"] = (time.time(),
                                       gwctl.TYPE_NAMES.get(type_id),
                                       seq)
        return seq

    def gwctl_ping(self):
        """PANel->шлюз: PING внутри туннеля; PONG придёт асинхронно."""
        return self._gwctl_send(gwctl.T_CMD_PING, {"t": time.time()})

    def gwctl_status(self):
        """Запрос расширенного статуса шлюза (ответ STATUS асинхронный)."""
        return self._gwctl_send(gwctl.T_CMD_STATUS, {})

    def gwctl_reconfig(self, patch):
        """Реконфигурация шлюза внутри туннеля (единственный способ в
        OPERATIONAL; ACK придёт асинхронно)."""
        return self._gwctl_send(gwctl.T_CMD_RECONFIG, {"patch": patch or {}})

    def tick_stats(self):
        """Снимок статистики; peers, молчащие > 10 c, помечаются offline."""
        with self._lock:
            now = time.time()
            peers = []
            for key, p in self.peers.items():
                peers.append({
                    "addr": key,
                    "packets": p["packets"],
                    "bytes": p["bytes"],
                    "age_s": round(now - p["last"], 1),
                    "online": (now - p["last"]) < 10,
                })
            peers.sort(key=lambda x: -x["packets"])
            return {
                "listening": self.listening,
                "allowlist": self.allowlist_view,   # № 63/65: карточка звезды
                "uptime_s": round(time.time() - self.started_at, 1)
                            if self.started_at else 0,
                "listen": "0.0.0.0:%d" % LISTEN_PORT,
                "fwd": "%s:%d" % FWD_ADDR,
                "rx": self.rx,
                "fwd_total": self.fwd,
                "fwd_err": self.fwd_err,
                "rx_bytes": self.bytes_in,
                "bitrate_kbps": round(self.bitrate_kbps, 1),
                "peers": peers,
                "events": [list(e) for e in list(self.events)[:15]],
                "crypto": {
                    "enabled": self.crypto_on,
                    "key_fp": self._key_fp,
                    "algo": ("Noise IKpsk2-GOST + WG type 4 (wg_bridge.dll из прошивки)"
                             if self.wg_mode else
                             "MGM «Кузнечик» (wg_bridge.dll из прошивки)"),
                    "mode": "WG" if self.wg_mode else "MGM",
                    "hs_ok": self.hs_ok,
                    "hs_fail": self.hs_fail,
                    "dec_ok": self.dec_ok,
                    "auth_fail": self.auth_fail,
                    "replay_drop": self.replay_drop,
                    "passthrough": self.passthrough,
                },
                "policy": {
                    "passthrough_enabled": self.passthrough_enabled,
                    "plain_dropped": self.plain_dropped,
                    "config_crc32": self.config_crc,
                },
                "gwctl": {
                    "peer": self._gwctl["peer"],
                    "rx": self._gwctl["rx"],
                    "tx": self._gwctl["tx"],
                    "errors": self._gwctl["errors"],
                    "send_drop": self._gwctl["send_drop"],
                    "hello": self._gwctl["hello"],
                    "telemetry": self._gwctl["telemetry"],
                    "last_cmd": self._gwctl["last_cmd"],
                    "last_cmd_reply": self._gwctl.get("last_cmd_reply"),
                    "last_pong": self._gwctl["last_pong"],
                    "logs": [list(e) for e in list(self._gwctl_logs)[:10]],
                },
            }
