#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_diag55.py (v2) — трёхточечная локализация потерь в ОДНОМ интервале
(Chrome-баг № 54/55). Все точки снимаются ОДНОВРЕМЕННО — слабое место
первой версии (sync3: COM не прочитался, точки из разных прогонов) закрыто.

Точки замера:
  [A] пейсер streamgui   — /api/stats (:8085): дельты pacer.rx/tx, wall-битрейт
  [B] плата (USB CDC COM) — фоновый ctypes-ридер, дельты RX/TX/Drop за интервал
  [C] провод у приёмника  — tshark на интерфейсе с 10.50.2.x (фиксы v1: выбор
                            интерфейса по IP, -a duration, чтение stdout в потоке)
  [D] сокет приёмника     — webgui /api/stats (:8082): дельта received_total
  [E] NIC приёмника       — дельты PacketsReceivedDiscarded/Errors (гвоздь H2)

Дерево вердикта (см. docs/chrome_bug_runbook.md):
  потери до платы -> nic_ab + чек-лист донгла источника (№ 42);
  плата полная, провода меньше, discarded растёт  -> H2 (NIC/USB приёмника);
  плата полная, провода меньше, errors растёт     -> H5 (PHY/кабель);
  плата полная, провода меньше, счётчики нули     -> H4 (TX W5500#2) / ниже NDIS;
  провод полный, сокет меньше                     -> ядро/сокет приёмника.

Запуск: python tools_diag55.py [секунд=12]
Весь вывод — в stdout (diag55_run.bat перенаправляет в diag55_out.txt).
"""
import ctypes
from ctypes import wintypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request


# ---------- [B] COM-ридер телеметрии платы (ctypes, как tools_telem.py) -----

class DCB(ctypes.Structure):
    _fields_ = [('DCBlength', wintypes.DWORD), ('BaudRate', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('wReserved', wintypes.WORD),
                ('XonLim', wintypes.WORD), ('XoffLim', wintypes.WORD),
                ('ByteSize', ctypes.c_byte), ('Parity', ctypes.c_byte),
                ('StopBits', ctypes.c_byte), ('XonChar', ctypes.c_char),
                ('XoffChar', ctypes.c_char), ('ErrorChar', ctypes.c_char),
                ('EofChar', ctypes.c_char), ('EvtChar', ctypes.c_char),
                ('wReserved1', wintypes.WORD)]


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


RX_RE = re.compile(r"RX:(\d+) \((\d+) B\) -> TX:(\d+) \((\d+) B\) Drop:(\d+)")


class BoardTelem:
    """Читает телеметрию платы в фоне: сэмплы (t, rx, tx, drop)."""

    def __init__(self):
        self.h = -1
        self.used = None
        self.samples = []
        self.notes = []
        self._stop = False
        self._thr = None

    def open(self):
        ports = [os.environ["BAIKAL_TELEM_PORT"]] \
            if os.environ.get("BAIKAL_TELEM_PORT") else \
            ["COM%d" % p for p in range(3, 13)]
        k32 = ctypes.windll.kernel32
        for port in ports:
            hh = k32.CreateFileW("\\\\.\\\\" + port, 0x80000000, 0, None,
                                 3, 0, None)
            if hh == -1 or hh == 0xFFFFFFFFFFFFFFFF:
                continue
            dcb = DCB()
            dcb.DCBlength = ctypes.sizeof(DCB)
            if not k32.GetCommState(hh, ctypes.byref(dcb)):
                k32.CloseHandle(hh)
                continue
            if not k32.BuildCommDCBW("baud=115200 parity=N data=8 stop=1",
                                     ctypes.byref(dcb)):
                k32.CloseHandle(hh)
                continue
            if not k32.SetCommState(hh, ctypes.byref(dcb)):
                k32.CloseHandle(hh)
                continue
            to = COMMTIMEOUTS(1, 0, 200, 0, 0)
            k32.SetCommTimeouts(hh, ctypes.byref(to))
            self.h = hh
            self.used = port
            break
        if self.h == -1:
            self.notes.append("COM не открыт (плата подключена? порт можно "
                              "задать в BAIKAL_TELEM_PORT)")
            return False
        self._thr = threading.Thread(target=self._loop, daemon=True)
        self._thr.start()
        return True

    def _loop(self):
        k32 = ctypes.windll.kernel32
        tail = ""
        while not self._stop:
            n = ctypes.c_uint32(0)
            chunk = ctypes.create_string_buffer(4096)
            ok = k32.ReadFile(self.h, chunk, 4096, ctypes.byref(n), None)
            if ok and n.value:
                tail += chunk.raw[:n.value].decode("utf-8", errors="ignore")
                last_end = 0
                for m in RX_RE.finditer(tail):
                    self.samples.append((time.time(), int(m.group(1)),
                                         int(m.group(3)), int(m.group(5))))
                    last_end = m.end()
                # хвост после последнего совпадения — без повторного счёта
                tail = tail[last_end:]
                if last_end == 0 and len(tail) > 512:
                    tail = tail[-512:]   # мусор без строк телеметрии
            else:
                time.sleep(0.05)

    def stop(self):
        self._stop = True
        if self._thr:
            self._thr.join(timeout=1.0)
        if self.h != -1:
            try:
                ctypes.windll.kernel32.CloseHandle(self.h)
            except Exception:
                pass
            self.h = -1


TSHARK = os.environ.get("BAIKAL_TSHARK",
                        r"C:\Program Files\Wireshark\tshark.exe")
SG_URL = os.environ.get("BAIKAL_SG_STATS", "http://127.0.0.1:8085/api/stats")
RX_URL = os.environ.get("BAIKAL_RX_STATS", "http://127.0.0.1:8082/api/stats")
RX_SUBNET = "10.50.2."
SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 12

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def get(url, timeout=3):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=timeout).read())
    except Exception as e:
        return {"_err": str(e)}


def find_iface():
    """Индекс интерфейса tshark, на котором живёт подсеть платы (10.50.2.x)."""
    alias = None
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object "
             "{ '{0}|{1}' -f $_.InterfaceAlias, $_.IPAddress }"],
            capture_output=True, text=True, timeout=20)
        for line in r.stdout.splitlines():
            if RX_SUBNET in line:
                alias = line.split("|")[0].strip()
                break
    except Exception:
        pass
    try:
        ifs = subprocess.run([TSHARK, "-D"], capture_output=True, text=True,
                             timeout=20).stdout.splitlines()
    except Exception:
        return None, alias
    for line in ifs:                      # 1) точное совпадение алиаса
        if alias and alias.lower() in line.lower():
            return line.split(".")[0].strip(), alias
    for line in ifs:                      # 2) первый Ethernet
        if "Ethernet" in line.lower():
            return line.split(".")[0].strip(), alias
    return None, alias


def nic_snapshot():
    """name -> {rx, tx, disc, err} — накопительные счётчики (для дельт)."""
    out = {}
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetAdapterStatistics | ForEach-Object { '{0}|{1}|{2}' -f "
             "$_.Name, $_.ReceivedUnicastPackets, $_.SentUnicastPackets }"],
            capture_output=True, text=True, timeout=20)
        for line in r.stdout.splitlines():
            p = line.strip().split("|")
            if len(p) == 3 and p[1].isdigit():
                out.setdefault(p[0], {}).update(rx=int(p[1]), tx=int(p[2]))
    except Exception:
        pass
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_PerfRawData_Tcpip_NetworkInterface | "
             "ForEach-Object { '{0}|{1}|{2}' -f $_.Name, "
             "$_.PacketsReceivedDiscarded, $_.PacketsReceivedErrors }"],
            capture_output=True, text=True, timeout=20)
        for line in r.stdout.splitlines():
            p = line.strip().split("|")
            if len(p) == 3 and p[1].isdigit():
                out.setdefault(p[0], {}).update(disc=int(p[1]), err=int(p[2]))
    except Exception:
        pass
    return out


def main():
    print("=== diag55 v2: ОДИН интервал %d с, точки A-E одновременно ==="
          % SECONDS)
    sg0, rx0 = get(SG_URL), get(RX_URL)
    n0 = nic_snapshot()
    board = BoardTelem()
    board_opened = board.open()
    for note in board.notes:
        print("    [B] " + note)
    iface, alias = find_iface()
    print("[C] tshark iface=%s (alias по %s*: %s)" % (iface, RX_SUBNET, alias))
    cap, lines = None, []
    if iface:
        try:
            cap = subprocess.Popen(
                [TSHARK, "-i", iface, "-a", "duration:%d" % SECONDS,
                 "-f", "udp port 5006", "-T", "fields",
                 "-e", "frame.time_epoch", "-e", "ip.src", "-e", "udp.length"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, errors="replace")

            def _reader():
                try:
                    for line in cap.stdout:
                        lines.append(line)
                except Exception:
                    pass

            threading.Thread(target=_reader, daemon=True).start()
        except Exception as e:
            print("    tshark не запущен: %s" % e)
    else:
        print("    интерфейс не найден — tshark пропущен")

    time.sleep(SECONDS + 0.5)

    board.stop()
    if cap and cap.poll() is None:
        cap.kill()
    sg1, rx1 = get(SG_URL), get(RX_URL)
    n1 = nic_snapshot()

    pkts = []
    for line in lines:
        p = line.strip().split("\t")
        if len(p) == 3 and p[0]:
            try:
                pkts.append((float(p[0]), p[1], int(p[2] or 0)))
            except ValueError:
                pass
    dur = float(SECONDS)

    print("\n[A] пейсер streamgui:")
    p0, p1 = sg0.get("pacer") or {}, sg1.get("pacer") or {}
    sg_tx = None
    if p0 and p1 and "tx" in p0:
        sg_tx = p1.get("tx", 0) - p0.get("tx", 0)
        print("    transport=%s, tx+=%d (%.1f/с), rx+=%d, drop+=%d, err+=%d"
              % (sg1.get("transport"), sg_tx, sg_tx / dur,
                 p1.get("rx", 0) - p0.get("rx", 0),
                 p1.get("drop", 0) - p0.get("drop", 0),
                 p1.get("err", 0) - p0.get("err", 0)))
        print("    wall=%s кбит/с | душение: read_stalls=%s, "
              "read_gap_max=%s мс, sched_lag_max=%s мс"
              % (sg1.get("wall_bitrate_kbps"), p1.get("read_stalls"),
                 p1.get("read_gap_max_ms"), p1.get("sched_lag_max_ms")))
    else:
        print("    недоступен (%s) — streamgui запущен и стримит?" % SG_URL)

    print("\n[B] плата (COM):")
    b_tx, b_span = None, 0.0
    s = board.samples
    print("    порт=%s, телеметрия-строк=%d" % (board.used, len(s)))
    if len(s) >= 2:
        b_span = s[-1][0] - s[0][0]
        if b_span >= 2.0:
            b_tx = s[-1][2] - s[0][2]
            print("    TX+=%d (%.1f/с), RX+=%d (%.1f/с), Drop+=%d за %.1f с"
                  % (b_tx, b_tx / b_span, s[-1][1] - s[0][1],
                     (s[-1][1] - s[0][1]) / b_span, s[-1][3] - s[0][3], b_span))
    elif board_opened:
        print("    строк нет (порт занят term.py/telem?) — точка B пуста")

    print("\n[C] провод (tshark, udp:5006):")
    wire = 0.0
    if pkts:
        srcs = {}
        for _, src, _ in pkts:
            srcs[src] = srcs.get(src, 0) + 1
        wire = len(pkts) / dur
        print("    %d датаграмм = %.1f/с; источники: %s"
              % (len(pkts), wire, srcs))
        gaps = [pkts[i + 1][0] - pkts[i][0] for i in range(len(pkts) - 1)]
        bursts, run = {}, 1
        for g in gaps:
            if g < 0.003:
                run += 1
            else:
                bursts[run] = bursts.get(run, 0) + 1
                run = 1
        bursts[run] = bursts.get(run, 0) + 1
        print("    пачки (размер->кол-во): %s" % dict(sorted(bursts.items())))
        t0 = pkts[0][0]
        per_s = {}
        for t, _, _ in pkts:
            per_s[int(t - t0)] = per_s.get(int(t - t0), 0) + 1
        print("    по секундам: %s"
              % [per_s.get(i, 0) for i in range(int(dur) + 1)])
    else:
        print("    0 датаграмм (tshark не запущен / поток не идёт)")

    print("\n[D] сокет приёмника (webgui):")
    d_recv = rx1.get("received_total", 0) - rx0.get("received_total", 0)
    recv = d_recv / dur
    print("    received_total += %d (%.1f/с), window=%s%%, битрейт=%s кбит/с"
          % (d_recv, recv, rx1.get("window_delivery_pct"),
             rx1.get("bitrate_kbps")))

    print("\n[E] NIC дельты:")
    ddisc = derr = 0
    for name in n1:
        a, b = n1[name], n0.get(name, {})
        dd = a.get("disc", 0) - b.get("disc", 0)
        de = a.get("err", 0) - b.get("err", 0)
        ddisc, derr = max(ddisc, dd), max(derr, de)
        print("    %-26s RX %+7d TX %+7d | disc %+5d err %+5d"
              % (name[:26], a.get("rx", 0) - b.get("rx", 0),
                 a.get("tx", 0) - b.get("tx", 0), dd, de))

    print("\n[arp/netstat]")
    try:
        r = subprocess.run(["cmd", "/c", "arp -a | findstr 10.50.2"],
                           capture_output=True, text=True, timeout=10)
        print("    arp 10.50.2.*: %s" % r.stdout.strip().replace("\n", " | "))
        r = subprocess.run(["cmd", "/c", "netstat -ano -p UDP | findstr :5006"],
                           capture_output=True, text=True, timeout=10)
        print("    слушатели :5006: %s" % r.stdout.strip().replace("\n", " ; "))
    except Exception:
        pass

    print("\n=== ВЕРДИКТ (дерево решений — docs/chrome_bug_runbook.md) ===")
    vs = []
    b_rate = (b_tx / b_span) if (b_tx and b_span >= 2.0) else None
    if sg_tx is not None and b_rate is not None and sg_tx / dur > 50 \
            and b_rate < 0.97 * (sg_tx / dur):
        vs.append("ПОТЕРИ ДО ПЛАТЫ: пейсер %.1f/с -> плата %.1f/с. "
                  "Источник/донгл TX: tools_nic_ab.py + чек-лист № 42 "
                  "(selective suspend, Green Ethernet, драйвер, порт USB)."
                  % (sg_tx / dur, b_rate))
    elif b_rate is not None and wire > 50 and wire < 0.9 * b_rate:
        if ddisc > 0:
            vs.append("H2: плата %.1f/с, провод %.1f/с, discarded +%d — "
                      "NIC/USB ПРИЁМНИКА отбрасывает (чек-лист приёмника: "
                      "selective suspend off, драйвер, порт; свап NIC/"
                      "мини-свитч)." % (b_rate, wire, ddisc))
        elif derr > 0:
            vs.append("H5: плата %.1f/с, провод %.1f/с, errors +%d — "
                      "PHY/кабель/дуплекс (патч-корд, P=0xBF?)."
                      % (b_rate, wire, derr))
        else:
            vs.append("H4: плата %.1f/с, провод %.1f/с, счётчики NIC чистые "
                      "— TX-дренаж W5500#2 либо потери ниже NDIS (смотреть "
                      "ring/busy телеметрии, nic swap)." % (b_rate, wire))
    elif wire > 50 and recv < 0.9 * wire:
        vs.append("Потери в ЯДРЕ/СОКЕТЕ приёмника: провод %.1f/с, "
                  "received %.1f/с — SO_RCVBUF webgui/антивирус."
                  % (wire, recv))
    else:
        vs.append("Все доступные точки сходятся — потерь в этом интервале "
                  "не видно. Если какая-то точка выше пуста (COM/tshark/"
                  "streamgui) — она в вердикте не участвовала.")
    for v in vs:
        print("  * " + v)
    print("DONE=0")


if __name__ == "__main__":
    main()
