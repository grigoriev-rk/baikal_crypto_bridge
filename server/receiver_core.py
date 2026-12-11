#!/usr/bin/env python3
"""
receiver_core.py — ядро приёмника (логика без интерфейса).

Используется двумя фронтендами:
  - receiver.py  (консоль — отладка/замеры, печатает [RECV]-строки как раньше)
  - webgui/      (веб-панель — статистика по REST/WebSocket)

Только стандартная библиотека. Потокобезопасность: публичные методы можно
звать из другого потока (статистика под lock).
"""
import collections
import queue
import socket
import threading
import time

LISTEN_IP = "0.0.0.0"
BUFFER_SIZE = 2048
SOCK_TIMEOUT = 0.2     # таймаут recvfrom: цикл крутится даже в паузах потока
SO_RCVBUF = 4 * 1024 * 1024

TS_PKT = 188           # размер MPEG-TS пакета
WINDOW_S = 10.0        # скользящее окно качества (текущие потери)
WARMUP_S = 5.0         # прогрев: стартовый всплеск муксера не считаем окном
TS_MAX_PIDS = 64       # защита словаря PID->CC от аномального потока


class TsCcTracker:
    """Потери по continuity counter каждого PID — стандарт вещательного
    мониторинга (ETR 101 290). Работает с любым корректным MPEG-TS
    (ffmpeg/VLC/аппаратные кодеры), в отличие от seq-метрики stream_camera.

    Датаграмма ffmpeg = 7 TS-пакетов по 188 Б. Потеря датаграммы видна как
    скачок CC на число TS-пакетов данного PID внутри неё.
    """

    def __init__(self):
        self.last_cc = {}    # pid -> последний CC
        self.pid_stat = {}   # pid -> [received, lost]  (диагностика: где теряется)
        self.received = 0    # TS-пакетов с payload (afc=1/3)
        self.lost = 0        # TS-пакетов (пропущенные CC)
        self.dup = 0         # повторов (cc == prev — TS-ретранслятор)
        self.bad_sync = 0    # датаграмм не кратных 188 / с битым 0x47

    def feed(self, data):
        """Возвращает (counted, lost) — TS-пакеты этой датаграммы: учтённые
        с payload и потерянные (для скользящего окна приёмника)."""
        n, rem = divmod(len(data), TS_PKT)
        if n == 0 or rem:
            self.bad_sync += 1
            return 0, 0
        counted = lost_here = 0
        for i in range(n):
            b = data[i * TS_PKT:(i + 1) * TS_PKT]
            if b[0] != 0x47:
                self.bad_sync += 1
                continue
            pid = ((b[1] & 0x1F) << 8) | b[2]
            afc = (b[3] >> 4) & 0x3   # adaptation field control
            cc = b[3] & 0xF
            if afc in (0, 2):
                # reserved / AF без payload — CC не инкрементируется (ISO 13818-1)
                continue
            discont = False
            if afc == 3 and b[4] > 0:
                discont = bool(b[5] & 0x80)   # discontinuity_indicator
            self.received += 1
            counted += 1
            prev = self.last_cc.get(pid)
            if prev is not None and not discont:
                expected = (prev + 1) & 0xF
                if cc == prev:
                    self.dup += 1
                elif cc != expected:
                    gap = (cc - expected) & 0xF
                    self.lost += gap
                    lost_here += gap
                    st = self.pid_stat.setdefault(pid, [0, 0])
                    st[1] += gap
            st = self.pid_stat.setdefault(pid, [0, 0])
            st[0] += 1
            self.last_cc[pid] = cc
            if len(self.last_cc) > TS_MAX_PIDS:
                self.last_cc.clear()
        return counted, lost_here


