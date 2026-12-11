/*
 * wg_bridge.c — тонкая C-обёртка над firmware/wg для использования из Python
 * (ctypes) на СШ и в эмуляторе шлюза.
 *
 * ВАЖНО: компилируется из ТЕХ ЖЕ исходников, что войдут в прошивку Core 1
 * (mgm.c, kuznyechik.c, wg_handshake.c, wg_transport.c, wg_replay.c,
 * gost3410.c, streebog.c) — software-тракт и плата считают бит-в-бит
 * совпадающий криптокод (решение Этапа 2, development_history № 36, № 39).
 *
 * v2 (№ 39): плоские экспорты стейт-машины хендшейка Noise IKpsk2-GOST и
 * транспорта WG type 4. Контексты — opaque-буферы (размер через
 * gw_hs_size()/gw_tr_kp_size()), чтобы не возиться с layout структур из
 * ctypes. Источник энтропии и времени — ВНЕШНИЕ (передаются из Python:
 * secrets -> gw_hs_set_ephemeral, время -> timestamp12).
 *
 * API v1 (MGM): gw_seal/gw_open/gw_selftest — не изменились.
 */
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "mgm.h"
#include "wg_handshake.h"
#include "wg_transport.h"
#include "gost3410.h"
#if defined(KUZ_LS_ENABLE)
#include "kuznyechik_ls.h"   /* gw_tables_init(): ускорение MGM (M5) */
#endif

/* ---------- MGM (v1) ---------- */

int gw_seal(const uint8_t *key, const uint8_t *nonce,
            const uint8_t *pt, int pt_len,
            const uint8_t *ad, int ad_len,
            uint8_t *dst)
{
    mgm_ctx ctx;
    mgm_init(&ctx, key);
    mgm_seal(&ctx, dst, nonce, pt, (size_t)pt_len, ad, (size_t)ad_len);
    return 0;
}

int gw_open(const uint8_t *key, const uint8_t *nonce,
            const uint8_t *ct, int ct_len,
            const uint8_t *ad, int ad_len,
            uint8_t *dst)
{
    mgm_ctx ctx;
    if (ct_len < MGM_TAG_SIZE) {
        return -1;
    }
    mgm_init(&ctx, key);
    return mgm_open(&ctx, dst, nonce, ct, (size_t)ct_len, ad, (size_t)ad_len);
}

/* ---------- opaque-размеры контекстов ---------- */

int gw_hs_size(void)    { return (int)sizeof(wg_hs_ctx); }
int gw_tr_kp_size(void) { return (int)sizeof(wg_keypair); }

/* Публичный ключ из приватного (генерация wg_keys.json): 0 — ok. */
int gw_pubkey_from_prv(const uint8_t *prv_be, uint8_t *pub33)
{
    return g3410_pubkey_from_private(prv_be, pub33, &G3410_PARAMSET_A);
}

/* Генерация LS-таблиц «Кузнечика» (веха M5) — вызвать один раз при старте.
 * Идемпотентно; после этого mgm_e_block() использует табличное шифрование. */
int gw_tables_init(void)
{
    kuznyechik_tables_init();
    return kuznyechik_tables_ready();
}

/* ---------- хендшейк (v2) ---------- */

int gw_hs_init(void *ctx, const uint8_t *own_prv, const uint8_t *remote_pub,
               const uint8_t *psk)
{
    return wg_hs_init((wg_hs_ctx *)ctx, own_prv, remote_pub, psk);
}

void gw_hs_set_ephemeral(void *ctx, const uint8_t *eph_prv)
{
    wg_hs_set_ephemeral((wg_hs_ctx *)ctx, eph_prv);
}

int gw_hs_create_initiation(void *ctx, uint32_t sender_index,
                            const uint8_t *ts12, uint8_t *out)
{
    return wg_hs_create_initiation((wg_hs_ctx *)ctx, sender_index, ts12, out);
}

int gw_hs_consume_response(void *ctx, const uint8_t *msg)
{
    return wg_hs_consume_response((wg_hs_ctx *)ctx, msg);
}

int gw_hs_derive_keys(void *ctx, uint8_t *send_key, uint8_t *recv_key)
{
    return wg_hs_derive_keys((wg_hs_ctx *)ctx, send_key, recv_key);
}

