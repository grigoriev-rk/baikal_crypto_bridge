/*
 * wg_link.c — реализация WG-сессии с платы (№ 70). См. wg_link.h.
 */
#include "wg_link.h"
#include "wg_handshake.h"
#include "wg_transport.h"
#include "gwctl_node.h"
#include "gw_ctrl.h"
#include "gwcfg.h"
#include "socket.h"
#include <string.h>

void board_set_active_w5500(uint8_t chip_id);

#define WG_LINK_IDX       0xC1700001u   /* sender_index/local_index (как my_idx в M2c) */
#define WG_LINK_RETRY_MS  3000u
#define WG_LINK_RETRY_MAX 15000u
#define WG_LINK_DRAIN_MAX 4u

enum { WGS_NO_CFG = 0, WGS_INITING, WGS_UP };

static wg_hs_ctx   s_hs;
static wg_keypair  s_tr;
static wg_link_stats_t s_st;
static uint8_t  s_state = WGS_NO_CFG;
static uint8_t  s_keys_ok;          /* wg_hs_init сделан для текущей (kp, пир) */
static uint8_t  s_ip4[4];
static uint8_t  s_pub33[33];
static uint16_t s_port;
static uint32_t s_last_try_ms;
static uint32_t s_retry_ms = WG_LINK_RETRY_MS;
static uint32_t s_cfg_id;           /* port ^ pub[0..7]: смена конфига -> рестарт */
static uint8_t  s_rbuf[WG_LINK_MTU];
static uint8_t  s_pt[WG_LINK_MTU];
static uint8_t  s_pkt[WG_LINK_MTU + WG_TR_OVERHEAD];
static uint8_t  s_mbuf[WG_LINK_MTU + 2];   /* фрейминг [len u16 BE] */
static uint8_t  s_fr[600];

/* TAI64N от uptime (tai64n.go: secs BE c TAI64-меткой, nano & ~0xFFFFFF). */
static void tai64n_uptime(uint32_t now_ms, uint8_t ts[12])
{
    uint64_t secs = 0x400000000000000aULL + (uint64_t)(now_ms / 1000u);
    uint32_t nano = (uint32_t)((now_ms % 1000u) * 1000000u) & 0xFF000000u;
    int i;
    for (i = 0; i < 8; i++)
        ts[i] = (uint8_t)(secs >> (56 - 8 * i));
    ts[8]  = (uint8_t)(nano >> 24);
    ts[9]  = (uint8_t)(nano >> 16);
    ts[10] = (uint8_t)(nano >> 8);
    ts[11] = (uint8_t)nano;
}

static int ip4_parse(const char *s, uint8_t out[4])
{
    uint32_t v = 0;
    int oct = 0, got = 0;
    while (*s) {
        if (*s >= '0' && *s <= '9') {
            v = v * 10u + (uint32_t)(*s - '0');
            if (v > 255u) return -1;
            got = 1;
        } else if (*s == '.') {
            if (!got || oct > 2) return -1;
            out[oct++] = (uint8_t)v;
            v = 0; got = 0;
        } else {
            return -1;
        }
        s++;
    }
    if (!got || oct != 3) return -1;
    out[3] = (uint8_t)v;
    return 0;
}

/* UDP-сокет ETH2: самовосстановление (по образцу № 68). */
static int sock_ready(void)
{
    if (getSn_SR(WG_LINK_SN) == SOCK_UDP)
        return 1;
    close(WG_LINK_SN);
    if (socket(WG_LINK_SN, Sn_MR_UDP, WG_LINK_LOCAL_PORT, 0x00) !=
        (int8_t)WG_LINK_SN) {
        s_st.tx_err++;
        return 0;
    }
    return getSn_SR(WG_LINK_SN) == SOCK_UDP;
}

static int link_send_framed(const uint8_t *data, size_t n)
{
    size_t pn = 0;
    if (n > WG_LINK_MTU)
        return -2;
    /* № 70: фрейминг wg_session (WG-транспорт несёт [len u16 BE][данные];
     * ловлено живой сессией: без префикса СШ отбрасывал всё как
     * «битый фрейм») */
    s_mbuf[0] = (uint8_t)(n >> 8);
    s_mbuf[1] = (uint8_t)(n & 0xFFu);
    memcpy(s_mbuf + 2, data, n);
    if (wg_tr_seal(&s_tr, s_mbuf, n + 2, s_pkt, sizeof(s_pkt), &pn) != 0) {
        s_st.open_err++;
        return -3;
    }
    board_set_active_w5500(2);
    if (!sock_ready() ||
        sendto(WG_LINK_SN, s_pkt, (uint16_t)pn, s_ip4, s_port) <= 0) {
        s_st.tx_err++;
        return -3;
    }
    return (int)pn;
}

static int ctl_send(const uint8_t *frm, size_t n)
{
    return link_send_framed(frm, n);
}

uint8_t wg_link_session_up(void)
{
    return (s_state == WGS_UP) ? 1u : 0u;
}

int wg_link_send_media(const uint8_t *pkt, size_t n)
{
    int rc;
    if (s_state != WGS_UP) {
        s_st.media_err++;
        return -1;
    }
    rc = link_send_framed(pkt, n);
    if (rc > 0) {
        s_st.media_tx++;
        return 0;
    }
    s_st.media_err++;
    return rc;
}

