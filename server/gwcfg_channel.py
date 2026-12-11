#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gwcfg_channel.py — TCP-сервер Socket 7 (:9999): конфиг-канал АРМ → шлюз
(Этап 4, запись № 58; спека — config_formats.md разд. 5).

Прототип «платы» для эмулятора и единая точка для будущего Core 2:
  * кадр: [len u32 LE][protobuf GatewayConfig <= 1024 Б][crc32 u32 LE];
  * ответ: кадр ConfigResponse {status, pub_key, fingerprint, crc, build_id};
  * один кадр запроса — один кадр ответа; после ответа соединение закрывается
    (запрос-ответ без конвейера — достаточно для шагов 4–8);
  * ошибки: статус 1 (версия схемы), 2 (формат/CRC), 3 (запись), 4 (канал
    закрыт: dev_mode=false), 5 (MAC) — по словарю config_formats.md;
  * «запись в eFlash атомарно» (шаг 5): конфиг сначала в staging-файл,
    затем os.replace — плата читает слот целиком или предыдущую версию.

Канал слушает, только если dev_mode=true (CONFIG). При закрытии канала
(dev_mode=false) сервер НЕ останавливается (наглядность: TCP-принимается,
ответ status=4, после чего сокет закрывается) — так АРМ видит закрытие
протокольным ответом, а не RST.
"""
import os
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_config        # noqa: E402
import gwcfg_pb            # noqa: E402

TCP_PORT = int(os.environ.get("BAIKAL_CFG_TCP_PORT", "9999"))
RESP_TIMEOUT_S = 5.0       # спец: таймаут ответа
BUILD_ID = b"emu-gwcfg-stage4"


class GwcfgChannel:
    """Socket 7: accept-цикл + обработка одного кадра GatewayConfig."""

    def __init__(self, apply_patch, is_open, log=None):
        """apply_patch(dict) -> dict применённого конфига (кидает на ошибке);
        is_open() -> True, если конфиг-канал открыт (dev_mode=true);
        log(str) — колбэк событий."""
        self._apply = apply_patch
        self._is_open = is_open
        self._log = log or (lambda s: None)
        self._srv = None
        self._stop = threading.Event()
        self.stats = {"requests": 0, "ok": 0, "rejected": 0, "last": "-"}

    # ---------- жизненный цикл ----------

    def start(self):
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("0.0.0.0", TCP_PORT))
        self._srv.listen(2)
        threading.Thread(target=self._accept_loop, daemon=True).start()
        self._log("Socket 7 (конфиг-канал) слушает tcp:%d" % TCP_PORT)

    def stop(self):
        self._stop.set()
        if self._srv:
            try:
                self._srv.close()
            except OSError:
                pass

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, addr = self._srv.accept()
            except OSError:
                break
            threading.Thread(target=self._serve, args=(conn, addr),
                             daemon=True).start()

    # ---------- обработка соединения ----------

    def _serve(self, conn, addr):
        peer = "%s:%d" % addr
        try:
            conn.settimeout(RESP_TIMEOUT_S)
            buf = {"b": b""}

            def read_exact(n):
                while len(buf["b"]) < n:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buf["b"] += chunk
                out, buf["b"] = buf["b"][:n], buf["b"][n:]
                return out

            payload = gwcfg_pb.deframe(read_exact)
            self.stats["requests"] += 1
            resp = self._handle(payload)
            self.stats["last"] = peer
            conn.sendall(gwcfg_pb.frame(resp))
        except gwcfg_pb.GwcfgError as e:
            try:
                self.stats["rejected"] += 1
                conn.sendall(gwcfg_pb.frame(
                    gwcfg_pb.encode_response(2, build_id=BUILD_ID)))
            except OSError:
                pass
            self._log("Socket 7 %s: кадр отброшен (%s)" % (peer, e))
        except (OSError, ValueError) as e:
            self._log("Socket 7 %s: ошибка канала: %s" % (peer, e))
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _handle(self, payload):
        """Кадр GatewayConfig -> кадр ConfigResponse (правила шага 5)."""
        if not self._is_open():
            self._log("Socket 7: запрос при закрытом канале -> status=4")
            return gwcfg_pb.encode_response(4, build_id=BUILD_ID)
        try:
            patch = gwcfg_pb.decode_config(payload)
        except gwcfg_pb.GwcfgError as e:
            self._log("Socket 7: декодирование отклонено, status=%d (%s)"
                      % (e.status, e))
            return gwcfg_pb.encode_response(e.status, build_id=BUILD_ID)
        try:
            cfg = self._apply(patch)     # валидация+MAC+CRC+атомарная запись
        except PermissionError:
            return gwcfg_pb.encode_response(4, build_id=BUILD_ID)
        except ValueError as e:
            self.stats["rejected"] += 1
            return gwcfg_pb.encode_response(1, build_id=BUILD_ID) \
                if "version" in str(e) else \
                gwcfg_pb.encode_response(3, build_id=BUILD_ID)
        self.stats["ok"] += 1
        pub = bytes.fromhex(self._pub_key_hex())
        return gwcfg_pb.encode_response(
            0, pub_key=pub, fingerprint=self._fingerprint(pub),
            crc=int(cfg.get("crc32", "0"), 16), build_id=BUILD_ID)

    # ---------- шаг 6: ключевая пара шлюза (прототип из wg_keys.json) ----------

    @staticmethod
    def _pub_key_hex():
        try:
            import wg_session
            return wg_session._load_keys()["GW"]["pub"]
        except Exception:
            return "00" * 32

    @staticmethod
    def _fingerprint(pub):
        """Спец: SHA-256 от pub_key, первые 8 Б; на МК до ГОСТ-хэша — CRC32
        (алгоритм фиксируется версией схемы и сверяется оператором)."""
        import hashlib
        try:
            return hashlib.sha256(pub).digest()[:8]
        except Exception:
            return b"\x00" * 8


def demo():
    """Самопроверка: канал + локальный АРМ-клиент (python gwcfg_channel.py)."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    st = {"open": True}

    def apply(patch):
        if not st["open"]:
            raise PermissionError("closed")
        cfg = dict(board_config.DEFAULTS)
        cfg.update(patch)
        return board_config.save(cfg, author="gwcfg_demo")

    ch = GwcfgChannel(apply, lambda: st["open"], log=print)
    ch.start()
    time.sleep(0.3)
    cfg = dict(board_config.DEFAULTS)
    req = gwcfg_pb.frame(gwcfg_pb.encode_config(cfg))
    s = socket.create_connection(("127.0.0.1", TCP_PORT), timeout=5)
    s.sendall(req)
    data = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
    s.close()
    pos = {"i": 0}

    def read_exact(n):
        out = data[pos["i"]:pos["i"] + n]
        pos["i"] += n
        return out

    frame = gwcfg_pb.deframe(read_exact)
    r = gwcfg_pb.decode_response(frame)
    print("ConfigResponse:", r["status"], "crc=%08x" % r["crc"],
          "fp=%s..." % r["fingerprint"][:8])
    ch.stop()
    print("DEMO_DONE")


if __name__ == "__main__":
    demo()
