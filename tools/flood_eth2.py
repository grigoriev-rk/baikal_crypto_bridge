import ctypes, socket, sys, time
target = sys.argv[1] if len(sys.argv) > 1 else "10.50.2.10"
port = int(sys.argv[2]) if len(sys.argv) > 2 else 5006
rate = int(sys.argv[3]) if len(sys.argv) > 3 else 200
dur = int(sys.argv[4]) if len(sys.argv) > 4 else 180
ctypes.windll.winmm.timeBeginPeriod(1)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
print("flood -> %s:%d @%d pps, %ds" % (target, port, rate, dur), flush=True)
seq = 0
t_end = time.perf_counter() + dur
next_tx = time.perf_counter()
n = 0
while time.perf_counter() < t_end:
    pay = bytearray(b"\x47" * 1316)
    pay[1:5] = seq.to_bytes(4, "big")
    s.sendto(pay, (target, port))
    seq += 1; n += 1
    next_tx += 1.0 / rate
    d = next_tx - time.perf_counter()
    if d > 0:
        time.sleep(d)
    else:
        next_tx = time.perf_counter()
    if n % 1000 == 0:
        print("sent %d" % n, flush=True)
print("done, total %d" % n, flush=True)
