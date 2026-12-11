import ctypes
from ctypes import wintypes
import time
import sys

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3

class DCB(ctypes.Structure):
    _fields_ = [
        ('DCBlength', wintypes.DWORD),
        ('BaudRate', wintypes.DWORD),
        ('flags', wintypes.DWORD),
        ('wReserved', wintypes.WORD),
        ('XonLim', wintypes.WORD),
        ('XoffLim', wintypes.WORD),
        ('ByteSize', ctypes.c_byte),
        ('Parity', ctypes.c_byte),
        ('StopBits', ctypes.c_byte),
        ('XonChar', ctypes.c_char),
        ('XoffChar', ctypes.c_char),
        ('ErrorChar', ctypes.c_char),
        ('EofChar', ctypes.c_char),
        ('EvtChar', ctypes.c_char),
        ('wReserved1', wintypes.WORD),
    ]

class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ('ReadIntervalTimeout', wintypes.DWORD),
        ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
        ('ReadTotalTimeoutConstant', wintypes.DWORD),
        ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
        ('WriteTotalTimeoutConstant', wintypes.DWORD),
    ]

# Порт платы можно передать аргументом: python term.py COM7 (по умолчанию COM3)
port = sys.argv[1] if len(sys.argv) > 1 else 'COM3'

h = ctypes.windll.kernel32.CreateFileW('\\\\.\\' + port, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
if h == -1:
    print('Failed to open ' + port + ', code:', ctypes.windll.kernel32.GetLastError())
    sys.exit(1)

dcb = DCB()
dcb.DCBlength = ctypes.sizeof(DCB)
ctypes.windll.kernel32.GetCommState(h, ctypes.byref(dcb))
dcb.BaudRate = 115200
dcb.ByteSize = 8
dcb.Parity = 0
dcb.StopBits = 0
dcb.flags = 1
ctypes.windll.kernel32.SetCommState(h, ctypes.byref(dcb))

to = COMMTIMEOUTS(50, 0, 500, 0, 500)
ctypes.windll.kernel32.SetCommTimeouts(h, ctypes.byref(to))

# Set DTR / RTS
ctypes.windll.kernel32.EscapeCommFunction(h, 3) # SETDTR
ctypes.windll.kernel32.EscapeCommFunction(h, 5) # SETRTS

print(port + ' opened. Sending break / Enter...')
written = wintypes.DWORD()
msg = b'\r\nd\r\n'
ctypes.windll.kernel32.WriteFile(h, msg, len(msg), ctypes.byref(written), None)

time.sleep(0.3)

buf = ctypes.create_string_buffer(4096)
read = wintypes.DWORD()
ctypes.windll.kernel32.ReadFile(h, buf, 4096, ctypes.byref(read), None)
print(f'Read {read.value} bytes:')
if read.value > 0:
    print(buf.raw[:read.value].decode('latin1', errors='replace'))
else:
    print('(empty)')

ctypes.windll.kernel32.CloseHandle(h)