class ReceiverCore:
    """Прием UDP-датаграмм + статистика потерь с автодетектом формата:

    - 'seq'  — stream_camera.py: монотонный номер в payload[1:5] (BE);
    - 'ts_cc' — стандартный MPEG-TS: потери по continuity counter каждого PID.

    Детект: первые 25 пакетов с data[0]=0x47 проверяются на строгую цепочку
    seq+1. Всякая иная дельта -> MPEG-TS. Если seq не похож на счетчик
    (скачок > 1000) в режиме 'seq' — подсчет отключается (как раньше).
    """

    DETECT_PACKETS = 25

    def __init__(self, port=5006, dump_path=None, tap_addr=None):
        self.port = int(port)
        self.dump_path = dump_path
        self.tap_addr = tap_addr       # (ip, port) ретрансляции копий датаграмм (видео-GUI)
        self._tap_sock = None
        self._sock = None
        self._thread = None
        self._lock = threading.RLock()   # RLock: _log вызывается и под lock (_loop -> WARN)
        self._running = False
        self._interval_bytes = 0
        self._interval_packets = 0
        self._received_total = 0
        self._lost_total = 0
        self._dup_total = 0
        self._expected_seq = None
        self._seq_guard_active = True
        self._pkt_mode = None          # None (детект) | 'seq' | 'ts_cc'
        self._detect_left = self.DETECT_PACKETS
        self._detect_prev = None
        self._ts = TsCcTracker()
        self._last_addr_text = "-"
        self._bitrate_kbps = 0.0
        self._saved_bytes = 0
        self._events = []            # журнал событий для GUI (последние 200)
        self._size_hist = {}         # размер датаграммы -> счётчик (диагностика)
        self._started_at = None
        self._out_file = None
        self._last_tick = time.time()
        # скользящее окно качества (10 с): текущие потери без стартового всплеска
        self._win = collections.deque()   # (t, ts_counted, ts_lost)
        self._first_pkt_at = None
        # Архитектура № 36 (как на плате): приём (Core 0) и обработка (Core 1)
        # развязаны очередью — recvfrom не ждёт парсинг CC / запись файла / tap
        self._workq = queue.Queue(maxsize=16384)
        self._work_thread = None
        self._q_drop = 0

    def start(self):
        if self._running:
            return
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SO_RCVBUF)
        except OSError:
            pass
        self._sock.bind((LISTEN_IP, self.port))
        # Windows: WSAECONNRESET off — иначе ICMP port unreachable после
        # sendto в закрытый порт убивает recvfrom (тихая смерть приёма)
        try:
            self._sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (AttributeError, OSError):
            pass
        self._sock.settimeout(SOCK_TIMEOUT)
        if self.tap_addr:
            # Отдельный сокет для отправки копий датаграмм (ретрансляция видео).
            # Windows-ловушка: sendto в закрытый порт -> WSAECONNRESET.
            # Ловим и пересоздаём сокет (см. _tap_send).
            self._tap_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                self._tap_sock.ioctl(socket.SIO_UDP_CONNRESET, False)
            except (AttributeError, OSError):
                pass
            self._log("Ретрансляция копий потока на %s:%d" % self.tap_addr)
        if self.dump_path:
            self._out_file = open(self.dump_path, "wb")
        self._running = True
        self._started_at = time.time()
        self._log("Приём запущен на %s:%d (UDP)" % (LISTEN_IP, self.port))
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._work_thread = threading.Thread(target=self._worker, daemon=True)
        self._work_thread.start()

    def stop(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._work_thread is not None:
            self._work_thread.join(timeout=2.0)
            self._work_thread = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self._tap_sock is not None:
            self._tap_sock.close()
            self._tap_sock = None
        if self._out_file is not None:
            self._out_file.close()
            self._out_file = None
            self._log("Дамп сохранен: %s (%d байт)" % (self.dump_path, self._saved_bytes))

    def _log(self, text):
        with self._lock:
            self._events.append((time.time(), text))
            del self._events[:-200]

    def _tap_send(self, data):
        """Отправка копии датаграммы; при WSAECONNRESET сокет пересоздаётся
        (Windows помечает UDP-сокет ошибкой после sendto в закрытый порт)."""
        try:
            self._tap_sock.sendto(data, self.tap_addr)
        except (ConnectionResetError, OSError):
            try:
                self._tap_sock.close()
            except OSError:
                pass
            self._tap_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                self._tap_sock.sendto(data, self.tap_addr)
            except OSError:
                pass

    def _loop(self):
        while self._running:
            data = None
            try:
                data, addr = self._sock.recvfrom(BUFFER_SIZE)
                addr_text = "%s:%d" % (addr[0], addr[1])
            except ConnectionResetError:
                continue   # WSAECONNRESET — не смерть приёма (Windows-ловушка)
            except socket.timeout:
                addr_text = None
            except OSError as e:
                if getattr(e, "winerror", None) == 10040 or \
                        getattr(e, "errno", None) == 10040:
                    # WSAEMSGSIZE: датаграмма больше BUFFER_SIZE — не роняем
                    # поток приёма (иначе большой пакет «молча выключает»
                    # приёмник, грабль № 32); дочитываем и отбрасываем.
                    try:
                        self._sock.recvfrom(65535)
                    except OSError:
                        pass
                    addr_text = None
                else:
                    break  # сокет закрыт при stop()
            if data is None:
                continue
            # Core 0: только счётчики приёма (дешёвые) — остальное в воркер
            with self._lock:
                self._last_addr_text = addr_text
                self._interval_packets += 1
                self._interval_bytes += len(data)
                self._received_total += 1
            try:
                self._workq.put_nowait(data)
            except queue.Full:
                # очередь переполнена — датаграмма принята, но обработка
                # не успевает; фиксируем честно (не смешиваем с потерями тракта)
                with self._lock:
                    self._q_drop += 1

    def _worker(self):
        """Core 1: гистограмма, дамп, tap-ретрансляция, метрика потерь.
        Всё, что может занять >микросекунды, — здесь, вне цикла recvfrom."""
        while self._running:
            try:
                data = self._workq.get(timeout=0.2)
            except queue.Empty:
                continue
            with self._lock:
                self._size_hist[len(data)] = self._size_hist.get(len(data), 0) + 1
                if len(self._size_hist) > 16:
                    # оставляем топ-16 по частоте (защита от аномалии)
                    top = sorted(self._size_hist.items(),
                                 key=lambda kv: -kv[1])[:16]
                    self._size_hist = dict(top)
                if self._out_file is not None:
                    self._out_file.write(data)
                    self._saved_bytes += len(data)
                # Ретрансляция копии датаграммы (окно видео в GUI).
                if self._tap_sock is not None:
                    self._tap_send(data)
                # ---------- метрика потерь (автодетект формата) ----------
                if self._pkt_mode is None:
                    self._detect_format(data)
                if self._pkt_mode == "ts_cc":
                    counted, lost_here = self._ts.feed(data)
                    now = time.time()
                    if self._first_pkt_at is None:
                        self._first_pkt_at = now
                    self._win.append((now, counted, lost_here))
                    # окно: держим последние WINDOW_S секунд
                    while self._win and \
                            now - self._win[0][0] > WINDOW_S:
                        self._win.popleft()
                elif self._pkt_mode == "seq" and self._seq_guard_active:
                    # payload[0]=0x47 sync, payload[1:5]=seq (BE)
                    if len(data) >= 5 and data[0] == 0x47:
                        seq = int.from_bytes(data[1:5], "big")
                        if self._expected_seq is None:
                            self._expected_seq = seq + 1
                        elif seq >= self._expected_seq:
                            gap = seq - self._expected_seq
                            if gap > 1000:
                                self._seq_guard_active = False
                                self._log("[WARN] seq не похож на счетчик — подсчет потерь отключен")
                            else:
                                self._lost_total += gap
                                self._expected_seq = seq + 1
                        else:
                            self._dup_total += 1

    def _detect_format(self, data):
        """Детект формата потока: 'seq' (stream_camera) или 'ts_cc' (MPEG-TS).
        Критерий: строгое seq+1 в DETECT_PACKETS подряд. Первое нарушение
        цепочки (или отсутствие 0x47) — MPEG-TS с подсчётом по CC."""
        if not (len(data) >= 5 and data[0] == 0x47):
            self._pkt_mode = "ts_cc"
            self._log("[METRIC] формат: MPEG-TS (потери по continuity counter)")
            return
        seq = int.from_bytes(data[1:5], "big")
        if self._detect_prev is None:
            self._detect_prev = seq
            self._detect_left -= 1
            return
        if seq == ((self._detect_prev + 1) & 0xFFFFFFFF):
            self._detect_prev = seq
            self._detect_left -= 1
            if self._detect_left <= 0:
                self._pkt_mode = "seq"
                self._expected_seq = seq + 1
                self._log("[METRIC] формат: stream_camera (монотонный seq в payload[1:5])")
        else:
            self._pkt_mode = "ts_cc"
            self._log("[METRIC] формат: MPEG-TS (потери по continuity counter)")

    # ---------- публичный API (потокобезопасно) ----------

    def get_stats(self):
        """Мгновенная статистика; вызывается консолью и GUI."""
        with self._lock:
            if self._pkt_mode == "ts_cc":
                t = self._ts
                tot = t.received + t.lost
                loss_pct = (100.0 * t.lost / tot) if tot > 0 else 0.0
                delivery_pct = (100.0 * t.received / tot) if tot > 0 else None
                loss_text = ("TS-потерь %d (%.2f%%), дублей %d — по continuity counter"
                             % (t.lost, loss_pct, t.dup))
                lost_total, dup_total = t.lost, t.dup
            elif self._pkt_mode == "seq" and self._seq_guard_active:
                total_pkts = self._received_total + self._lost_total
                loss_pct = (100.0 * self._lost_total / total_pkts) if total_pkts > 0 else 0.0
                delivery_pct = (100.0 * self._received_total / total_pkts) if total_pkts > 0 else None
                loss_text = "потерь %d (%.2f%%), дублей %d" % (
                    self._lost_total, loss_pct, self._dup_total)
                lost_total, dup_total = self._lost_total, self._dup_total
            else:
                loss_pct = None
                delivery_pct = None
                loss_text = "потеря: н/д (формат seq чужой)"
                lost_total, dup_total = self._lost_total, self._dup_total
            # скользящее окно: текущее качество (без стартового всплеска)
            now = time.time()
            warmup = (self._first_pkt_at is None or
                      now - self._first_pkt_at < WARMUP_S)
            w_cnt = sum(x[1] for x in self._win)
            w_lost = sum(x[2] for x in self._win)
            win_pct = (round(100.0 * w_cnt / (w_cnt + w_lost), 2)
                       if (w_cnt + w_lost) > 0 else None)
            return {
                "listening": self._running,
                "port": self.port,
                "last_source": self._last_addr_text,
                "bitrate_kbps": self._bitrate_kbps,
                "interval_packets": self._interval_packets,
                "received_total": self._received_total,
                "lost_total": lost_total,
                "dup_total": dup_total,
                "loss_pct": loss_pct,
                "loss_text": loss_text,
                "delivery_pct": delivery_pct,
                "metric_mode": self._pkt_mode,
                "seq_guard_active": self._seq_guard_active,
                "uptime_s": (time.time() - self._started_at) if self._started_at else 0.0,
                "dump_path": self.dump_path,
                "dump_bytes": self._saved_bytes,
                "events": list(self._events[-50:]),
                # диагностика формата/потерь:
                "top_sizes": sorted(self._size_hist.items(),
                                    key=lambda kv: -kv[1])[:8],
                "pid_stat": sorted(self._ts.pid_stat.items())[:12]
                if self._pkt_mode == "ts_cc" else [],
                "ts_bad_sync": self._ts.bad_sync,
                "window_s": WINDOW_S,
                "warmup_active": warmup,
                "window_delivery_pct": win_pct,
                "window_lost": w_lost,
            }

    def reset_stats(self):
        """Сброс накопительных счётчиков (стартовый всплеск муксера портит
        накопительную метрику — грабль № 32): сессия начинается заново."""
        with self._lock:
            self._received_total = 0
            self._lost_total = 0
            self._dup_total = 0
            self._ts = TsCcTracker()
            self._win.clear()
            self._first_pkt_at = None
            self._detect_left = self.DETECT_PACKETS
            self._detect_prev = None
            self._pkt_mode = None
            self._started_at = time.time()
            self._log("Счётчики сброшены (старт заново)")
        return {"ok": True}

    def tick_stats(self):
        """Закрывает интервал: возвращает статистику со значением пакетов
        за окно, затем обнуляет окно. Битрейт считается по факту окна."""
        now = time.time()
        with self._lock:
            elapsed = now - self._last_tick
            if elapsed <= 0:
                elapsed = 0.001
            self._bitrate_kbps = (self._interval_bytes * 8) / (elapsed * 1000.0)
            window_packets = self._interval_packets
            self._interval_bytes = 0
            self._interval_packets = 0
            self._last_tick = now
        st = self.get_stats()
        st["interval_packets"] = window_packets
        return st
