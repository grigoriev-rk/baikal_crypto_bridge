#pragma once
/*
 * wg_link.h — WG-сессия с платы (№ 70, веха M3): инициатор Noise
 * IKpsk2-GOST к СШ. Адрес/порт/K_pub_GS — из применённого конфига
 * (gwctrl/gwcfg: srv_ip, srv_wg_port, srv_wg_pub_key[33]); собственная
 * пара — из gw_ctrl (keypair, eFlash-рекорд). Поверх туннеля живёт
 * gwctl_node (№ 66): периодика HELLO/TELEMETRY + команды СШ.
 *
 * Транспорт: W5500 ETH2 Socket 1 (UDP, локальный порт 47999);
 * WG type-4 (wg_transport) поверх UDP, датаграмма = пакет WG.
 *
 * Хендшейк: wg_hs_init (VKO, тяжёлый) — ОДИН раз на смену (пара, пир);
 * на ретрай только эфемерная + create_initiation (самодостаточна:
 * InitialChain/Hash пересобираются с нуля — M2b-2). Ретраи 3 с с
 * удвоением до 15 с. Rekey (M4) и keepalive — следующие итерации.
 *
 * Энтропия эфемерной — gw_ctrl_entropy32 (джиттер, временное решение).
 * TAI64N — от uptime (после power cycle метка уходит назад; анти-replay
 * на стороне СШ-прототипа не ведётся — при повторном handshake после
 * перезагрузки платы СШ перезапустить, фиксация в журнале № 70).
 *
 * Freestanding C99, без malloc; буферы статические (RAM 7.5/32 КБ, v15).
 */
#include <stdint.h>

#define WG_LINK_SN          1u        /* Socket 1 ETH2 */
#define WG_LINK_LOCAL_PORT  47999u
#define WG_LINK_MTU         1400u     /* № 70-M3: медиа 1316 + фрейминг + теги */

typedef struct {
    uint8_t  state;         /* 0 нет конфига/ключей, 1 initiating, 2 up */
    uint32_t hs_tries;      /* отправлено initiation */
    uint32_t hs_ok;         /* установленных сессий */
    uint32_t ctl_tx;        /* кадров gwctl отправлено (seal ok) */
    uint32_t ctl_rx;        /* кадров gwctl принято (open+parse ok) */
    uint32_t open_err;      /* отказов open/parse/handshake-математики */
    uint32_t tx_err;        /* отказов socket/sendto */
    uint32_t media_tx;      /* № 70-M3: медиа-датаграмм в туннель */
    uint32_t media_err;     /* № 70-M3: отказов медиа (нет сессии/буфер) */
} wg_link_stats_t;

void wg_link_init(uint32_t now_ms);
/* Неблокрущий тик из главного цикла: handshake-ретраи, дренаж RX,
 * периодика gwctl (seal+sendto), диспетчер команд СШ. */
void wg_link_poll(uint32_t now_ms);
const wg_link_stats_t *wg_link_stats(void);

/* № 70-M3: сессия установлена (медиа можно слать). */
uint8_t wg_link_session_up(void);
/* Медиа-датаграмма -> фрейминг [len u16 BE] -> seal type-4 -> UDP к СШ.
 * 0 — ok; -1 — сессии нет; -2 — не влезло; -3 — ошибка seal/сокета. */
int wg_link_send_media(const uint8_t *pkt, size_t n);