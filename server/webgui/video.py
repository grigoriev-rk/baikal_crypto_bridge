#!/usr/bin/env python3
"""
video.py — окно видео в панели приёмника: MJPEG-транскод принятого потока.

Тракт: шлюз -> ReceiverCore (:5006) -> [tap-копия] -> 127.0.0.1:5007 ->
ffmpeg (MPEG-TS -> MJPEG, низкая задержка) -> HTTP multipart/x-mixed-replace
-> <img> в браузере.

Почему MJPEG: без сторонних JS-библиотек (hls.js/dash), работает в любом
браузере, задержка ~1-2 с (старт до первого кадра ~3 с: присоединение к
H.264-потоку посреди GOP + probe), для камеры 640x480@25 достаточно. Звук
не передаётся (в эталонной команде источника он и так выключен: -an).

ffmpeg ищется: сначала %LOCALAPPDATA%/baikal_tools/**/ffmpeg.exe (проверенная
сборка проекта), затем PATH. Порядок важен: в PATH может оказаться чужая
сборка (например, WinGet Gyan.FFmpeg), у которой image2pipe в stdout-пайп
работает нестабильно (мгновенный выход процесса).
"""
import os
import glob
import shutil
import socket
import subprocess
import threading
import time

TAP_PORT = 5007            # внутренний UDP-порт ретрансляции (loopback only)
FFMPEG_READ = "udp://127.0.0.1:%d?fifo_size=1000000&overrun_nonfatal=1" % TAP_PORT
STALL_TIMEOUT_S = 20       # ffmpeg молчит по stdout дольше — убить (watchdog)


_FFMPEG_PATH = None


def find_ffmpeg():
    """Кэшируется: рекурсивный glob по baikal_tools на каждой /api/video
    занимал ~5 с и подтормаживал бейдж (грабль № 33)."""
    global _FFMPEG_PATH
    if _FFMPEG_PATH is not None:
        return _FFMPEG_PATH
    # env-override (.env: BAIKAL_FFMPEG_DIR) — приоритет над baikal_tools/PATH
    env_dir = os.environ.get("BAIKAL_FFMPEG_DIR")
    if env_dir and os.path.isdir(env_dir):
        hits = glob.glob(os.path.join(env_dir, "**", "ffmpeg.exe"),
                         recursive=True)
        if hits:
            _FFMPEG_PATH = hits[0]
            return _FFMPEG_PATH
    hits = glob.glob(os.path.expandvars(
        r"%LOCALAPPDATA%\baikal_tools\**\ffmpeg.exe"), recursive=True)
    _FFMPEG_PATH = hits[0] if hits else shutil.which("ffmpeg")
    return _FFMPEG_PATH