int gw_hs_consume_initiation(void *ctx, const uint8_t *msg, uint8_t *ts_out)
{
    return wg_hs_consume_initiation((wg_hs_ctx *)ctx, msg, ts_out);
}

int gw_hs_create_response(void *ctx, uint32_t sender_index, uint8_t *out)
{
    return wg_hs_create_response((wg_hs_ctx *)ctx, sender_index, out);
}

/* ---------- транспорт WG type 4 ---------- */

int gw_tr_keypair_init(void *kp, const uint8_t *send_key,
                       const uint8_t *recv_key, uint32_t local_index,
                       uint32_t remote_index)
{
    wg_tr_keypair_init((wg_keypair *)kp, send_key, recv_key,
                       local_index, remote_index);
    return 0;
}

int gw_tr_seal(void *kp, const uint8_t *pt, int pt_len,
               uint8_t *out, int out_cap, int *out_len)
{
    size_t n = 0;
    int rc = wg_tr_seal((wg_keypair *)kp, pt, (size_t)pt_len,
                        out, (size_t)out_cap, &n);
    *out_len = (int)n;
    return rc;
}

int gw_tr_open(void *kp, const uint8_t *pkt, int pkt_len,
               uint8_t *out, int out_cap, int *out_len, uint64_t *counter)
{
    size_t n = 0;
    int rc = wg_tr_open((wg_keypair *)kp, pkt, (size_t)pkt_len,
                        out, (size_t)out_cap, &n, counter);
    *out_len = (int)n;
    return rc;
}

/* Гигиена ключей: затереть память (аналог zeroize из key_management.md). */
void gw_zeroize(void *p, int n)
{
    volatile uint8_t *v = (volatile uint8_t *)p;
    while (n-- > 0) {
        *v++ = 0;
    }
}

/* Самопроверка сборки: шифруем и расшифровываем 32 Б, сверяем с исходником.
 * Возврат 0 = DLL консистентна. */
int gw_selftest(void)
{
    const uint8_t key[32] = {
        0x88,0x99,0xaa,0xbb,0xcc,0xdd,0xee,0xff,0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,
        0xfe,0xdc,0xba,0x98,0x76,0x54,0x32,0x10,0x01,0x23,0x45,0x67,0x89,0xab,0xcd,0xef
    };
    const uint8_t nonce[16] = {0};   /* для selftest нулевой допустим */
    uint8_t pt[32], sealed[48], opened[32];
    int i;
    for (i = 0; i < 32; i++) {
        pt[i] = (uint8_t)(i * 7 + 3);
    }
    gw_seal(key, nonce, pt, 32, NULL, 0, sealed);
    if (gw_open(key, nonce, sealed, 48, NULL, 0, opened) != 0) {
        return -1;
    }
    for (i = 0; i < 32; i++) {
        if (pt[i] != opened[i]) {
            return -2;
        }
    }
    /* подмена байта шифртекста должна отвергаться тегом */
    sealed[0] ^= 0x01;
    if (gw_open(key, nonce, sealed, 48, NULL, 0, opened) == 0) {
        return -3;
    }
    return 0;
}

/* ---------- самопроверка DLL v2: полный цикл A<->B + транспорт ---------- */

static void gw_fill_prng(uint8_t *buf, int n)
{
    /* детерминированный PRNG для selftest (не криптостойкий — только чтобы
     * стороны получили разные эфемерки/ключи) */
    uint32_t s = 0x1234567u;
    int i;
    for (i = 0; i < n; i++) {
        s = s * 1103515245u + 12345u;
        buf[i] = (uint8_t)(s >> 24);
    }
}

