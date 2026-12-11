# Аппаратно-программный комплекс криптографической защиты видеопотока (Байкал BE-U1000)

Проект разработки специализированного криптошлюза на базе отечественного 32-битного RISC-V процессора **BE-U1000** («Байкал Электроникс») для защиты сетевых видеопотоков в реальном времени с использованием отечественных алгоритмов шифрования ГОСТ и защищенного туннелирования (WireGuard).

> **Текущий статус:** конфиг-канал Socket 7, персистентные конфиг+ключевая пара МК в eFlash (единый рекорд), WG-сессия с платы (инициатор — МК, gwctl внутри туннеля: HELLO/TELEMETRY/PING→PONG) — проверены на живой плате. Далее: медиа-плоскость в WG (Core 1) и rekey в железе. Софт-регресс: `python server/tools_sw_regression.py` (12/12).

---

## Структура репозитория

```
baikal_project/
├── docs/                              # Документация
│   ├── project_overview.md            # Обзор проекта, статус этапов
│   ├── architecture.md                # Архитектура комплекса (Шлюз, Сервер шлюза, АРМ)
│   ├── initialization_process.md      # Процесс инициализации (АРМ, обмен ключами, 11 шагов)
│   ├── config_formats.md              # Форматы конфигурационных файлов (protobuf)
│   ├── key_management.md              # Политика хранения и жизненный цикл ключей
│   ├── hardware_connections.md        # Распиновка подключения W5500 (SPI1)
│   ├── network_scheme.md              # Сетевая схема стенда и тестовые потоки
│   ├── hw_accel_notes.md              # Заметки: аппаратные ускорители (xgost, Zk, MAGMA)
│   └── performance.md                 # Карта производительности по звеньям тракта
├── firmware/                          # Прошивка микроконтроллера BE-U1000 (EVU-LI-2.1)
│   ├── Makefile                       # Скрипт сборки прошивки через SDK
│   ├── main.c                         # Основной модуль: сетевой мост ETH1 ↔ ETH2, WG-инициатор
│   ├── syscalls.c                     # Системные вызовы newlib
│   ├── usb_descriptors.c              # USB-дескрипторы (CDC)
│   ├── tusb_config.h                  # Конфигурация TinyUSB
│   ├── flash_eflash.gdb, flash_tcma.gdb  # Скрипты GDB для прошивки
│   ├── wizchip/                       # Официальный WIZnet ioLibrary_Driver (W5500, socket)
│   └── output/                        # Артефакты сборки (создаются при make, в git не входят)
├── server/                            # ПО приемного сервера
│   ├── receiver.py                    # Консольный приёмник для отладки/замеров (вывод как раньше)
│   ├── receiver_core.py               # Общее ядро приёма (ядро веб-панели и консоли)
│   ├── streamer_core.py               # Ядро источника: менеджер ffmpeg, софт-пейсер, статистика -progress, loopback-тест
│   ├── gateway_emu.py                 # Эмулятор шлюза без платы: UDP :5006→СШ, модель RX-буфера W5500, WG-инициатор, телеметрия :8086
│   ├── gateway_server_core.py         # Ядро СШ: приём :5010 → расшифровка WG → форвард приёмнику, пиры, статистика
│   ├── wg_session.py                  # WG-сессия (Noise IKpsk2-GOST) поверх wg_bridge.dll: инициатор/ответчик, rekey
│   ├── envload.py                     # Загрузчик .env из корня (stdlib, без python-dotenv)
│   ├── crypto_gw.py                   # ctypes-мост к wg_bridge.dll (MGM-прототип 0xC1 + WG-экспорты)
│   ├── crypto/                        # wg_bridge.c/.dll (сборка из исходников прошивки), wg_keys.json
│   ├── gwcfg_pb.py                    # Кодек конфиг-канала (protobuf+CRC32) — золотой для C-кодека платы
│   ├── gwcfg_channel.py               # Socket 7 эмулятора платы: TCP :9999, кадр [len][pb][crc32]
│   ├── gwctl.py                       # Канал управления Шлюз↔СШ ВНУТРИ WG-туннеля
│   ├── gs_config.py                   # Конфиг СШ: allowlist пиров WG-звезды (env BAIKAL_GS_CONFIG)
│   ├── tools_selfcheck.py             # Единый регресс тракта (DLL + MGM + WG + envload) — перед коммитом
│   ├── tools_stage4_test.py           # Этап 4: кодек/CRC/статусы/живой TCP/политики — 8 фаз
│   ├── tools_gwctl_test.py            # e2e gwctl: HELLO/TELEMETRY/PING/RECONFIG/демультиплекс — 11 фаз
│   ├── tools_star_test.py             # e2e мультипир-звезда: 2 шлюза + allowlist + отказ чужому — 7 фаз
│   ├── tools_gen_gwcfg_vectors.py     # Генератор tests/vectors_gwcfg.h из золотого кодека
│   ├── tools_gen_gwctl_vectors.py     # Генератор tests/vectors_gwctl.h из золотого кодека
│   ├── tools_gwcfg_cross.py           # Кросс-приёмка C->PY (бинарники нативного теста)
│   ├── tools_gwctl_cross.py           # Кросс-приёмка C->PY для gwctl (кадры JSON-билдера C)
│   ├── tools_gwctl_node_cross.py      # Кросс-кадров протокольного ядра gwctl на МК
│   ├── tools_sw_regression.py         # Единый софт-регресс: selfcheck + stage4 + gwctl + C↔PY — одной командой
│   ├── streamgui/                     # Панель источника (стиль Рутокен CLM)
│   │   ├── app.py                     # FastAPI: :8085 — старт/стоп ffmpeg, камеры, самопроверка канала
│   │   └── static/stream.html         # страница источника
│   └── webgui/                        # Веб-панель (стиль Рутокен CLM)
│       ├── app.py                     # FastAPI: :8080 АРМ, :8081 СШ, :8082 приёмник
│       └── static/                    # style.css + страницы
├── arm_init/                          # ПО АРМ инициализации (init_tool.py)
├── tools/                             # Автономные утилиты (только stdlib, не импортируют server/)
│   ├── stream_camera.py               # UDP-генератор тестового потока (1316 Б, seq в payload)
│   ├── echo_back.py, echo_probe.py    # Двунаправленный echo-тест (Тест 4)
│   ├── term.py                        # Чтение логов платы с USB CDC (COM3 по умолчанию)
│   ├── rx_snap.py                     # Снимок /api/stats webgui одной строкой (для дельт)
│   └── gen_streebog_consts.py и др.   # Генераторы констант ГОСТ, дифвекторы VKO, WG-референс (Go)
├── SDK/                               # Официальный SDK Baikal Electronics (в git не входит)
├── .env.example                       # Полный список переменных BAIKAL_* с комментариями
└── README.md
```