def port_busy(port):
    """True, если UDP-порт уже занят (например, зомби-ffmpeg от убитой панели)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        s.close()


class MjpegStreamer:
    """Запускает ffmpeg на tap-порт и отдаёт генератор JPEG-кадров
    (multipart/x-mixed-replace). Один процесс на всех зрителей."""

    def __init__(self):
        self._proc = None
        self._lock = threading.Lock()
        self._viewers = 0
        self._last_frame_at = None
        self._frames = 0
        self._error = None
        self._last_output_at = None
        self._wd_thread = None
        self._dbg = None
        self._job = None

    def status(self):
        return {
            "ffmpeg_found": find_ffmpeg() is not None,
            "ffmpeg_path": find_ffmpeg(),
            "running": self._proc is not None,
            "viewers": self._viewers,
            "frames": self._frames,
            "last_frame_age_s": (
                round(time.time() - self._last_frame_at, 1)
                if self._last_frame_at else None),
            "error": self._error,
            "gen_error": getattr(self, "_gen_error", None),
            "tap_port": TAP_PORT,
        }

    def _spawn(self):
        exe = find_ffmpeg()
        if not exe:
            self._error = "ffmpeg не найден (%LOCALAPPDATA%\\baikal_tools / PATH)"
            return False
        if port_busy(TAP_PORT):
            self._error = (
                "UDP-порт %d занят — вероятно, остался зомби-ffmpeg от "
                "убитой панели. Лечение: taskkill /F /IM ffmpeg.exe, "
                "затем обновите страницу." % TAP_PORT)
            return False
        cmd = [
            exe, "-hide_banner", "-loglevel", "error",
            "-fflags", "nobuffer", "-flags", "low_delay",
            # быстрый старт: дефолтный probe (~5 с анализа) не нужен превью
            "-analyzeduration", "0", "-probesize", "500k",
            "-i", FFMPEG_READ,
            "-an", "-sn", "-dn",
            "-vf", "fps=15,scale=640:-2",
            "-q:v", "5",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-",
        ]
        try:
            self._dbg = open(os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "ffmpeg_stderr.log"), "wb")
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=self._dbg,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as e:
            self._error = "запуск ffmpeg: %s" % e
            self._proc = None
            return False
        # Job Object c kill-on-close: ffmpeg умирает вместе с панелью,
        # даже если панель убили жёстко (грабль № 31)
        try:
            from streamer_core import _job_spawn, _job_assign
            self._job = _job_spawn()
            _job_assign(self._job, self._proc)
        except Exception:
            self._job = None
        self._error = None
        self._last_output_at = time.time()
        self._start_watchdog()
        return True

    def _start_watchdog(self):
        """Убивает ffmpeg, если тот молчит по stdout дольше STALL_TIMEOUT_S
        (нет входного потока / завис). Блокирующий read() в генераторе при
        этом вернёт EOF и зритель получит аккуратное завершение."""
        if self._wd_thread is not None and self._wd_thread.is_alive():
            return

        def watchdog():
            while True:
                time.sleep(2)
                proc = self._proc
                if proc is None:
                    return
                if time.time() - self._last_output_at > STALL_TIMEOUT_S:
                    self._error = ("ffmpeg молчит >%d с — остановлен "
                                   "(нет входного потока?)"
                                   % STALL_TIMEOUT_S)
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    # ВАЖНО: сбросить handle, иначе следующий зритель
                    # подключится к мёртвому процессу (мгновенный EOF,
                    # вечный чёрный экран — грабль № 33)
                    with self._lock:
                        if self._proc is proc:
                            self._proc = None
                    return

        self._wd_thread = threading.Thread(target=watchdog, daemon=True)
        self._wd_thread.start()

    def _kill(self):
        if self._proc is not None:
            try:
                self._proc.kill()
            except OSError:
                pass
            self._proc = None
        # закрытие job-хендля добивает всё дерево процесса
        _job = getattr(self, "_job", None)
        if _job:
            try:
                from streamer_core import _job_close
                _job_close(_job)
            except Exception:
                pass
            self._job = None
        if self._dbg is not None:
            try:
                self._dbg.close()
            except OSError:
                pass
            self._dbg = None

    def frames(self):
        """Генератор multipart-ответа. По смерти последнего зрителя ffmpeg
        останавливается (экономия CPU), новый клиент перезапускает.
        Если ffmpeg запустить не удалось — сразу закрываем поток (статус
        ошибки виден в бейдже через /api/video)."""
        with self._lock:
            self._viewers += 1
            if self._proc is None:
                self._spawn()
            proc = self._proc
        if proc is None:
            with self._lock:
                self._viewers -= 1
            return
        boundary = "baikalframe"
        # Формирование границ multipart: %s в bytes-формате требует bytes
        # (b"...%s" % str -> TypeError), поэтому boundary кодируем заранее.
        frame_sep = (b"\r\n--%s\r\nContent-Type: image/jpeg\r\n\r\n"
                     % boundary.encode())
        yield ("--%s\r\nContent-Type: image/jpeg\r\n\r\n" % boundary).encode()
        try:
            buf = b""
            while True:
                chunk = proc.stdout.read(4096)
                if not chunk:
                    self._gen_error = (
                        "ffmpeg stdout закрыт, exitcode=%s" % proc.poll())
                    break
                self._last_output_at = time.time()
                buf += chunk
                # вырезаем полные JPEG (SOI ... EOI) из потока image2pipe
                while True:
                    soi = buf.find(b"\xff\xd8")
                    if soi < 0:
                        buf = b""
                        break
                    if soi > 0:
                        buf = buf[soi:]
                    eoi = buf.find(b"\xff\xd9", 2)
                    if eoi < 0:
                        break
                    frame = buf[:eoi + 2]
                    buf = buf[eoi + 2:]
                    if len(frame) > 200:  # защита от мусорных микрокадров
                        self._frames += 1
                        self._last_frame_at = time.time()
                        yield frame + frame_sep
        finally:
            with self._lock:
                self._viewers -= 1
                # мёртвый процесс не должен встречать следующих зрителей:
                # сбрасываем handle, чтобы новый клиент перезапустил ffmpeg
                if self._proc is proc and proc.poll() is not None:
                    self._proc = None
                if self._viewers <= 0:
                    self._viewers = 0
                    self._kill()

    def stop(self):
        with self._lock:
            self._viewers = 0
            self._kill()