int gw_hs_selftest(void)
{
    uint8_t a_prv[32], b_prv[32], a_pub[33], b_pub[33];
    uint8_t ephA[32], ephB[32], tsA[12];
    uint8_t init_msg[182], resp_msg[125];
    uint8_t send_a[32], recv_a[32], send_b[32], recv_b[32];
    static wg_hs_ctx A, B;               /* ~700 Б каждый — static, не стек */
    static wg_keypair ka, kb;
    static uint8_t pt[1316], pkt[1400], opened[1344];
    uint64_t ctr = 0;
    size_t out_len = 0;
    int rc, i;

    /* ключевые пары A (инициатор) и B (ответчик) */
    gw_fill_prng(a_prv, 32);
    if (g3410_pubkey_from_private(a_prv, a_pub, &G3410_PARAMSET_A) != 0) return -1;
    gw_fill_prng(b_prv, 32);
    if (g3410_pubkey_from_private(b_prv, b_pub, &G3410_PARAMSET_A) != 0) return -2;

    /* A: создаёт Initiation */
    if (wg_hs_init(&A, a_prv, b_pub, NULL) != 0) return -3;
    gw_fill_prng(ephA, 32);
    wg_hs_set_ephemeral(&A, ephA);
    gw_fill_prng(tsA, 12);
    if (wg_hs_create_initiation(&A, WG_HS_INDEX_INITIATOR, tsA, init_msg) != 0)
        return -4;

    /* B: принимает Initiation, создаёт Response */
    if (wg_hs_init(&B, b_prv, a_pub, NULL) != 0) return -5;
    gw_fill_prng(ephB, 32);
    wg_hs_set_ephemeral(&B, ephB);
    if (wg_hs_consume_initiation(&B, init_msg, tsA) != 0) return -6;
    if (wg_hs_create_response(&B, WG_HS_INDEX_RESPONDER, resp_msg) != 0) return -7;

    /* A: принимает Response, выводит ключи; B тоже */
    if (wg_hs_consume_response(&A, resp_msg) != 0) return -8;
    if (wg_hs_derive_keys(&A, send_a, recv_a) != 0) return -9;
    if (wg_hs_derive_keys(&B, send_b, recv_b) != 0) return -10;

    /* симметрия ключей: send одной стороны == recv другой */
    if (memcmp(send_a, recv_b, 32) != 0) return -11;
    if (memcmp(recv_a, send_b, 32) != 0) return -12;

    /* транспорт: A шлёт B, B открывает (WG type 4 + окно anti-replay) */
    for (i = 0; i < (int)sizeof(pt); i++) pt[i] = (uint8_t)(i * 5 + 1);
    wg_tr_keypair_init(&ka, send_a, recv_a,
                       WG_HS_INDEX_INITIATOR, WG_HS_INDEX_RESPONDER);
    wg_tr_keypair_init(&kb, send_b, recv_b,
                       WG_HS_INDEX_RESPONDER, WG_HS_INDEX_INITIATOR);
    rc = wg_tr_seal(&ka, pt, (int)sizeof(pt), pkt, (int)sizeof(pkt), &out_len);
    {
        /* ожидаемая длина: header + паддинг до 16 + тег */
        size_t padded = (sizeof(pt) + 15u) & ~(size_t)15u;
        if (rc != 0 || out_len != WG_TR_HEADER_SIZE + padded + WG_HS_TAG_SIZE)
            return -15;
    }
    {
        int pkt_len_saved = (int)out_len;
        {
            size_t padded = (sizeof(pt) + 15u) & ~(size_t)15u;
            rc = wg_tr_open(&kb, pkt, pkt_len_saved, opened, (int)sizeof(opened),
                            &out_len, &ctr);
            /* out_len — с паддингом (как в эталоне); counter первого пакета = 0
             * (инкремент в seal происходит ПОСЛЕ отправки) */
            if (rc != 0 || out_len != padded || ctr != 0) return -16;
        }
        if (memcmp(pt, opened, sizeof(pt)) != 0) return -17;

        /* негативы: подмена шифртекста (-6 тег) и replay (-5 окно) отвергаются */
        pkt[20] ^= 0x01;
        if (wg_tr_open(&kb, pkt, pkt_len_saved, opened, (int)sizeof(opened),
                       &out_len, &ctr) != -6) return -18;
        pkt[20] ^= 0x01;
        if (wg_tr_open(&kb, pkt, pkt_len_saved, opened, (int)sizeof(opened),
                       &out_len, &ctr) != -5) return -19;
    }

    gw_zeroize(send_a, 32); gw_zeroize(recv_a, 32);
    gw_zeroize(send_b, 32); gw_zeroize(recv_b, 32);
    gw_zeroize(&A, (int)sizeof(A)); gw_zeroize(&B, (int)sizeof(B));
    return 0;
}