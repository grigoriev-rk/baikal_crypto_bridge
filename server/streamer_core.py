#!/usr/bin/env python3
"""
streamer_core.py — ядро источника видеопотока (сторона ноутбука-источника).

Управляет процессом ffmpeg:
  * три режима источника: тест-паттерн (lavfi testsrc2), файл, камера (dshow);
  * машиночитаемая статистика: ffmpeg запускается с -progress pipe:1 -nostats
    и отдаёт в stdout пары key=value (frame, fps, bitrate, total_size, speed...);
  * автоперезапуск при падении, stderr в лог-файл, зачистка зомби при старте
    (грабли № 25: транскодер переживает жёстко убитого родителя);
  * самопроверка канала: короткий прогон в loopback с UDP-sink — сразу видно,
    что кодер и UDP-отправка работают, не дожидаясь приёмника;
  * список камер через `ffmpeg -list_devices true -f dshow -i dummy`.

Параметры трансляции — по network_scheme.md (эталон Этапа 1):
H.264 MPEG-TS, GOP 30 + repeat-headers, pkt_size=1316, muxrate строго ДО
выходного URL (грабль № 26: опции после URL ffmpeg игнорирует).
"""
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import json
from collections import deque
from pathlib import Path

# Маркер в командной строке ffmpeg: по нему зачистка зомби отличает НАШИ
# процессы от чужих ffmpeg пользователя.
MARKER = "baikal-streamgui"

LOOPBACK_PORT = 50066          # порт UDP-sink для самопроверки канала
PACER_PORT = 50060             # локальный UDP-порт пейсера: ffmpeg шлёт сюда,
                               # пейсер перешлияет на плату ровным темпом
PACER_BUCKET_BYTES = 8192       # макс. байт "мгновенно" (№ 43/44: 4096 вызывал
                                # переполнение очереди пейсера — токены терялись
                                # на cap в паузах между глотками; 8192 = оптимум)
PACER_QMAX = 512               # жёсткий предел очереди пейсера (темп
                               # ограничивает байтовое ведро, не очередь)
PACER_WIRE_GAP = 0.00013       # мин. интервал между датаграммами в пачке, с
                               # (межкадровый интервал 100 Мбит ~105 мкс +
                               # запас; замер № 45: пачки 8 КБ «разом» дают
                               # -1.8% молчаливых потерь на USB-NIC/W5500,
                               # проводной темп их убирает)
READ_STALL_MS = 100.0          # № 55: пауза чтения входа pipe-пейсера,
                               # считающаяся «подозрением на душение»
                               # (кадр 25 к/с = 40 мс; норма — 0 пауз)
CREATE_NO_WINDOW = 0x08000000  # Windows: не всплывает консольное окно

# № 46 (Chrome-баг), № 55: транспорт ffmpeg -> пейсер. ДЕФОЛТ "pipe":
# stdout ffmpeg читается пейсером напрямую — backpressure, потери на
# участке ffmpeg->пейсер физически невозможны. Причины флипа с "udp":
# (1) в udp-режиме дропы происходят в ЯДРЕ Windows ДО recvfrom и невидимы
# для телеметрии пейсера (rx==tx при потерях — ложная «чистота»);
# (2) pipe проверен: A/B № 46 PASS, soak-2 60 мин бит-в-бит (№ 52).
# "udp" остаётся отладочной опцией (BAIKAL_PACER_TRANSPORT=udp).
PACER_TRANSPORT = os.environ.get("BAIKAL_PACER_TRANSPORT", "pipe").lower()
# № 46: буфер отправки ffmpeg на localhost (дефолт Windows ~64 КБ — мал
# при бёрстах; 1 МБ съедает проблему переполнения до recvfrom)
FFMPEG_UDP_BUFSIZE = int(os.environ.get("BAIKAL_FFMPEG_UDP_BUFSIZE",
                                        "1048576"))

LOG_PATH = Path(__file__).resolve().parent / "streamgui_ffmpeg_stderr.log"
PV_LOG_PATH = Path(__file__).resolve().parent / "streamgui_preview_stderr.log"
CONFIG_PATH = Path(__file__).resolve().parent / "streamgui" / "config.json"

# Классификация ошибок ffmpeg -> человекочитаемая подсказка в журнал GUI.
# Ключевые слова ищутся в нижнем регистре хвоста stderr.
ERROR_HINTS = [
    (("error during demuxing", "i/o error"),
     "Камера открылась, но не отдаёт кадры через DirectShow (I/O error). "
     "Так ведут себя MIPI/IPU6-камеры современных ноутбуков и виртуальные "
     "камеры Windows: они работают только через Media Foundation, который "
     "ffmpeg-dshow не использует. Проверьте картинку в приложении «Камера» "
     "Windows: если там изображение есть, эту камеру через ffmpeg не "
     "прочитать — используйте тест-паттерн или файл (на ПК с обычной "
     "USB-UVC камерой камерный режим заработает)."),
    (("access denied", "access is denied", "being used by another"),
     "Камера занята другим приложением или запрещена настройками "
     "конфиденциальности (Параметры -> Конфиденциальность -> Камера). "
     "Закройте приложения с камерой и повторите."),
    (("could not find video device", "device not found",
      "could not run filter"),
     "Устройство с таким именем не найдено — обновите список камер "
     "(имя могло смениться после переподключения)."),
]


def find_ffmpeg():
    """Порядок поиска: env-override (.env: BAIKAL_FFMPEG_DIR), проверенная
    сборка проекта (baikal_tools, два типовых расклада), затем PATH.
    (грабли № 25: winget-сборка Gyan.FFmpeg 9.0.2 умирает в image2pipe-пайпе)."""
    env_dir = os.environ.get("BAIKAL_FFMPEG_DIR")
    if env_dir and os.path.isdir(env_dir):
        cand = Path(env_dir) / "bin" / "ffmpeg.exe"
        if cand.is_file():
            return str(cand)
        hits = sorted(Path(env_dir).glob("**/ffmpeg.exe"))
        if hits:
            return str(hits[0])
    la = os.environ.get("LOCALAPPDATA", "")
    for sub in ("ffmpeg-master-latest-win64-gpl/bin/ffmpeg.exe",):
        cand = Path(la) / "baikal_tools" / sub
        if cand.is_file():
            return str(cand)
    hits = sorted(Path(la).glob("baikal_tools/**/ffmpeg.exe"))
    if hits:
        return str(hits[0])
    return shutil.which("ffmpeg")