static void hs_try(uint32_t now_ms)
{
    const gw_keypair_t *kp = gw_ctrl_keypair();
    uint8_t eph[32], ts[12];

    s_last_try_ms = now_ms;
    if (!s_keys_ok) {
        if (wg_hs_init(&s_hs, kp->prv_be, s_pub33, NULL) != 0) {
            s_st.open_err++;
            return;
        }
        s_keys_ok = 1;
    }
    gw_ctrl_entropy32(eph);
    wg_hs_set_ephemeral(&s_hs, eph);
    tai64n_uptime(now_ms, ts);
    if (wg_hs_create_initiation(&s_hs, WG_LINK_IDX, ts, s_pkt) != 0) {
        s_st.open_err++;
        return;
    }
    board_set_active_w5500(2);
    if (!sock_ready() ||
        sendto(WG_LINK_SN, s_pkt, (uint16_t)WG_HS_MSG_INIT_SIZE,
               s_ip4, s_port) <= 0) {
        s_st.tx_err++;
        return;
    }
    s_state = WGS_INITING;
    s_st.hs_tries++;
    s_retry_ms *= 2u;
    if (s_retry_ms > WG_LINK_RETRY_MAX)
        s_retry_ms = WG_LINK_RETRY_MAX;
}

/* Смена применённого конфига (порт/ключ пира) -> рестарт хендшейка. */
static void cfg_changed(const gwcfg_cfg_t *c)
{
    uint32_t id = c->srv_wg_port;
    int i;
    for (i = 0; i < 8; i++)
        id ^= (uint32_t)c->srv_wg_pub_key[i] << ((i & 3u) * 8u);
    if (id != s_cfg_id) {
        s_cfg_id = id;
        s_keys_ok = 0;
        s_state = WGS_NO_CFG;
        s_retry_ms = WG_LINK_RETRY_MS;
    }
}

void wg_link_init(uint32_t now_ms)
{
    (void)now_ms;
    memset(&s_st, 0, sizeof(s_st));
    s_state = WGS_NO_CFG;
}

void wg_link_poll(uint32_t now_ms)
{
    const gwcfg_cfg_t *c = gw_ctrl_cfg();
    const gw_keypair_t *kp = gw_ctrl_keypair();
    uint8_t eligible = (c && kp->have &&
                        c->srv_key_len == 33 && c->srv_wg_port != 0);

    if (!eligible) {
        s_state = WGS_NO_CFG;
        s_st.state = WGS_NO_CFG;
        return;
    }
    cfg_changed(c);
    if (s_state == WGS_NO_CFG) {
        if (ip4_parse(c->srv_ip, s_ip4) != 0)
            return;
        memcpy(s_pub33, c->srv_wg_pub_key, 33);
        s_port = (uint16_t)c->srv_wg_port;
        if ((uint32_t)(now_ms - s_last_try_ms) < s_retry_ms)
            return;
        hs_try(now_ms);
        return;
    }

    board_set_active_w5500(2);
    if (!sock_ready())
        return;
    s_st.state = s_state;   /* № 70: телеметрия видит реальное состояние */

    /* Дренаж RX: response хендшейка (125 Б) либо type-4 от СШ. */
    {
        uint32_t d;
        for (d = 0; d < WG_LINK_DRAIN_MAX; d++) {
            uint8_t rip[4];
            uint16_t rport = 0;
            int32_t n;
            if (getSn_RX_RSR(WG_LINK_SN) == 0)
                break;
            n = recvfrom(WG_LINK_SN, s_rbuf, sizeof(s_rbuf), rip, &rport);
            if (n <= 0)
                break;
            if (s_state == WGS_INITING) {
                uint8_t sk[32], rk[32];
                if ((size_t)n != WG_HS_MSG_RESP_SIZE ||
                    wg_hs_consume_response(&s_hs, s_rbuf) != 0)
                    continue;
                if (wg_hs_derive_keys(&s_hs, sk, rk) != 0) {
                    s_st.open_err++;
                    s_state = WGS_NO_CFG;
                    break;
                }
                wg_tr_keypair_init(&s_tr, sk, rk, WG_LINK_IDX,
                                   s_hs.remote_index);
                s_state = WGS_UP;
                s_st.hs_ok++;
                s_retry_ms = WG_LINK_RETRY_MS;
            } else {
                size_t ptn = 0;
                uint64_t ctr;
                gwctl_frame_t fr;
                int rn;
                size_t fn;
                if (wg_tr_open(&s_tr, s_rbuf, (size_t)n, s_pt, sizeof(s_pt),
                               &ptn, &ctr) != 0 ||
                    ptn < 2u) {
                    s_st.open_err++;
                    continue;
                }
                /* № 70: фрейминг [len u16 BE][gwctl-кадр][pad] (wg_session) */
                fn = ((size_t)s_pt[0] << 8) | (size_t)s_pt[1];
                if (fn == 0u || fn > ptn - 2u ||
                    gwctl_parse(s_pt + 2, fn, &fr) != 0) {
                    s_st.open_err++;
                    continue;
                }
                s_st.ctl_rx++;
                rn = gwctl_node_on_frame(&fr, s_fr, sizeof(s_fr));
                if (rn > 0 && ctl_send(s_fr, (size_t)rn) > 0)
                    s_st.ctl_tx++;
            }
        }
    }

    if (s_state == WGS_UP) {
        int fn = gwctl_node_tick(now_ms, s_fr, sizeof(s_fr));
        if (fn > 0 && ctl_send(s_fr, (size_t)fn) > 0)
            s_st.ctl_tx++;
    } else if (s_state == WGS_INITING &&
               (uint32_t)(now_ms - s_last_try_ms) >= s_retry_ms) {
        hs_try(now_ms);
    }
}

const wg_link_stats_t *wg_link_stats(void) { return &s_st; }
