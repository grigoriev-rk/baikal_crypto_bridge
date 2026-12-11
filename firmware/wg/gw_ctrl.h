#pragma once
/*
 * gw_ctrl.h — приёмная сторона конфиг-канала на МК (Этап 4, № 65).
 *
 * Staged-сборка: make GW_CTRL=1 включает TCP-сервер Socket 7 (ETH2, :9999):
 * кадры [len u32][GatewayConfig pb][crc32] от АРМ (gwcfg_channel.py) →
 * gwcfg_frame_feed → gwcfg_decode_config → apply (RAM + CRC) → ConfigResponse.
 *
 * Границы v13 (честно, без обмана в журнале):
 *  - конфиг применяется в ОЗУ (s_cfg) + телеметрия; eFlash-слоты и
 *    ключевая пара МК — следующая итерация (№ 67), response без pub_key;
 *  - целостность канала = CRC32 кадра; имитовставка cfg_mac (№ 43)
 *    входит в eFlash-образ (экспорт АРМ), в pb-схеме Socket 7 её нет;
 *  - apply с dev_mode=false → канал закрывается до power cycle
 *    («сервисная процедура с физическим доступом», № 60).
 *
 * Дефолтная сборка (без GW_CTRL) поведение v11/v12 не меняет.
 */
#include <stdint.h>
#include <stddef.h>
#include "gwcfg.h"
#include "keypair.h"

#define GW_CTRL_SN 7u           /* Socket 7 ETH2 */
#define GW_CTRL_PORT 9999u

typedef struct {
    uint32_t conn_opens;        /* успешных accept (ESTABLISHED) */
    uint32_t frames_ok;         /* кадров с верным CRC32 */
    uint32_t frames_bad;        /* CRC/обрыв */
    uint32_t decode_ok;         /* GatewayConfig разобран */
    uint32_t decode_bad;        /* статус 1/2 (версия/формат) */
    uint32_t applied;           /* применённых конфигураций */
    uint32_t closed_operational;/* закрытий канала после dev_mode=false */
    uint32_t tx_responses;
    uint32_t open_fails;        /* № 68: отказов socket() */
    uint32_t listen_fails;      /* № 68: отказов listen() */
    uint32_t slot_reads;        /* № 69: успешных загрузок из eFlash-слотов */
    uint32_t slot_saves;        /* № 69: записей конфига в слоты */
    uint32_t slot_errors;       /* № 69: отказов записей (обе попытки) */
    uint32_t kp_restored;       /* № 71: загрузок пары из рекорда слотов */
    uint32_t kp_generated;      /* № 71: генераций пары (старт без рекорда) */
    uint32_t kp_errors;         /* № 71: отказов генерации/упаковки пары */
} gw_ctrl_stats_t;

/* Переключение активного W5500 (реализация в main.c — CS1/CS2). */
void board_set_active_w5500(uint8_t chip_id);

void gw_ctrl_init(void);
/* Вызывать из главного цикла; неблокирующе обслуживает Socket 7. */
void gw_ctrl_poll(void);
const gw_ctrl_stats_t *gw_ctrl_stats(void);
/* CRC32 последнего применённого конфига (эхо ConfigResponse). */
uint32_t gw_ctrl_cfg_crc(void);

/* № 70-M3: eFlash-персистенция конфига — только в простое Data Plane
 * (клин живой платы 05.12: запись eFlash при активном медиа 169 пак/с
 * вешала чип). main.c регистрирует предикат простоя; NULL = писать сразу. */
typedef uint8_t (*gw_ctrl_idle_fn)(void);
void gw_ctrl_set_idle_fn(gw_ctrl_idle_fn fn);


/* № 70: доступ wg_link к активному конфигу/паре/энтропии. */
const gwcfg_cfg_t *gw_ctrl_cfg(void);       /* активный конфиг (ОЗУ) */
const gw_keypair_t *gw_ctrl_keypair(void);  /* пара МК (have/pub33/prv_be) */
void gw_ctrl_entropy32(uint8_t out[32]);    /* джиттер-энтропия (эфемерные) */