def _win_flags(priority_class=None):
    """CREATE_NO_WINDOW + класс приоритета (№ 46: защита от EcoQoS/Power
    Throttling — при открытом Chrome фоновые процессы могут душиться)."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW
        if priority_class:
            flags |= priority_class
    return flags


# Классы приоритета (№ 46)
HIGH_PRIORITY_CLASS = 0x00000080
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000


def _power_throttle_off(handle):
    """Отключает Power Throttling процесса (№ 46/54): запрещаем Windows
    переводить процесс в EcoQoS и игнорировать таймер 1 мс (совет Gemini
    по багу «Chrome -> 50% потерь»).

    NB: PROCESS_POWER_THROTTLING_STATE — 8 байт {ControlField, StateMask};
    ControlField=0x1|0x4 (EXECUTION_SPEED | IGNORE_TIMER_RESOLUTION),
    StateMask=0 для обоих = «не душить, таймер уважать». Передача 4-байто-
    вого буфера (прошлая версия) вызов не применяла."""
    if os.name != "nt":
        return
    try:
        # {DWORD ControlField; DWORD StateMask;}
        buf = (ctypes.c_uint32 * 2)(0x1 | 0x4, 0)
        ctypes.windll.kernel32.SetProcessInformation(
            int(handle), 4,                      # ProcessPowerThrottling
            ctypes.byref(buf), ctypes.sizeof(buf))
    except Exception:
        pass


def _self_boost():
    """№ 54: поднять приоритет и запретить EcoQoS для СЕБЯ (процесса
    streamgui). В pipe-режиме пейсер живёт здесь: если Chrome переводит
    фоновый python.exe в EcoQoS, sendto замедляется и очередь пейсера
    переполняется (это и есть «открыл Chrome -> 50% потерь»)."""
    if os.name != "nt":
        return
    try:
        k32 = ctypes.windll.kernel32
        k32.SetPriorityClass(k32.GetCurrentProcess(), HIGH_PRIORITY_CLASS)
        _power_throttle_off(k32.GetCurrentProcess())
    except Exception:
        pass


# ---------- Job Object: ffmpeg умирает вместе с GUI (грабль № 31) ----------
# Проблема: панель, запущенная в фоне/скрыто, переживает VS Code, а её
# супервизор ВОСКРЕШАЕТ убитого ffmpeg — процесс нельзя убить, пока жива
# панель. Решение: каждый ffmpeg привязывается к Job Object с флагом
# JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE — при смерти родителя ОС убивает
# ребёнка гарантированно, на уровне ядра.
if os.name == "nt":
    import ctypes

    class _JOB_BASIC_LIMIT_INFO(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _JOB_IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in (
            "ReadOperationCount", "WriteOperationCount",
            "OtherOperationCount", "ReadTransferCount",
            "WriteTransferCount", "OtherTransferCount")]

    class _JOB_EXTENDED_LIMIT_INFO(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOB_BASIC_LIMIT_INFO),
            ("IoInfo", _JOB_IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    JOB_KILL_ON_CLOSE = 0x2000
    _JobObjectExtendedLimitInformation = 9


def _job_spawn():
    """Создаёт Job Object с kill-on-close (None вне Windows / при ошибке)."""
    if os.name != "nt":
        return None
    k32 = ctypes.windll.kernel32
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _JOB_EXTENDED_LIMIT_INFO()
    info.BasicLimitInformation.LimitFlags = JOB_KILL_ON_CLOSE
    if not k32.SetInformationJobObject(
            job, _JobObjectExtendedLimitInformation,
            ctypes.byref(info), ctypes.sizeof(info)):
        k32.CloseHandle(job)
        return None
    return job


def _job_assign(job, proc):
    """Привязывает процесс к Job Object."""
    if job:
        ctypes.windll.kernel32.AssignProcessToJobObject(
            job, int(proc._handle))


def _job_close(job):
    """Закрывает хендль: с kill-on-close это убивает все процессы задания."""
    if job:
        ctypes.windll.kernel32.CloseHandle(job)


def cleanup_zombies():
    """Убивает зомби-ffmpeg от предыдущего жёстко завершённого запуска GUI:
    процесс переживает родителя и продолжает слать поток на шлюз."""
    script = ('Get-CimInstance Win32_Process -Filter "Name=\'ffmpeg.exe\'" | '
              'ForEach-Object { "{0}|{1}" -f $_.ProcessId, $_.CommandLine }')
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, errors="replace",
            timeout=30).stdout
    except Exception:
        return
    for line in out.splitlines():
        if MARKER not in line:
            continue
        pid = line.strip().split("|", 1)[0].strip()
        if pid.isdigit():
            subprocess.run(["taskkill", "/F", "/PID", pid],
                           capture_output=True, timeout=5)
            print("[*] Убит зомби-ffmpeg (PID %s) от прошлого запуска" % pid)


def udpstats():
    """№ 46: счётчики UDP-стека Windows (netsh int ipv4 show udpstats).
    Datagrams Received Errors растёт при дропах в буферах ПРИЁМНЫХ сокетов
    (в т.ч. localhost:50060 пейсера) — дропы ядра, невидимые телеметрии
    пейсера. Ключевой дискриминатор бага «Chrome -> 50% потерь»."""
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(
            ["netsh", "int", "ipv4", "show", "udpstats"],
            capture_output=True, text=True, errors="replace",
            timeout=10).stdout
    except Exception:
        return None
    res = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.rsplit(":", 1)
            key = k.strip().lower()
            try:
                res[key] = int(v.strip().replace(".", "")
                               .replace(",", "").replace(" ", ""))
            except ValueError:
                continue
    return res or None


DEFAULTS = {
    "target_ip": "10.50.1.10",    # ETH1 шлюза (источник шлёт сюда); схема 10.50.x.x на время хакатона
    "target_port": 5006,
    "mode": "pattern",           # pattern | file | camera
    "file_path": "",
    "camera_name": "",
    "bitrate_kbps": 1500,
    "width": 640,
    "height": 480,
    "fps": 25,
}


class StreamerCore:
    """Менеджер ffmpeg-стримера с машиночитаемой статистикой."""

    def __init__(self):
        self.cfg = dict(DEFAULTS)
        self._load_config()
        self.ffmpeg = find_ffmpeg()
        self._proc = None
        self._lock = threading.Lock()
        self.want_running = False    # намерение вести трансляцию (для супервизора)
        self.restarts = 0
        self.started_at = None
        self.progress = {}           # последние key=value из -progress pipe:1
        self.events = deque(maxlen=50)
        self._stop_reader = threading.Event()
        self._log_fh = None
        self._pv_fh = None
        self._job = None             # Job Object трансляции (kill-on-close)
        self._pv_job = None          # Job Object превью
        self._gen = 0                # поколение процесса (защита от штампеда супервизоров)
        # превью (ffmpeg -> MJPEG pipe): показывает то, что реально уходит в кодер
        self._pv = None              # процесс превью
        self._pv_gen = 0
        self._pv_frames = 0
        self._pv_last = None
        self._pv_buf = b""
        self._pv_on = False
        # пейсер: сглаживание покадровых глотков mpegts-муксера (№ 38)
        self._pacer_sock = None
        self._pacer_stats = None

    # ---------- события / журнал ----------

    def log(self, text):
        self.events.appendleft((time.time(), text))

    # ---------- конфиг ----------

    def _load_config(self):
        try:
            self.cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass  # нет файла / битый — работаем на дефолтах

    def save_config(self, updates=None):
        if updates:
            self.cfg.update(updates)
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                json.dumps(self.cfg, ensure_ascii=False, indent=2),
                encoding="utf-8")
            return True
        except Exception as e:
            self.log("Ошибка сохранения конфига: %s" % e)
            return False

    # ---------- сборка команды ----------

    def muxrate_kbps(self):
        """CBR-muxrate чуть выше битрейта кодера (эталон: 1500k -> 1600k).
        Грабль № 26: без muxrate VBR-пачки кадра переполняют RX-буфер W5500."""
        return int(self.cfg["bitrate_kbps"]) + 100

    def build_command(self, target_ip=None, target_port=None, duration=None):
        c = self.cfg
        if target_ip is not None:
            # явная цель (loopback-самопроверка) — напрямую, без пейсера
            ip = target_ip
            port = target_port if target_port is not None else c["target_port"]
        else:
            # штатный старт: ffmpeg шлёт на ЛОКАЛЬНЫЙ пейсер, который
            # перешлияет на плату ровным темпом. Причина (№ 38, доказано
            # AB-тестом): mpegts-муксер выдаёт TS покадровыми глотками до
            # ~96 КБ за 10 мс — RX-буфер W5500 (14 КБ) переполняется,
            # хвост глотка молча отбрасывается (~70% датаграмм).
            ip, port = "127.0.0.1", PACER_PORT
        cmd = [self.ffmpeg, "-hide_banner"]
        mode = c["mode"]
        if mode == "pattern":
            # -re ОБЯЗАТЕЛЕН: lavfi генерирует кадры со скоростью кодера
            # (17x realtime), без пейсинга UDP бьёт ~44 Мбит/с и переполняет
            # любой буфер (найдено e2e-прогоном эмулятора)
            cmd += ["-re", "-f", "lavfi",
                    "-i", "testsrc2=size=%dx%d:rate=%d" %
                    (c["width"], c["height"], c["fps"])]
        elif mode == "file":
            cmd += ["-re", "-stream_loop", "-1", "-i", c["file_path"]]
        elif mode == "camera":
            cmd += ["-f", "dshow", "-i", "video=%s" % c["camera_name"]]
            # ПРИНУДИТЕЛЬНЫЙ fps+scale (грабль № 37): камера отдаёт кадры
            # своим темпом (в тёмной комнате автоэкспозиция роняет до 5-10 к/с),
            # кадр 1080p занимает ~30+ КБ TS - пачка между кадрами переполняет
            # RX-буфер платы 14 КБ, W5500 молча отбрасывает хвост (потери ~50%).
            # fps=25 (дублирование/прореживание кадров) делает поток равномерным,
            # scale уменьшает кадр - оба параметра берём из config.json.
            cmd += ["-vf", "fps=%d,scale=%d:%d" %
                    (int(c["fps"]), int(c["width"]), int(c["height"]))]
        else:
            raise ValueError("Неизвестный режим источника: %r" % mode)
        if duration:
            cmd += ["-t", str(duration)]
        kb = int(c["bitrate_kbps"])
        cmd += [
            "-vcodec", "libx264",
            "-preset", "ultrafast", "-tune", "zerolatency",
            "-g", "30", "-keyint_min", "30",
            "-x264-params", "repeat-headers=1",
            "-an",
            "-b:v", "%dk" % kb,
            "-minrate", "%dk" % kb, "-maxrate", "%dk" % kb,
            "-bufsize", "%dk" % (kb * 2 // 10),
            "-f", "mpegts",
            "-muxrate", "%dk" % self.muxrate_kbps(),   # строго ДО URL
            "-metadata", "service_provider=%s" % MARKER,  # маркер зомби-зачистки
        ]
        if PACER_TRANSPORT == "pipe" and target_ip is None:
            # № 46: выход в stdout (-progress убран — он конфликтует за pipe);
            # пейсер читает поток сам. Темп гарантирован бакетом, а не -re.
            cmd += ["-f", "mpegts", "pipe:1"]
        else:
            cmd += ["-progress", "pipe:1", "-nostats"]
            if target_ip == "127.0.0.1" and port == PACER_PORT:
                # № 46: явный большой SO_SNDBUF для sendto в localhost
                cmd[-1] = ("udp://%s:%d?pkt_size=1316&buffer_size=%d"
                           % (ip, port, FFMPEG_UDP_BUFSIZE))
            else:
                cmd += ["udp://%s:%d?pkt_size=1316" % (ip, port)]
        return cmd

    # ---------- старт / стоп ----------

    def start(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return {"ok": False, "error": "уже запущено"}
            if not self.ffmpeg:
                self.log("ffmpeg не найден (baikal_tools / PATH)")
                return {"ok": False, "error": "ffmpeg не найден"}
            if self.cfg["mode"] == "file" and not self.cfg["file_path"]:
                return {"ok": False, "error": "не указан путь к файлу"}
            if self.cfg["mode"] == "camera" and not self.cfg["camera_name"]:
                return {"ok": False, "error": "не выбрана камера"}
            # камера — exclusive-ресурс dshow: превью обязано отпустить устройство
            if self._pv and self._pv.poll() is None:
                self.log("Остановка превью перед стартом трансляции "
                         "(камера занята превью)")
                self._kill_pv()
                time.sleep(0.5)   # время драйверу на освобождение устройства
            self.want_running = True
            self._start_process()
            return {"ok": True}

    def _start_process(self):
        """Спавн ffmpeg + потоки чтения. Вызывается под lock."""
        try:
            if self._log_fh:
                self._log_fh.close()
            self._log_fh = open(LOG_PATH, "wb")
            cmd = self.build_command()
            self._gen += 1
            gen = self._gen
            self._pacer_stop()      # № 43-бис: при автоперезапуске старый
                                    # сокет пейсера оставался занятым -> новый
                                    # не биндился, поток шёл БЕЗ пейсера
            pipe_ts = PACER_TRANSPORT == "pipe"
            _self_boost()               # № 54: пейсер живёт в ЭТОМ процессе —
                                        # Chrome не должен его душить (EcoQoS)

            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL if not pipe_ts
                else subprocess.PIPE,
                stderr=self._log_fh,
                stdin=subprocess.DEVNULL,
                creationflags=_win_flags(ABOVE_NORMAL_PRIORITY_CLASS))
            _job_close(self._job)
            self._job = _job_spawn()
            _job_assign(self._job, self._proc)
            _power_throttle_off(self._proc._handle)   # № 46: EcoQoS off
            self.started_at = time.time()
            self.progress = {}
            self._stop_reader.clear()
            if pipe_ts:
                # № 46: TS читается пейсером прямо из stdout — дропов на
                # localhost нет физически (backpressure); -progress нет
                threading.Thread(target=self._pacer_pipe_loop,
                                 daemon=True).start()
                threading.Thread(target=self._supervisor, args=(gen,),
                                 daemon=True).start()
            else:
                threading.Thread(target=self._reader, daemon=True).start()
                threading.Thread(target=self._supervisor, args=(gen,),
                                 daemon=True).start()
                self._pacer_start()
            self.log("Трансляция запущена (PID %d) -> %s -> %s:%d, "
                     "muxrate %dk" %
                     (self._proc.pid,
                      "pipe" if pipe_ts else "пейсер(udp)",
                      self.cfg["target_ip"], self.cfg["target_port"],
                      self.muxrate_kbps()))
        except Exception as e:
            self.log("Ошибка запуска ffmpeg: %s" % e)
            self.want_running = False

    def stop(self, manual=True):
        with self._lock:
            if manual:
                self.want_running = False
            proc, self._proc = self._proc, None
            self._stop_reader.set()
            self._pacer_stop()
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            if manual and self.started_at:
                self.log("Трансляция остановлена (аптайм %d с)" %
                         (time.time() - self.started_at))
                self.started_at = None
            if self._log_fh:
                self._log_fh.close()
                self._log_fh = None
            _job_close(self._job)
            self._job = None
        return {"ok": True}

    # ---------- фоновые потоки ----------

    def _reader(self):
        """Читает stdout ffmpeg: пары key=value из -progress pipe:1."""
        proc = self._proc
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k in ("frame", "fps", "total_size", "out_time_us",
                         "dup_frames", "drop_frames", "bitrate", "speed"):
                    self.progress[k] = v
        except Exception:
            pass

    def _supervisor(self, gen):
        """Следит за процессом: автоперезапуск при падении, если поток нужен.
        gen: уходит, если его поколение сменилось (перезапуском/остановкой)."""
        while self.want_running and gen == self._gen:
            time.sleep(1)
            if gen != self._gen:
                return
            proc = self._proc
            if proc is None or proc.poll() is None:
                continue
            rc = proc.returncode
            uptime = time.time() - (self.started_at or time.time())
            self.log("ffmpeg завершился, код %d (аптайм %d с)" % (rc, uptime))
            # Подсказка нужна при ЛЮБОМ быстром выходе: dshow-камера при
            # I/O error завершается с кодом 0 (как EOF), это тоже падение.
            if uptime < 10:
                hint = self._error_hint()
                if hint:
                    self.log("Причина: %s" % hint)
                else:
                    tail = self._stderr_tail()
                    if tail:
                        self.log("stderr: %s" % tail)
            if not self.want_running:
                break
            if uptime < 10 and self.restarts >= 3:
                self.log("3 быстрых падения подряд — автоперезапуск отключён, "
                         "смотрите лог stderr")
                self.want_running = False
                break
            self.restarts += 1
            self.log("Автоперезапуск (%d)…" % self.restarts)
            with self._lock:
                if self.want_running:
                    self._start_process()

    def _stderr_tail(self):
        try:
            text = LOG_PATH.read_bytes()[-1500:].decode("utf-8", "replace")
            return " ".join(text.split())[-300:]
        except Exception:
            return ""

    def _error_hint(self, path=LOG_PATH):
        """Классифицирует хвост stderr: возвращает подсказку или None."""
        try:
            low = Path(path).read_bytes()[-4000:].decode("utf-8",
                                                         "replace").lower()
        except Exception:
            return None
        for keys, hint in ERROR_HINTS:
            if all(k in low for k in keys):
                return hint
        return None

    # ---------- пейсер: сглаживание покадровых глотков (№ 38, № 43) ----------

    def _pacer_bps(self):
        """Темп пейсера в БАЙТАХ/с = muxrate (CBR муксера живёт в байтах).

        № 43: старый бакет считал токены в ДАТАГРАММАХ (muxrate/1316 дат/с),
        но mpegts-муксер заканчивает каждый кадровый слот коротким хвостом
        (188..1128 Б), средняя датаграмма ~1231 Б, а не 1316. Реальный темп
        в датаграммах = muxrate/среднее ≈ 162/с > 152/с бакета → очередь
        росла до PACER_QMAX и пейсер ВЕЧНО ронял ~6% хвостов (drop=31859 за
        3076 с на живом стенде). Теперь ведро байтовое: sum(len(datagram)) =
        muxrate ровно, число датаграмм любое."""
        return max(self.muxrate_kbps() * 1000.0 / 8.0, 1000.0)

    def _pacer_interval(self):
        """Совместимость: интервал «идеальной» 1316-Б датаграммы, с."""
        return 1316.0 / self._pacer_bps()

    def _pacer_start(self):
        """Включает пейсер: UDP 127.0.0.1:PACER_PORT -> токен-бакет -> цель.
        Вызывается под lock после старта ffmpeg."""
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            except OSError:
                pass
            s.bind(("127.0.0.1", PACER_PORT))
            s.settimeout(0.003)
            try:
                s.ioctl(socket.SIO_UDP_CONNRESET, False)   # № 33
            except (AttributeError, OSError):
                pass
        except OSError as e:
            self.log("Пейсер НЕ включён (порт %d занят?): %s — ffmpeg, "
                     "похоже, шлёт мимо; возможны потери пачек" %
                     (PACER_PORT, e))
            try:
                if s:
                    s.close()
            except Exception:
                pass
            self._pacer_sock = None
            self._pacer_stats = None
            return
        self._pacer_sock = s
        self._pacer_stats = {"rx": 0, "tx": 0, "drop": 0, "err": 0, "qmax": 0,
                             "rx_bytes": 0, "tx_bytes": 0, "drop_bytes": 0}
        # wall-трекер (№ 46): честный темп «в сеть» против media-битрейта
        self._p_wall_t = time.time()
        self._p_wall_b = 0
        self._p_wall_kbps = 0.0
        threading.Thread(target=self._pacer_loop, daemon=True).start()
        self.log("Пейсер включён: 127.0.0.1:%d -> %s:%d (бакет %d Б, "
                 "%.0f кбит/с)" % (PACER_PORT, self.cfg["target_ip"],
                                   int(self.cfg["target_port"]),
                                   PACER_BUCKET_BYTES, self._pacer_bps() * 8
                                   / 1000.0))

    def _pacer_stop(self):
        """Гасит пейсер: закрытие сокета завершает поток (_pacer_loop)."""
        s, self._pacer_sock = self._pacer_sock, None
        if s:
            try:
                s.close()
            except Exception:
                pass

    def _pacer_pipe_loop(self):
        """№ 46, транспорт pipe (№ 55 — дефолт): читает TS из stdout ffmpeg
        и шлёт на цель с тем же байтово-честным темпом, что и UDP-пейсер.
        Чтение блокирующее: если сеть не успевает, ffmpeg упрётся в pipe
        (backpressure) — дропы на участке ffmpeg->пейсер физически
        невозможны. Буферизация: накапливаем >=1316 Б, режем на датаграммы.

        № 55 — телеметрия душения (дискриминация «браузер душит источник»):
        - read_gap_max_ms — максимальная блокировка read1() (медленный вход
          ffmpeg: EcoQoS/приоритет кодера/медленная камера);
        - read_stalls    — число пауз входа > READ_STALL_MS (100 мс): при
          кадре 25 к/с (40 мс) норма 0; сотни — вход реально душится;
        - sched_lag_max_ms — макс. отставание отправки от расписания
          (задержки самого python-пейсера: планирование/EcoQoS процесса).
        Три счётчика уходят в /api/stats; если все около нуля при потерях — софт
        источника чист, искать в USB-NIC/тракте (tools_diag55/nic_ab).

        № 55 — антибёрст: междатаграммный зазор на проводе не может быть
        меньше PACER_WIRE_GAP (130 мкс) даже после паузы входа — защита
        USB-NIC/W5500 от «серий после паузы» (замер № 45: пачки «разом»
        дают молчаливые потери на USB-NIC). Долг расписания НЕ накапли-
        вается (сброс при отставании > 0.5 мс, как раньше): накопление
        добавило бы до четверти секунды латентности живому видео без выи-
        грыша в профиле — соседние датаграммы и так разнесены на len/rate
        ≈ 6.6 мс, а сброс лишь делает одну датаграмму «немедленной»."""
        stats = self._pacer_stats = {"rx": 0, "tx": 0, "drop": 0, "err": 0,
                                     "qmax": 0, "rx_bytes": 0, "tx_bytes": 0,
                                     "drop_bytes": 0,
                                     "read_stalls": 0,
                                     "read_gap_max_ms": 0.0,
                                     "sched_lag_max_ms": 0.0}
        self._p_wall_t = time.time()
        self._p_wall_b = 0
        self._p_wall_kbps = 0.0
        target = (self.cfg["target_ip"], int(self.cfg["target_port"]))
        rate = self._pacer_bps()
        next_send_t = None
        last_wire_t = 0.0          # момент предыдущего sendto (антибёрст)
        timer_set = False
        try:
            if os.name == "nt":
                import ctypes as _ct
                _ct.windll.winmm.timeBeginPeriod(1)
                timer_set = True
        except Exception:
            timer_set = False
        buf = b""
        proc = self._proc
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            tx.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024 * 1024)
        except OSError:
            pass
        try:
            stream = proc.stdout
            while proc.poll() is None:
                t_read0 = time.perf_counter()
                # read1: вернуть всё, что ЕСТЬ (не ждать полных 64 КБ) —
                # честный профиль входа и меньшая буферная латентность
                chunk = stream.read1(65536)
                read_ms = (time.perf_counter() - t_read0) * 1000.0
                if read_ms > stats["read_gap_max_ms"]:
                    stats["read_gap_max_ms"] = read_ms
                if read_ms > READ_STALL_MS:
                    stats["read_stalls"] += 1
                if not chunk:
                    break
                buf += chunk
                stats["rx"] += 1
                stats["rx_bytes"] += len(chunk)
                while len(buf) >= 1316:
                    data, buf = buf[:1316], buf[1316:]
                    now = time.perf_counter()
                    if next_send_t is None or next_send_t < now - 0.0005:
                        next_send_t = now
                    wait = next_send_t - time.perf_counter()
                    if wait > 0.002:
                        time.sleep(wait - 0.0015)
                        while time.perf_counter() < next_send_t:
                            pass
                    elif wait > 0:
                        while time.perf_counter() < next_send_t:
                            pass
                    # антибёрст № 55: зазор от ПРЕДЫДУЩЕЙ датаграммы на
                    # проводе >= PACER_WIRE_GAP (недостающее — дозакрутка)
                    since_wire = time.perf_counter() - last_wire_t
                    if since_wire < PACER_WIRE_GAP:
                        while (time.perf_counter() - last_wire_t
                               < PACER_WIRE_GAP):
                            pass
                    lag_ms = max(0.0, time.perf_counter()
                                 - next_send_t) * 1000.0
                    if lag_ms > stats["sched_lag_max_ms"]:
                        stats["sched_lag_max_ms"] = lag_ms
                    try:
                        tx.sendto(data, target)
                        last_wire_t = time.perf_counter()
                        stats["tx"] += 1
                        stats["tx_bytes"] += len(data)
                    except OSError:
                        stats["err"] += 1
                    next_send_t += len(data) / rate
                    if time.perf_counter() - next_send_t > 0.2:
                        next_send_t = time.perf_counter()
                # хвост меньше 1316 ждёт добора в следующем чанке
                now_w = time.time()
                if now_w - self._p_wall_t >= 1.0:
                    inst = ((stats["tx_bytes"] - self._p_wall_b) * 8.0
                            / 1000.0 / (now_w - self._p_wall_t))
                    self._p_wall_kbps = (inst if not self._p_wall_kbps
                                         else self._p_wall_kbps * 0.6
                                         + inst * 0.4)
                    self._p_wall_b = stats["tx_bytes"]
                    self._p_wall_t = now_w
        except Exception as e:
            self.log("pipe-пейсер остановлен: %s" % e)
        finally:
            if timer_set:
                try:
                    import ctypes as _ct
                    _ct.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
            try:
                tx.close()
            except Exception:
                pass
            self.log("pipe-пейсер завершён (tx=%d, err=%d, пауз входа "
                     ">%d мс: %d, макс пауза %.0f мс)" %
                     (stats.get("tx", 0), stats.get("err", 0),
                      int(READ_STALL_MS), stats.get("read_stalls", 0),
                      stats.get("read_gap_max_ms", 0.0)))

    def _pacer_loop(self):
        """Токен-бакет в БАЙТАХ (№ 43): средний темп = muxrate Б/с,
        мгновенно не более PACER_BUCKET_BYTES (7.9 КБ < 14 КБ буфера платы).
        Стоимость датаграммы = её фактическая длина (хвосты 188..1128 Б
        учитываются честно — см. доку _pacer_bps). Любой глоток муксера
        (хоть 96 КБ) растягивается до профиля, безопасного для RX-буфера
        W5500. Порядок датаграмм — FIFO.

        Регресс № 41: шлём всё, что позволяют токены (пачка <= бакета),
        темп держит пополнение токенов по perf_counter."""
        stats = self._pacer_stats or {}
        q = deque()
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rate = self._pacer_bps()                 # байт в секунду (muxrate)
        cap = float(PACER_BUCKET_BYTES)
        tokens = cap
        last = time.perf_counter()
        target = (self.cfg["target_ip"], int(self.cfg["target_port"]))
        next_send_t = None            # v3.1: слот отправки (perf_counter)
        last_send = 0.0
        # Windows спит шагами ~15.6 мс (№ 34) — поднимаем разрешение таймера
        timer_set = False
        try:
            if os.name == "nt":
                import ctypes as _ct
                _ct.windll.winmm.timeBeginPeriod(1)
                timer_set = True
        except Exception:
            timer_set = False
        try:
            sock = self._pacer_sock
            if sock is not None:
                sock.settimeout(0)               # неблокирующий дрен (№ 41)
            while self._pacer_sock is not None:
                # 1. дрен сокета в очередь (неблокирующе, до 256 за проход)
                for _ in range(256):
                    try:
                        data, _ = sock.recvfrom(65536)
                    except (socket.timeout, BlockingIOError):
                        break                    # пусто — всё забрали
                    except OSError:
                        return                   # сокет закрыт (стоп)
                    q.append(data)
                    stats["rx"] = stats.get("rx", 0) + 1
                    stats["rx_bytes"] = stats.get("rx_bytes", 0) + len(data)
                while len(q) > PACER_QMAX:       # цель мертва — не копим
                    d = q.popleft()
                    stats["drop"] = stats.get("drop", 0) + 1
                    stats["drop_bytes"] = stats.get("drop_bytes", 0) + len(d)
                # 2. СТРОГИЙ байт-честный темп (v3.1, замер № 45): одна датаграмма
                #    на слот len/rate. Слоты ведутся по perf_counter; паузы >2 мс
                #    — coarse sleep, добор — busy-wait (точность ~50 мкс).
                now = time.perf_counter()
                if next_send_t is None:
                    next_send_t = now
                elif next_send_t < now - 0.0005:
                    # v3.1: после простоя слот отсчитывается ЗАНОВО. Без этого
                    # пауза муксера (30-50 мс) выстреливала накопившееся пачкой
                    # («догон»), и плата теряла ~1.7% на leg1 (замер № 45).
                    next_send_t = now
                sent = 0
                while q and sent < PACER_QMAX:
                    wait = next_send_t - time.perf_counter()
                    if wait > 0.002:
                        time.sleep(wait - 0.0015)
                        while time.perf_counter() < next_send_t:
                            pass
                    elif wait > 0:
                        while time.perf_counter() < next_send_t:
                            pass
                    data = q.popleft()
                    try:
                        tx.sendto(data, target)
                        last_send = time.perf_counter()
                        stats["tx"] = stats.get("tx", 0) + 1
                        stats["tx_bytes"] = stats.get("tx_bytes", 0) + len(data)
                        sent += 1
                    except OSError:
                        stats["err"] = stats.get("err", 0) + 1
                    next_send_t += len(data) / rate
                    if time.perf_counter() - next_send_t > 0.2:
                        next_send_t = time.perf_counter()   # не догоняем взрывом
                if len(q) > stats.get("qmax", 0):
                    stats["qmax"] = len(q)
                # № 46: wall-битрейт (EWMA). -progress bitrate живёт в
                # media-времени: при неуспевающем кодере (-re + Хром съел CPU)
                # он показывает заявленные 1600, а в сеть уходит вдвое меньше.
                now_w = time.time()
                if now_w - getattr(self, "_p_wall_t", now_w) >= 1.0:
                    inst = ((stats["tx_bytes"] - getattr(self, "_p_wall_b", 0))
                            * 8.0 / 1000.0 / (now_w - self._p_wall_t))
                    self._p_wall_kbps = (inst if not self._p_wall_kbps
                                         else self._p_wall_kbps * 0.6
                                         + inst * 0.4)
                    self._p_wall_b = stats["tx_bytes"]
                    self._p_wall_t = now_w
                # 3. пауза до накопления на следующую датаграмму
                if q and tokens < len(q[0]):
                    time.sleep(min((len(q[0]) - tokens) / rate, 0.020))
                elif not q:
                    time.sleep(0.002)
        finally:
            if timer_set:
                try:
                    import ctypes as _ct
                    _ct.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
            try:
                tx.close()
            except Exception:
                pass

    # ---------- самопроверка канала (loopback) ----------

    def loopback_test(self, duration=5.0):
        """Короткий прогон в loopback с UDP-sink: проверяет, что кодер
        и UDP-отправка дают датаграммы (не требует приёмника/шлюза)."""
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return {"ok": False,
                        "error": "остановите трансляцию перед проверкой"}
        if not self.ffmpeg:
            return {"ok": False, "error": "ffmpeg не найден"}
        try:
            sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sink.bind(("127.0.0.1", LOOPBACK_PORT))
            try:
                sink.ioctl(socket.SIO_UDP_CONNRESET, False)
            except (AttributeError, OSError):
                pass
            sink.settimeout(0.2)
        except OSError as e:
            return {"ok": False, "error": "не удалось занять порт %d: %s" %
                    (LOOPBACK_PORT, e)}
        n_dg, n_bytes = 0, 0
        proc = None
        job = _job_spawn()
        try:
            cmd = self.build_command(target_ip="127.0.0.1",
                                     target_port=LOOPBACK_PORT,
                                     duration=duration + 1)
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL,
                                    creationflags=_win_flags())
            _job_assign(job, proc)
            t0 = time.time()
            while time.time() - t0 < duration + 2 and proc.poll() is None:
                try:
                    data, _ = sink.recvfrom(65536)
                    n_dg += 1
                    n_bytes += len(data)
                except socket.timeout:
                    pass
            return {
                "ok": n_dg > 0,
                "duration_s": round(duration, 1),
                "datagrams": n_dg,
                "bytes": n_bytes,
                "kbps": round(n_bytes * 8 / duration / 1000, 1) if n_dg else 0,
                "note": "кодер и UDP-отправка работают" if n_dg > 0
                        else "датаграмм нет — смотрите лог stderr",
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}
        finally:
            if proc and proc.poll() is None:
                proc.terminate()
            _job_close(job)
            sink.close()

    # ---------- список камер (dshow) ----------

    def list_cameras(self):
        """Парсит вывод `ffmpeg -list_devices true -f dshow -i dummy`.

        Формат вывода зависит от версии ffmpeg:
          * новые (baikal_tools master): `[in#0 @ ..] "Name" (video)` + строки
            `Alternative name "..."` (в кавычках — их НЕ берём);
          * старые: заголовок `DirectShow video devices` + `"Name"`.
        """
        if not self.ffmpeg:
            return {"ok": False, "error": "ffmpeg не найден", "cameras": []}
        try:
            r = subprocess.run(
                [self.ffmpeg, "-hide_banner", "-list_devices", "true",
                 "-f", "dshow", "-i", "dummy"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=30, creationflags=_win_flags())
            cams = re.findall(r'\]\s*"([^"]+)"\s+\(video\)', r.stderr)
            if not cams:
                # старый формат: секция video, строки с кавычками без (video)
                cams, in_video = [], False
                for line in r.stderr.splitlines():
                    if "DirectShow video devices" in line:
                        in_video = True
                        continue
                    if "DirectShow audio devices" in line:
                        in_video = False
                    if in_video:
                        m = re.search(r'"([^"]+)"', line)
                        if m and "Alternative name" not in line:
                            cams.append(m.group(1))
            res = {"ok": True, "cameras": cams}
            if not cams:
                res["note"] = "ffmpeg не перечислил видеоустройств " \
                              "(камера занята другим приложением, отключена " \
                              "в диспетчере устройств или закрыта настройками " \
                              "конфиденциальности Windows)"
                res["raw_tail"] = r.stderr[-500:]
            return res
        except Exception as e:
            return {"ok": False, "error": str(e), "cameras": []}

    # ---------- статус ----------

    def status(self):
        proc = self._proc
        running = bool(proc and proc.poll() is None)
        p = self.progress

        def _f(key, default=0.0):
            try:
                return float(p.get(key, default) or default)
            except Exception:
                return default

        try:
            bitrate_kbps = float(p.get("bitrate", "0").split("kbits")[0])
        except Exception:
            bitrate_kbps = 0.0
        try:
            cmd = " ".join(self.build_command())
        except Exception:
            cmd = ""
        return {
            "ffmpeg_found": bool(self.ffmpeg),
            "ffmpeg_path": self.ffmpeg,
            "running": running,
            "want_running": self.want_running,
            "pid": proc.pid if running else None,
            "uptime_s": round(time.time() - self.started_at, 1)
                        if running and self.started_at else 0,
            "restarts": self.restarts,
            "cfg": self.cfg,
            "muxrate_kbps": self.muxrate_kbps(),
            "frame": int(_f("frame")),
            "fps": round(_f("fps"), 1),
            "bitrate_kbps": bitrate_kbps,
            "total_size": int(_f("total_size")),
            "out_time_s": round(_f("out_time_us") / 1e6, 1),
            "dup_frames": int(_f("dup_frames")),
            "drop_frames": int(_f("drop_frames")),
            "speed": p.get("speed", "-"),
            "command": cmd,
            "pacer": dict(self._pacer_stats) if self._pacer_stats else None,
            "wall_bitrate_kbps": (round(getattr(self, "_p_wall_kbps", 0.0), 1)
                                  if self._pacer_stats else None),
            "transport": PACER_TRANSPORT,
            "udpstats": udpstats(),
            "log_path": str(LOG_PATH),
            "preview": self.preview_status(),
            "events": list(self.events)[:20],
        }

    # ---------- локальное превью (ffmpeg -> MJPEG pipe) ----------
    # Показывает ТО, что реально захватывает ffmpeg (та же камера/файл/паттерн,
    # тот же пайплайн входа), а не картинку браузера. MJPEG по HTTP — тот же
    # принцип, что окно видео в webgui приёмника.

    def _pv_command(self):
        c = self.cfg
        cmd = [self.ffmpeg, "-hide_banner"]
        if c["mode"] == "camera":
            cmd += ["-f", "dshow", "-i", "video=%s" % c["camera_name"]]
        elif c["mode"] == "file":
            if not c["file_path"]:
                raise ValueError("не указан путь к файлу")
            cmd += ["-re", "-i", c["file_path"]]
        else:
            # -re обязателен и здесь: без него lavfi генерирует кадры со
            # скоростью кодера (~400 к/с), fps=12 только прореживает, и
            # движение паттерна в превью ускоряется в десятки раз (№ 35)
            cmd += ["-re", "-f", "lavfi",
                    "-i", "testsrc2=size=%dx%d:rate=%d" %
                    (c["width"], c["height"], c["fps"])]
        cmd += [
            "-an",
            "-vf", "fps=12,scale=640:-2",
            "-q:v", "7",
            "-f", "image2pipe",
            "-c:v", "mjpeg",
            "pipe:1",
        ]
        return cmd

    def start_preview(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return {"ok": False,
                        "error": "трансляция уже запущена — превью недоступно "
                                 "(одно устройство камеры на двоих)"}
            if self._pv and self._pv.poll() is None:
                return {"ok": True, "note": "превью уже включено"}
            if not self.ffmpeg:
                return {"ok": False, "error": "ffmpeg не найден"}
            try:
                cmd = self._pv_command()
                if self._pv_fh:
                    self._pv_fh.close()
                self._pv_fh = open(PV_LOG_PATH, "wb")
                self._pv = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=self._pv_fh,
                    stdin=subprocess.DEVNULL,
                    creationflags=_win_flags(ABOVE_NORMAL_PRIORITY_CLASS))
                _job_close(self._pv_job)
                self._pv_job = _job_spawn()
                _job_assign(self._pv_job, self._pv)
            except Exception as e:
                return {"ok": False, "error": "запуск ffmpeg: %s" % e}
            self._pv_on = True
            self._pv_gen += 1
            gen = self._pv_gen
            self._pv_frames = 0
            self._pv_last = None
            self._pv_buf = b""
            self.log("Превью включено (%s)" % self.cfg["mode"])
            threading.Thread(target=self._pv_watchdog, args=(gen,),
                             daemon=True).start()
            return {"ok": True}

    def _kill_pv(self):
        """Останавливает процесс превью. Вызывается под lock."""
        proc, self._pv = self._pv, None
        self._pv_on = False
        self._pv_buf = b""
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._pv_fh:
            self._pv_fh.close()
            self._pv_fh = None
        _job_close(self._pv_job)
        self._pv_job = None

    def stop_preview(self):
        with self._lock:
            had = bool(self._pv and self._pv.poll() is None)
            self._kill_pv()
        if had:
            self.log("Превью выключено")
        return {"ok": True}

    def _pv_watchdog(self, gen):
        """Гасит превью, если ffmpeg умер или молчит по кадрам > 10 с."""
        while gen == self._pv_gen:
            time.sleep(2)
            if gen != self._pv_gen:
                return
            proc = self._pv
            if proc is None:
                return
            if proc.poll() is not None:
                self.log("Превью остановлено: ffmpeg завершился (код %s)"
                         % proc.returncode)
                hint = self._error_hint(PV_LOG_PATH)
                if hint:
                    self.log("Причина: %s" % hint)
                with self._lock:
                    self._kill_pv()
                return
            if (self._pv_last and time.time() - self._pv_last > 10):
                self.log("Превью остановлено: кадры пропали (>10 с)")
                with self._lock:
                    self._kill_pv()
                return

    @staticmethod
    def _extract_jpeg(buf):
        """Вырезает из потока один JPEG (SOI..EOI). Возвращает (frame, rest)."""
        start = buf.find(b"\xff\xd8")
        if start < 0:
            return None, b""          # мусор до SOI — выбрасываем
        end = buf.find(b"\xff\xd9", start + 2)
        if end < 0:
            return None, buf[start:]  # кадр ещё не доехал целиком
        return buf[start:end + 2], buf[end + 2:]

    def preview_frames(self):
        """MJPEG-стрим для <img> (multipart/x-mixed-replace)."""
        boundary = b"baikalpreview"
        hdr = (b"\r\n--" + boundary +
               b"\r\nContent-Type: image/jpeg\r\n\r\n")
        proc = self._pv
        if proc is None or proc.poll() is not None:
            return
        try:
            while proc.poll() is None:
                chunk = proc.stdout.read(8192)   # блокирующе; kill -> EOF
                if not chunk:
                    break
                self._pv_buf += chunk
                frame, self._pv_buf = self._extract_jpeg(self._pv_buf)
                if frame:
                    self._pv_frames += 1
                    self._pv_last = time.time()
                    # Content-Length не шлём: разделители достаточно надёжны,
                    # а кадр уже вырезан целиком по маркерам
                    yield hdr + frame
        except Exception:
            pass

    def preview_status(self):
        proc = self._pv
        running = bool(proc and proc.poll() is None)
        return {
            "running": running,
            "frames": self._pv_frames,
            "age_s": round(time.time() - self._pv_last, 1)
                     if running and self._pv_last else None,
            "mode": self.cfg["mode"],
        }


if __name__ == "__main__":
    # Ручная проверка ядра: python streamer_core.py
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    core = StreamerCore()
    print("ffmpeg:", core.ffmpeg)
    cams = core.list_cameras()
    print("камеры:", cams["cameras"], cams.get("note", ""))
    print("loopback:", core.loopback_test(3))
    r = core.start_preview()
    print("превью старт:", r)
    time.sleep(3)
    gen = core.preview_frames()
    got = sum(1 for _ in zip(gen, range(5)))
    core.stop_preview()
    print("превью кадров получено (из 5):", got,
          "всего за 3 с:", core.preview_status()["frames"])

