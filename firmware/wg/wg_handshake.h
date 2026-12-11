/* wg_handshake.h — стейт-машина хендшейка Noise IKpsk2-GOST (RU WireGuard).
 * Норматив: bi-zone/ruwireguard-go device/noise_protocol.go (веха M2b-2).
 * Реализована роль ИНИЦИАТОРА: CreateMessageInitiation →
 * ConsumeMessageResponse → BeginSymmetricSession (derive send/recv keys).
 *
 * Форматы сообщений (little-endian, как в эталоне):
 *   Initiation (182 Б): Type=1 u32 | Sender u32 | EphPub[33] |
 *                       StaticEnc[49] (= pub33 + тег MGM 16) |
 *                       TimestampEnc[28] (= TAI64N 12 + тег 16) |
 *                       MAC1[32] | MAC2[32]
 *   Response  (125 Б):  Type=2 u32 | Sender u32 | Receiver u32 | EphPub[33] |
 *                       EmptyTag[16] | MAC1[32] | MAC2[32]
 *
 * Примитивы (все сверены ранее: M1/M2a/M2b-1):
 *   hash    = Streebog256;  MAC = HMAC-Streebog256;
 *   KDF1/2/3 = KDFTree(key, LABEL_n, seed, 32n);
 *   AEAD    = Кузнечик-MGM, nonce = ZeroNonce (16 нулей), AAD = hash;
 *   ECDH    = VKO 34.10-2012 (ukm=1, кофактор учитывается внутри g3410).
 *
 * Freestanding C99: без libc и malloc. Источник времени ВНЕШНИЙ:
 * timestamp[12] (TAI64N) передаётся параметром (в прошивке — uptime/СШ). */
#ifndef WG_HANDSHAKE_H
#define WG_HANDSHAKE_H

#include <stdint.h>
#include <stddef.h>

#define WG_HS_MSG_INIT_SIZE   182
#define WG_HS_MSG_RESP_SIZE   125
#define WG_HS_PUB_SIZE        33
#define WG_HS_SCALAR_SIZE     32
#define WG_HS_KEY_SIZE        32
#define WG_HS_TAG_SIZE        16
#define WG_HS_TIMESTAMP_SIZE  12
#define WG_HS_INDEX_INITIATOR 1
#define WG_HS_INDEX_RESPONDER 2

/* состояния */
#define WG_HS_IDLE                 0
#define WG_HS_INIT_CREATED         1
#define WG_HS_RESPONSE_CONSUMED    2
#define WG_HS_INITIATION_CONSUMED  3   /* роль ответчика: принято Initiation */
#define WG_HS_RESPONSE_CREATED     4   /* роль ответчика: создан Response */

typedef struct {
    /* статические ключи пира */
    uint8_t own_static_prv[WG_HS_SCALAR_SIZE];   /* BE wire-формат */
    uint8_t own_static_pub[WG_HS_PUB_SIZE];      /* compressed */
    uint8_t remote_static_pub[WG_HS_PUB_SIZE];
    uint8_t psk[WG_HS_KEY_SIZE];                 /* нулевой = нет PSK */
    uint8_t precomputed_ss[WG_HS_KEY_SIZE];      /* ss(own static, remote static) */
    uint8_t mac1_key[WG_HS_KEY_SIZE];            /* проверка входящих: St256(label||own_pub) */
    uint8_t mac1_key_remote[WG_HS_KEY_SIZE];     /* построение исходящих: St256(label||remote_pub) */
    /* живое состояние хендшейка */
    uint8_t hash[WG_HS_KEY_SIZE];
    uint8_t chain_key[WG_HS_KEY_SIZE];
    uint8_t local_eph_prv[WG_HS_SCALAR_SIZE];
    uint8_t remote_eph_pub[WG_HS_PUB_SIZE];
    uint32_t local_index;
    uint32_t remote_index;
    int state;
    /* последний отправленный initiation (для повторов/отладки) */
    uint8_t last_init[WG_HS_MSG_INIT_SIZE];
} wg_hs_ctx;

/* Инициализация: ключи и предвычисления. psk32 == NULL — нулевой PSK.
 * own_static_pub вычисляется из own_static_prv. 0 — ok. */
int wg_hs_init(wg_hs_ctx *ctx,
               const uint8_t own_static_prv[WG_HS_SCALAR_SIZE],
               const uint8_t remote_static_pub[WG_HS_PUB_SIZE],
               const uint8_t *psk32);

/* Установка эфемерного приватного ключа (BE wire) — вызывается ДО
 * wg_hs_create_initiation; энтропия — внешняя зависимость прошивки. */
void wg_hs_set_ephemeral(wg_hs_ctx *ctx, const uint8_t eph_prv[32]);

/* Шаг 1: CreateMessageInitiation. sender_index — произвольный u32,
 * timestamp12 — TAI64N от внешнего источника времени.
 * out — 182 байта (может совпадать с ctx->last_init). 0 — ok. */
int wg_hs_create_initiation(wg_hs_ctx *ctx, uint32_t sender_index,
                            const uint8_t timestamp12[WG_HS_TIMESTAMP_SIZE],
                            uint8_t out[WG_HS_MSG_INIT_SIZE]);

/* Шаг 2: ConsumeMessageResponse. Проверяет MAC1, тег Empty, обновляет
 * hash/chain_key/remote_index. 0 — ok, -1 — ошибка формата/MAC/тега. */
int wg_hs_consume_response(wg_hs_ctx *ctx,
                           const uint8_t msg[WG_HS_MSG_RESP_SIZE]);

/* Шаг 3: BeginSymmetricSession — send/recv ключи транспорта.
 * Роль определяется состоянием: RESPONSE_CONSUMED — инициатор
 * (send=prk[0:32]), RESPONSE_CREATED — ответчик (send=prk[32:64]).
 * После вызова handshake-состояние зануляется (как Clear() в эталоне).
 * 0 — ok, -1 — неверное состояние. */
int wg_hs_derive_keys(wg_hs_ctx *ctx,
                      uint8_t send_key[WG_HS_KEY_SIZE],
                      uint8_t recv_key[WG_HS_KEY_SIZE]);

/* ==== РОЛЬ ОТВЕТЧИКА (норматив: noise_protocol.go, ConsumeMessageInitiation
 * / CreateMessageResponse; сверено с diffgen_wghs — веха M2c) ==== */

/* Приём Initiation (роль B): проверяет MAC1 (ключ по СВОЕМУ публичному),
 * открывает Static (сверка с remote_static_pub) и Timestamp.
 * ts_out[12] — метка времени инициатора (анти-replay пиров — на вызывающем).
 * 0 — ok; -1 — состояние; -2 — тип/MAC1; -3 — Static/тег;
 * -4 — Static != ожидаемый пир; -5 — Timestamp/тег. */
int wg_hs_consume_initiation(wg_hs_ctx *ctx,
                             const uint8_t msg[WG_HS_MSG_INIT_SIZE],
                             uint8_t ts_out[WG_HS_TIMESTAMP_SIZE]);

/* Создание Response (роль B): требует wg_hs_set_ephemeral(ephB) заранее.
 * sender_index — наш новый local_index. 0 — ok; -1 — состояние; -2 — VKO. */
int wg_hs_create_response(wg_hs_ctx *ctx, uint32_t sender_index,
                          uint8_t out[WG_HS_MSG_RESP_SIZE]);

#endif /* WG_HANDSHAKE_H */
