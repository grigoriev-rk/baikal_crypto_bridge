/**
 * @file keypair.c
 * @brief Ключевая пара МК: генерация (entropy->Стрибог->скаляр), pub,
 *        единый рекорд слотов, отпечаток. См. keypair.h (№ 70/71).
 */
#include "keypair.h"
#include "gost3410.h"
#include "streebog.h"

/* --- генерация -------------------------------------------------------- */

int gw_keypair_generate(void (*entropy32)(uint8_t out[32]), gw_keypair_t *kp)
{
    if (!entropy32 || !kp)
        return -1;
    kp->have = 0;
    for (int attempt = 0; attempt < 4; attempt++) {
        uint8_t seed[32];
        uint8_t hash[32];
        int zero = 1;

        entropy32(seed);
        streebog(32, seed, 32, hash);   /* скаляр = Стрибог(энтропия) */
        for (int i = 0; i < 32; i++) {
            kp->prv_be[i] = hash[i];
            if (hash[i])
                zero = 0;
        }
        if (zero)
            continue;                    /* скаляр 0 => точка на бесконечности */
        if (g3410_pubkey_from_private(kp->prv_be, kp->pub33,
                                      &G3410_PARAMSET_A) != 0)
            continue;                    /* не должно случиться */
        kp->have = 1;
        return 0;
    }
    return -1;
}

/* --- блок 65 Б -------------------------------------------------------- */

/* Блок: [pub33 33 Б][prv 32 Б] — pub ПЕРВЫМ: blob[0] всегда 0x02|0x03
 * (compressed prefix), что даёт надёжное различение с легаси-рекордом
 * (чистый pb GatewayConfig начинается с 0x08). */
void gwkp_pack(const gw_keypair_t *kp, uint8_t blob[GWKP_BLOB_LEN])
{
    for (int i = 0; i < GWKP_PUB_LEN; i++)
        blob[i] = kp->pub33[i];
    for (int i = 0; i < GWKP_PRV_LEN; i++)
        blob[GWKP_PUB_LEN + i] = kp->prv_be[i];
}

int gwkp_parse(const uint8_t blob[GWKP_BLOB_LEN], gw_keypair_t *kp)
{
    uint8_t chk[GWKP_PUB_LEN];

    for (int i = 0; i < GWKP_PUB_LEN; i++)
        kp->pub33[i] = blob[i];
    for (int i = 0; i < GWKP_PRV_LEN; i++)
        kp->prv_be[i] = blob[GWKP_PUB_LEN + i];
    /* проверка соответствия pub(prv) — защита от порчи одного из полей */
    if (g3410_pubkey_from_private(kp->prv_be, chk, &G3410_PARAMSET_A) != 0)
        return -1;
    for (int i = 0; i < GWKP_PUB_LEN; i++)
        if (chk[i] != kp->pub33[i])
            return -1;
    return 0;
}

/* --- единый рекорд слотов --------------------------------------------- */

int gwkp_record_build(const gw_keypair_t *kp, const uint8_t *pb, size_t pb_len,
                      uint8_t *out, size_t cap, size_t *out_len)
{
    size_t off = 0;

    if (!pb || pb_len == 0)
        return -1;
    if (kp && kp->have) {
        if (cap < GWKP_BLOB_LEN)
            return -1;
        gwkp_pack(kp, out);
        off = GWKP_BLOB_LEN;
    }
    if (cap - off < pb_len)
        return -1;
    for (size_t i = 0; i < pb_len; i++)
        out[off + i] = pb[i];
    *out_len = off + pb_len;
    return 0;
}

int gwkp_record_parse(const uint8_t *blob, size_t len, gw_keypair_t *kp,
                      const uint8_t **pb, size_t *pb_len)
{
    size_t off = 0;

    if (!blob || len == 0)
        return -1;
    /* Различение форматов по первому байту (см. keypair.h): compressed pub
     * всегда 0x02|0x03, GatewayConfig всегда 0x08 (varint tag поля version).
     * Порченый префикс ловится CRC32 рекорда; сюда попадаем только при
     * коллизии CRC (2^-32) — тогда рекорд честно трактуется как легаси. */
    if (kp && (blob[0] == 0x02u || blob[0] == 0x03u)) {
        if (len < GWKP_BLOB_LEN)
            return -1;
        kp->have = (gwkp_parse(blob, kp) == 0) ? 1u : 0u;
        off = GWKP_BLOB_LEN;
    }
    if (off >= len)
        return -1;                       /* pb отсутствует */
    if (pb)
        *pb = blob + off;
    if (pb_len)
        *pb_len = len - off;
    return 0;
}

/* --- отпечаток -------------------------------------------------------- */

void gwkp_fingerprint(const gw_keypair_t *kp, uint8_t out8[8])
{
    uint8_t d[32];

    streebog(32, kp->pub33, GWKP_PUB_LEN, d);
    for (int i = 0; i < 8; i++)
        out8[i] = d[i];
}
