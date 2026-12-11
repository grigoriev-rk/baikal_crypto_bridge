#!/usr/bin/env python3
"""
tools_kill_all.py — полная зачистка процессов проекта Байкал на этом ПК.

Убивает:
  * ВСЕ ffmpeg.exe, связанные с проектом (маркер baikal-streamgui в cmdline,
    а также транскодер webgui — image2pipe в stdout);
  * python-процессы панелей: streamgui, gateway_emu, webgui (они и есть
    «воскрешатели»: супервизор streamgui перезапускает убитого ffmpeg).

Запуск:  python tools_kill_all.py
"""
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

def _ps_processes(name):
    """Список (pid, cmdline) процессов с именем name через PowerShell
    (wmic в современных Windows 11 удалён — грабль № 31)."""
    script = ('Get-CimInstance Win32_Process -Filter "Name=\'%s\'" | '
              'ForEach-Object { "{0}|{1}" -f $_.ProcessId, $_.CommandLine }'
              % name)
    for _try in range(3):           # powershell бывает нетороплив (№ 36)
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                               capture_output=True, text=True,
                               errors="replace", timeout=60)
        except Exception:
            continue
        out = []
        for line in r.stdout.splitlines():
            line = line.strip()
            if "|" not in line:
                continue
            pid, _, cmdline = line.partition("|")
            if pid.strip().isdigit():
                out.append((pid.strip(), cmdline.strip()))
        if out:
            return out
        # пусто — повторить (мог быть холодный старт WMI)
    return []


killed = []


def _kill(pid, label):
    subprocess.run(["taskkill", "/F", "/PID", pid],
                   capture_output=True, timeout=10)
    killed.append("%s (PID %s)" % (label, pid))


# 1. python-процессы панелей (сначала они: иначе супервизор воскресит ffmpeg)
SELF = "tools_kill_all"
for pid, cmdline in _ps_processes("python.exe"):
    low = cmdline.lower()
    if SELF in low:                       # себя не убиваем
        continue
    label = None
    if "streamgui" in low:
        label = "python streamgui"
    elif "gateway_emu" in low:
        label = "python gateway_emu"
    elif "webgui" in low:
        label = "python webgui"
    if label:
        _kill(pid, label)

time_pause = subprocess.run(["ping", "-n", "2", "127.0.0.1"],
                            capture_output=True)  # ~1 с пауза

# 2. ffmpeg проекта: с маркером baikal-streamgui или транскодер (image2pipe)
strangers = []
for pid, cmdline in _ps_processes("ffmpeg.exe"):
    low = cmdline.lower()
    if "baikal-streamgui" in low or "image2pipe" in low:
        _kill(pid, "ffmpeg проекта")
    else:
        strangers.append((pid, cmdline[:120]))

print("Остановлено:")
print("\n".join("  - " + k for k in killed) if killed else "  - (ничего — уже чисто)")
if strangers:
    print("\nЧужие ffmpeg (не тронуты, проверь вручную):")
    for pid, cmd in strangers:
        print("  ? PID %s: %s" % (pid, cmd))