---

## Требования и окружение

Тулчейн и утилиты поставляются вместе с SDK Baikal Electronics — отдельная установка компилятора не нужна.

| Компонент | Где находится | Обязателен | Примечание |
|-----------|---------------|------------|------------|
| **RISC-V GCC 15.2.0** (`riscv32-none-elf-gcc`) | `SDK/Tools/toolchain/riscv32-none-elf/bin` | Да (сборка) | Специфичные specs: `be_u1000_core0.specs` и др. |
| **make** | `SDK/Tools/toolchain/xpack-windows-build-tools/bin` | Да (сборка) | В системный PATH не входит |
| **dfu-util** | `SDK/Tools/toolchain/xpack-windows-build-tools/bin` | Да (заливка) | В системный PATH не входит |
| **Python 3** | Установить отдельно | Да (сервер, `term.py`, `init_tool.py`) | Пакеты: `pip install -r requirements.txt` (fastapi + uvicorn); рекомендуется venv `.venv` |
| **ffmpeg / ffplay** | Установить отдельно | Нет | Каталог задаётся в `.env` (`BAIKAL_FFMPEG_DIR`); нужен для стриминговых тестов и панелей |
| **VLC** | Установить отдельно | Нет | Альтернативный плеер для приема потока |

**Настройки (`.env`):** все переменные `BAIKAL_*` (порты, SPI-модель эмулятора, WG-режим, rekey, ключ MGM-прототипа, каталог ffmpeg) перечислены с комментариями в **`.env.example`** — скопируйте его в `.env` и раскомментируйте нужное. Уже установленные переменные окружения имеют приоритет над `.env`; сам `.env` содержит секреты и в git не попадает.

**Runtime-конфиги стенда** генерируются инструментами и в git не входят (шаблоны — `*_example.json`): `server/board_keys.json` (публичный ключ платы, пишет приёмка при первой accept-сессии), `server/gs_config.json` (allowlist пиров СШ, путь переопределяется `BAIKAL_GS_CONFIG`), `server/streamgui/config.json` (настройки трансляции, правятся в GUI источника).

**Регресс софтверного тракта** (одна команда, без платы): `python server/tools_sw_regression.py` — selfcheck (DLL-крипта MGM+WG, WG-сессия, envload) + stage4 (конфиг-канал Socket 7) + gwctl (управление внутри туннеля) + кросс-приёмки C↔PY (если собраны tests/test_gwcfg.exe и tests/test_gwctl.exe: `mingw32-make -C tests`). Требует свободных портов стенда. Запускать перед заливкой прошивки и коммитом.

