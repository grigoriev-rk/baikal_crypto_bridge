/* Стрибог (ГОСТ Р 34.11-2012) — хэш 256/512, HMAC-Streebog, KDFTree.
 * Реализация сверяется с эталоном ruwireguard-go (gogost/gost34112012)
 * на векторах ТК26 — см. tests/test_m2a.c.
 * Freestanding C99: без libc и malloc. Часть вехи M2a. */
#ifndef STREEBOG_H
#define STREEBOG_H

#include <stdint.h>
#include <stddef.h>

#define SBOG_BLOCK_SIZE 64

typedef struct {
    uint32_t size;              /* 32 или 64 */
    uint64_t n;                 /* длина обработанных данных в битах */
    uint8_t  h[SBOG_BLOCK_SIZE];   /* промежуточное значение */
    uint8_t  chk[SBOG_BLOCK_SIZE]; /* сумма блоков mod 2^512 */
    uint8_t  buf[SBOG_BLOCK_SIZE]; /* буфер неполного блока */
    size_t   buflen;
} streebog_ctx;

void streebog_init(streebog_ctx *c, uint32_t size /* 32 или 64 */);
void streebog_update(streebog_ctx *c, const uint8_t *data, size_t len);
/* out: 32 или 64 байта; state не изменяется (как Sum в эталоне) */
void streebog_final(const streebog_ctx *c, uint8_t *out);
/* разовая свёртка */
void streebog(uint32_t size, const uint8_t *data, size_t len, uint8_t *out);

/* HMAC-Streebog: key/keylen произвольные (< blocksize — нулевым дополнением),
 * mac: 32 (hash256) или 64 (hash512) байта */
void hmac_streebog(uint32_t mac_size, const uint8_t *key, size_t keylen,
                   const uint8_t *data, size_t len, uint8_t *mac);

/* KDF_TREE_GOSTR3411_2012_256, r = 1 (RFC 7836 §4.5) — как kdf.KDFTree BI.ZONE.
 * Возвращает length байт (length % 32 == 0, length <= 32*255) в out.
 * Состав каждой итерации i: HMAC-Streebog256(i || label || 0x00 || seed || L_be16). */
int kdf_tree_256(const uint8_t *secret, size_t secret_len,
                 const uint8_t *label, size_t label_len,
                 const uint8_t *seed, size_t seed_len,
                 uint8_t *out, size_t length);

#endif /* STREEBOG_H */
