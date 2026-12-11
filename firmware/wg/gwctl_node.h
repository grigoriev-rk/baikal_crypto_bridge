#pragma once
/*
 * gwctl_node.h — протокольное ядро gwctl на МК (№ 66): периодика
 * (HELLO 2 с / TELEMETRY 5 с) и диспетчер команд СШ (PING/STATUS/RECONFIG)
 * с правилом № 60 — ответы несут ЭХО seq команды.
 *
 * Транспорт-агностик: тик/он-фрейм возвращают кадр в буфер вызывающего;
 * отправку в WG type-4 (шифрование + UDP) выполняет вызывающий, когда
 * WG будет портирован на плату (на эмуляторе это wg.seal + sendto).
 * До того кадры ядра никуда не уходят — счётчик построенных кадров виден
 * в COM-телеметрии (признак жизни ядра).
 *
 * Политики зеркалят gateway_emu (№ 60/62):
 *   CMD_PING     -> PONG {"echo": t}                  (seq эхо);
 *   CMD_STATUS   -> STATUS {fw,uptime_s,rx,tx,drop,buffer_kb,buffer_used,
 *                           cfg_crc32,dev_mode,passthrough_enabled};
 *   CMD_RECONFIG -> apply patch (только buffer_kb); возврат в CONFIG
 *                   (dev_mode) запрещён -> ACK {ok:0,status:5};
 *   прочее       -> нет ответа.
 * Значения bool в JSON — 1/0 (int): СШ парсит json.loads, потребители
 * используют truthiness; кросс-векторы используют ту же конвенцию.
 *
 * Freestanding C99; вся память — буферы вызывающего.
 */
#include <stdint.h>
#include <stddef.h>
#include "gwctl.h"

#define GWCTL_HELLO_PERIOD_MS 2000u
#define GWCTL_TELEMETRY_PERIOD_MS 5000u

typedef struct {
    const char *fw;                         /* "v13-ctrl-staged" и т.п. */
    uint8_t dev_mode;                       /* 1 = CONFIG, 0 = OPERATIONAL */
    uint8_t passthrough_enabled;
    uint32_t buffer_kb;
    /* --- провайдеры динамики (вызовы только из tick/on_frame) --- */
    uint32_t (*uptime_s)(void);             /* секунды с старта */
    void (*counters)(uint32_t *rx, uint32_t *tx, uint32_t *drop,
                     uint32_t *used);
    uint32_t (*busy_pct_x10)(void);         /* 3.2 % -> 32 */
    uint32_t (*bitrate_kbps_x10)(void);
    uint32_t (*cfg_crc)(void);              /* CRC32 активного конфига */
} gwctl_node_cfg_t;

void gwctl_node_init(const gwctl_node_cfg_t *cfg, uint32_t now_ms);

/* № 70-M3: синхронизация режима из ПРИМЕНЁННОГО конфига (HELLO/STATUS
 * не должны показывать стартовые константы — ловлено живой сессией). */
void gwctl_node_set_mode(uint8_t dev_mode, uint8_t passthrough_enabled);

/* Периодика: HELLO/TELEMETRY по расписанию; возвращает ДЛИНУ кадра
 * (отправляет вызывающий) или 0 (сегодня нечего слать) / -1 (не влез). */
int gwctl_node_tick(uint32_t now_ms, uint8_t *out, size_t cap);

/* Команда от СШ (конверт уже распарсен gwctl_parse); 0 = ответа нет. */
int gwctl_node_on_frame(const gwctl_frame_t *fr, uint8_t *out, size_t cap);

/* Текущий buffer_kb (после apply'ов RECONFIG). */
uint32_t gwctl_node_buffer_kb(void);

/* Счётчики ядра (COM-телеметрия). */
typedef struct {
    uint32_t hello_sent;
    uint32_t telemetry_sent;
    uint32_t cmds_rx;
    uint32_t replies_sent;
    uint32_t reconfig_ok;
    uint32_t reconfig_deny;
} gwctl_node_stats_t;

const gwctl_node_stats_t *gwctl_node_stats(void);
