/* wg_transport.h — транспортный пакет WireGuard типа 4 (transport data).
 * Норматив: bi-zone/ruwireguard-go device/send.go (RoutineEncryption),
 * device/receive.go (RoutineDecryption):
 *   header (16 Б): Type=4 u32 LE | ReceiverIndex u32 LE | Counter u64 LE;
 *   nonce  (16 Б): zeros[0:8] || Counter u64 LE [8:16]  (AEADNonceSize=16);
 *   AAD    (12 Б): Type u32 LE || SenderLocalIndex u32 LE || RecvLocalIndex u32 LE;
 *   payload: открытый текст, дополненный нулями до кратности 16, + тег MGM 16 Б.
 * Freestanding C99. */
#ifndef WG_TRANSPORT_H
#define WG_TRANSPORT_H

#include <stdint.h>
#include <stddef.h>
#include "wg_replay.h"
#include "mgm.h"

#define WG_TR_HEADER_SIZE 16
#define WG_TR_OVERHEAD    (WG_TR_HEADER_SIZE + MGM_TAG_SIZE)

typedef struct {
    uint8_t  send_key[32];
    uint8_t  recv_key[32];
    uint32_t local_index;    /* наш индекс этой пары ключей */
    uint32_t remote_index;   /* индекс пира (его local_index) */
    uint64_t send_counter;
    wg_replay_ctx replay;
    /* № 56: кэш контекстов MGM (развёртка ключа Кузнечика 2×160 Б на пару).
     * Прежде mgm_init вызывался в КАЖДЫЙ seal/open — развёртка ключа на
     * датаграмму (bottleneck № 48). Инициализируется один раз в
     * wg_tr_keypair_init; ключи пары после этого не меняются до rekey. */
    mgm_ctx  send_mgm;
    mgm_ctx  recv_mgm;
    int      valid;
} wg_keypair;

/* Заполнение пары ключей (после derive_keys). Обнуляет счётчик и окно. */
void wg_tr_keypair_init(wg_keypair *kp,
                        const uint8_t send_key[32], const uint8_t recv_key[32],
                        uint32_t local_index, uint32_t remote_index);

/* Шифрование: out = header(16) || MGM(ct||tag).
 * pt дополняется нулями до кратности 16 (как в эталоне).
 * 0 — ok; -1 — ключ недействителен; -2 — мал выходной буфер. */
int wg_tr_seal(wg_keypair *kp, const uint8_t *pt, size_t pt_len,
               uint8_t *out, size_t out_cap, size_t *out_len);

/* Расшифрование: проверяет тип/получателя/тег, затем окно anti-replay
 * (фильтр обновляется только для аутентифицированных пакетов).
 * out получает открытый текст С дополнением (как в эталоне).
 * 0 — ok; -1 — ключ; -2 — буфер; -3 — тип; -4 — получатель;
 * -5 — replay; -6 — тег/MGM. */
int wg_tr_open(wg_keypair *kp, const uint8_t *pkt, size_t pkt_len,
               uint8_t *out, size_t out_cap, size_t *out_len,
               uint64_t *counter_out);

#endif /* WG_TRANSPORT_H */
