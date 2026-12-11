#include "wg_transport.h"

static void w_zero(uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) p[i] = 0;
}
static void w_copy(uint8_t *d, const uint8_t *s, size_t n) {
    for (size_t i = 0; i < n; i++) d[i] = s[i];
}
static void put_u32le(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static void put_u64le(uint8_t *p, uint64_t v) {
    for (int i = 0; i < 8; i++) p[i] = (uint8_t)(v >> (8 * i));
}
static uint32_t get_u32le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static uint64_t get_u64le(const uint8_t *p) {
    uint64_t v = 0;
    for (int i = 7; i >= 0; i--) v = (v << 8) | p[i];
    return v;
}

void wg_tr_keypair_init(wg_keypair *kp,
                        const uint8_t send_key[32], const uint8_t recv_key[32],
                        uint32_t local_index, uint32_t remote_index) {
    w_copy(kp->send_key, send_key, 32);
    w_copy(kp->recv_key, recv_key, 32);
    kp->local_index = local_index;
    kp->remote_index = remote_index;
    kp->send_counter = 0;
    wg_replay_reset(&kp->replay);
    /* № 56: развёртка ключей один раз на пару (было — на каждую датаграмму) */
    mgm_init(&kp->send_mgm, kp->send_key);
    mgm_init(&kp->recv_mgm, kp->recv_key);
    kp->valid = 1;
}

int wg_tr_seal(wg_keypair *kp, const uint8_t *pt, size_t pt_len,
               uint8_t *out, size_t out_cap, size_t *out_len) {
    if (!kp->valid) return -1;
    size_t padded = (pt_len + 15u) & ~(size_t)15u;
    if (out_cap < WG_TR_HEADER_SIZE + padded + MGM_TAG_SIZE) return -2;

    put_u32le(out, 4u);                       /* MessageTransportType */
    put_u32le(out + 4, kp->remote_index);     /* fieldReceiver */
    put_u64le(out + 8, kp->send_counter);     /* fieldCounter */

    uint8_t nonce[16];
    w_zero(nonce, 8);
    put_u64le(nonce + 8, kp->send_counter);

    /* AAD: Type || SenderLocalIndex || ReceiverLocalIndex (send.go:544-547) */
    uint8_t ad[12];
    put_u32le(ad, 4u);
    put_u32le(ad + 4, kp->local_index);
    put_u32le(ad + 8, kp->remote_index);

    w_copy(out + WG_TR_HEADER_SIZE, pt, pt_len);
    w_zero(out + WG_TR_HEADER_SIZE + pt_len, padded - pt_len);

    /* № 56: кэшированный контекст — без развёртки ключа на вызов */
    mgm_seal(&kp->send_mgm, out + WG_TR_HEADER_SIZE, nonce,
             out + WG_TR_HEADER_SIZE, padded, ad, 12);

    kp->send_counter++;
    *out_len = WG_TR_HEADER_SIZE + padded + MGM_TAG_SIZE;
    return 0;
}

int wg_tr_open(wg_keypair *kp, const uint8_t *pkt, size_t pkt_len,
               uint8_t *out, size_t out_cap, size_t *out_len,
               uint64_t *counter_out) {
    if (!kp->valid) return -1;
    if (pkt_len < WG_TR_HEADER_SIZE + MGM_TAG_SIZE) return -2;
    if (get_u32le(pkt) != 4u) return -3;
    if (get_u32le(pkt + 4) != kp->local_index) return -4;

    uint64_t counter = get_u64le(pkt + 8);
    if (counter_out) *counter_out = counter;

    size_t ct_len = pkt_len - WG_TR_HEADER_SIZE;
    size_t pt_len = ct_len - MGM_TAG_SIZE;
    if (out_cap < pt_len) return -2;

    uint8_t nonce[16];
    w_zero(nonce, 8);
    put_u64le(nonce + 8, counter);

    /* AAD со стороны приёмника (receive.go:270-272):
     * Type || SenderLocalIndex(=наш remote) || ReceiverLocalIndex(=наш local) */
    uint8_t ad[12];
    put_u32le(ad, 4u);
    put_u32le(ad + 4, kp->remote_index);
    put_u32le(ad + 8, kp->local_index);

    /* № 56: кэшированный контекст — без развёртки ключа на вызов */
    if (mgm_open(&kp->recv_mgm, out, nonce, pkt + WG_TR_HEADER_SIZE,
                 ct_len, ad, 12) != 0)
        return -6;

    /* фильтр обновляется только для аутентифицированного пакета */
    if (!wg_replay_check(&kp->replay, counter)) return -5;

    *out_len = pt_len; /* с дополнением — как в эталоне */
    return 0;
}