**Самопроверка источника** (на ноутбуке, перед стенд-сессией): `python server/tools_source_check.py` — ffmpeg/сборка, камеры dshow, зомби-ffmpeg, и главное — пейсер-тест 12 с (темп ~152 дат/с, пачки ≤ бакета 6, размер 1316 Б, drop=0). 5/5 PASS = источник готов.

**АРМ инициализации** (`http://127.0.0.1:8080`, четвёртая вкладка панелей): конфигурация платы и перевод в боевой режим. Конфиг (`server/crypto/board_config.json`, контроль CRC32):
- `passthrough_enabled` — **опция конфига**: `true` = прозрачный UDP-relay (отладка Этапа 1), `false` = только WG-туннель (plain отбрасывается, счётчик `plain_dropped` на СШ);
- `dev_mode` — `true` (CONFIG) = конфиг-канал открыт, конфиги можно править/грузить на живом тракте; `false` (OPERATIONAL) = конфиг-канал закрыт (403), работает только защищённое соединение; возврат в CONFIG — сервисная процедура (правка файла + рестарт).
Сценарий: сгенерировать конфиг → «Применить» (CRC32 подтверждается платой/эмулятором и СШ) → при необходимости править в dev_mode → «Финализация» (soft/strict) — см. `initialization_process.md`, форматы — `config_formats.md`.

### Работа с двумя машинами (ПК-приёмник + ноутбук-источник)

Репозиторий один — GitHub; изменения делаются на ПК, ноутбук только забирает:

```powershell
# на ПК (здесь): после правок
git add -A ; git commit -m "..." ; git push

# на ноутбуке-источнике: разово
git clone https://github.com/grigoriev-rk/baikal_project.git
pip install -r requirements.txt
# ffmpeg: скопировать baikal_tools в %LOCALAPPDATA% (см. .env.example)

# на ноутбуке: каждое обновление
git pull
python server\tools_source_check.py   # 5/5 PASS — можно стримить
cd server ; python -m streamgui       # http://127.0.0.1:8085 (webgui на ноутбуке НЕ запускать)
```

Памятка стенда: источник = `streamgui` (ноутбук); приёмник = `webgui` (ПК); эмулятор шлюза нужен только без платы. Правило одного слушателя: `:5006` — либо плата, либо webgui, либо эмулятор.

Задачи VS Code (`.vscode/tasks.json`) сами подставляют пути из `SDK/Tools/toolchain` в PATH, поэтому для сборки и заливки из VS Code ничего дополнительно настраивать не нужно.

---

## Быстрый старт с прошивкой

### Сборка прошивки
В VS Code нажать `Ctrl+Shift+B` (задача **Build EVU-LI-2.1 Firmware**)
или в командной строке из корня проекта:
```powershell
cd firmware
make
```

### Прошивка в плату (USB DFU eFlash)
Порядок: подключить USB платы → питание off/on при переключателях ON/ON → плата ожидает в DFU → заливка.

В меню VS Code: `Terminal` → `Run Task` → **Flash EVU-LI-2.1 (DFU eFlash)**
или из корня проекта, с dfu-util из SDK:
```powershell
cd firmware
..\SDK\Tools\toolchain\xpack-windows-build-tools\bin\dfu-util.exe --alt 2 --download output\debug\baikal_cryptogateway.bin
```
Обрыв закачки до «Download done.» = битый образ, повторить; ошибка чтения DFU-статуса в конце штатна — плата уже уходит в перезагрузку в приложение.

### Чтение логов платы
```powershell
python tools\term.py          # COM3 по умолчанию
python tools\term.py COM7     # порт можно указать аргументом
```
Скрипт открывает COM-порт на 115200 8-N-1 и выводит телеметрию с USB CDC. Номер COM-порта меняется при переподключении платы — смотрите Диспетчер устройств («USB Serial Device», `VID_600D&PID_1705`).

---

## Тестирование стенда

Пошаговая инструкция — в `docs/network_scheme.md`. Коротко:

1. Запустить приемник на ПК (10.50.2.100): `python server\receiver.py` (порт 5006 — один слушатель: либо receiver, либо VLC)
2. Запустить генератор на ноутбуке (10.50.1.100): `python tools\stream_camera.py 10.50.1.10 5006 200` (третий аргумент — темп, пак/с)
3. Наблюдать статистику в окне приемника и в логе платы (`python tools\term.py COM7`)
