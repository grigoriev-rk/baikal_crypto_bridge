#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools_nic_ab.py — A/B дискриминатор «браузер на источнике -> потери» БЕЗ
платы (№ 55). Донгл/адаптер ИСТОЧНИКА соединяется патч-кордом напрямую
с Ethernet АРМ (плата не нужна). Сценарий ведёт ПРИЁМНИК (АРМ):

  фаза «база» (20 c)  — браузер на источнике закрыт;
  Enter -> ОТКРОЙТЕ браузер на источнике -> фаза 60 c;
  Enter -> ЗАКРОЙТЕ браузер -> фаза 20 c -> вердикт.

Вердикт по средней темпу каждой фазы против эталона BAIKAL_AB_RATE (152/с,
темп пейсера v3 при muxrate 1600k). Механика № 42 (донгл ноутбука резал
~50% UDP при полном пинге) проверяется ИЗОЛИРОВАННО: если фаза «браузер
открыт» роняет темп, а база/закрытие — нет, TX-путь источника доказан.

Запуск:
  на АРМ (приёмник):      python tools_nic_ab.py receiver
  на ноутбуке (источник): python tools_nic_ab.py sender <IP_АРМ> [rate]

Профиль потока — как у пейсера v3: 1316 Б, ровно rate/с. Переменная
BAIKAL_AB_BURST=N (N>1) включает глотки по N датаграмм с зазором 130 мкс
(worst-case профиля муксера — гонять отдельно при чистом even-результате).
"""
import os
import socket
import sys
import threading
import time

RATE = int(os.environ.get("BAIKAL_AB_RATE", "152"))
PORT = int(os.environ.get("BAIKAL_AB_PORT", "5106"))
DG = 1316
BURST = int(os.environ.get("BAIKAL_AB_BURST", "1"))
WIRE_GAP = 0.00013

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _timer_1ms():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
            return True
        except Exception:
            return False
    return False


def sender(ip, rate=RATE, seconds=None):
    """Профильный поток: ровно rate дат/с (или глотками по BURST)."""
    timer = _timer_1ms()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024 * 1024)
    except OSError:
        pass
    seq = 0
    payload_tail = b"\x00" * (DG - 4)
    step_burst = BURST / float(rate)          # период глотка
    gap = WIRE_GAP if BURST > 1 else 1.0 / rate
    between = step_burst - (BURST - 1) * WIRE_GAP if BURST > 1 else 0.0
    next_t = time.perf_counter()
    t_start = time.time()
    win_n, win_t = 0, t_start
    try:
        while True:
            if seconds and time.time() - t_start >= seconds:
                break
            for i in range(BURST):
                s.sendto(seq.to_bytes(4, "big") + payload_tail, (ip, PORT))
                seq += 1
                win_n += 1
                next_t += gap
                while time.perf_counter() < next_t:
                    pass
            if BURST > 1:
                next_t += between
            now = time.time()
            if now - win_t >= 10.0:
                print("sender: %d дат за %.0f с = %.1f/с (всего %d)"
                      % (win_n, now - win_t, win_n / (now - win_t), seq),
                      flush=True)
                win_n, win_t = 0, now
    except KeyboardInterrupt:
        pass
    finally:
        s.close()
        if timer and os.name == "nt":
            try:
                import ctypes
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass
        print("sender: итого отправлено %d датаграмм" % seq, flush=True)


def receiver(port=PORT):
    """Сценарий ведёт приёмник: base -> браузер -> закрытие -> вердикт."""
    timer = _timer_1ms()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    except OSError:
        pass
    s.bind(("0.0.0.0", port))
    s.settimeout(0.2)
    try:
        s.ioctl(socket.SIO_UDP_CONNRESET, False)
    except (AttributeError, OSError):
        pass
    rec = []
    stop = [False]

    def _loop():
        while not stop[0]:
            try:
                data, _ = s.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            rec.append((time.time(), int.from_bytes(data[:4], "big")))

    threading.Thread(target=_loop, daemon=True).start()
    print("receiver: слушаю udp:%d, эталон %.1f дат/с; ожидаю sender..."
          % (port, RATE), flush=True)

    def phase(name, seconds, prompt=None):
        if prompt:
            print("\n>>> %s (и нажмите Enter)" % prompt, flush=True)
            try:
                input()
            except EOFError:
                pass
        n0, t0 = len(rec), time.time()
        time.sleep(seconds)
        t1 = time.time()
        rate = (len(rec) - n0) / (t1 - t0)
        print("  фаза [%s]: %.1f дат/с = %.1f%% эталона"
              % (name, rate, 100.0 * rate / RATE), flush=True)
        return rate

    time.sleep(3.0)                       # прогрев (sender мог опоздать)
    wait0 = time.time()
    while len(rec) < 50 and time.time() - wait0 < 30.0:
        time.sleep(0.5)
    if len(rec) < 50:
        print("receiver: поток от sender не пошёл за 30 с — проверьте IP, "
              "что sender запущен и брандмауэр АРМ пускает udp:%d" % port,
              flush=True)
        stop[0] = True
        s.close()
        return
    r1 = phase("база", 20)
    r2 = phase("браузер ОТКРЫТ", 60,
               prompt="ОТКРОЙТЕ любой браузер на ИСТОЧНИКЕ")
    r3 = phase("браузер ЗАКРЫТ", 20,
               prompt="ЗАКРОЙТЕ браузер на ИСТОЧНИКЕ")
    stop[0] = True
    s.close()
    if timer and os.name == "nt":
        try:
            import ctypes
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass

    ok = lambda r: r > 0.95 * RATE
    bad = lambda r: r < 0.85 * RATE
    if bad(r1) and bad(r2) and bad(r3):
        v = ("TX-путь источника режет поток ПОСТОЯННО (без браузера тоже) — "
             "NIC/драйвер/профиль: чек-лист № 42, смена порта USB, "
             "BAIKAL_AB_BURST=1 если тестировали глотки.")
    elif bad(r2) and ok(r1) and ok(r3):
        v = ("ПОДТВЕРЖДЕНО: TX-путь ИСТОЧНИКА режет поток при открытом "
             "браузере (механизм № 42). Чек-лист: USB selective suspend off, "
             "«разрешить отключение» off, Green/Energy Ethernet off, "
             "offloads off, драйвер Realtek, другой порт (USB-A/PCH), "
             "встроенный RJ45 вместо донгла; повторить nic_ab.")
    elif ok(r1) and ok(r2) and ok(r3):
        v = ("TX-путь источника ЧИСТ при открытом браузере — потери НЕ на "
             "источнике. Возвращаться к тракту платы: diag55 (три точки) "
             "при живом железе.")
    else:
        v = ("Данные неполные/пограничные (база %.1f, браузер %.1f, закрыт "
             "%.1f) — повторить прогон; проверить, что sender реально шлёт "
             "(счётчики sender на экране) и rate совпадает." % (r1, r2, r3))
    print("\n=== ВЕРДИКТ nic_ab ===\n  * " + v, flush=True)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "nic_ab_out.txt")
    try:
        with open(out, "a", encoding="utf-8") as f:
            f.write("[%s] база %.1f | браузер %.1f | закрыт %.1f (эталон %d)\n%s\n"
                    % (time.strftime("%Y-%m-%d %H:%M:%S"), r1, r2, r3, RATE, v))
        print("  (дописано в %s)" % out, flush=True)
    except OSError:
        pass


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("sender", "receiver"):
        print(__doc__)
        return 2
    if sys.argv[1] == "sender":
        ip = sys.argv[2] if len(sys.argv) > 2 else "10.50.2.100"
        rate = int(sys.argv[3]) if len(sys.argv) > 3 else RATE
        sender(ip, rate)
    else:
        receiver()
    return 0


if __name__ == "__main__":
    sys.exit(main())
