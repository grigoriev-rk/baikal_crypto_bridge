/*
 * mgm.h — режим AEAD MGM по ГОСТ Р 34.13-2018 на блочном шифре «Кузнечик».
 *
 * Семантика сверена с bi-zone/ruwireguard-go (crypto/mgm): nonce 16 Б (старший бит 0),
 * тег 16 Б, умножение в GF(2^128) с R=0x87. Freestanding C99, без libc/malloc.
 */
#ifndef WG_MGM_H
#define WG_MGM_H

#include <stdint.h>
#include <stddef.h>
#include "kuznyechik.h"

#define MGM_NONCE_SIZE 16
#define MGM_TAG_SIZE   16

typedef struct {
    kuznyechik_ctx cipher;
} mgm_ctx;

void mgm_init(mgm_ctx *ctx, const uint8_t key[KUZ_KEY_SIZE]);

/*
 * Умножение в GF(2^128) с R=0x87 (№ 56: u64-лимбы вместо побайтового
 * бит-цикла). Публичен для теста эквивалентности tests/test_mgm_mul.c
 * (эталонная побайтовая версия wg_mul128_ref собирается только с
 * -DWG_MUL_REF_KEEP).
 */
void wg_mul128(uint8_t z[16], const uint8_t x[16], const uint8_t y[16]);

/*
 * Гаммирование транспортной части: C_i = P_i ^ E_K(Y_i), Y_1 = E_K(0||ICN),
 * incr_r правой половины на каждый блок. icn — копия nonce (МСБ сброшен).
 */
void mgm_crypt(const mgm_ctx *ctx, uint8_t *out, const uint8_t *in, size_t len,
               uint8_t icn[MGM_NONCE_SIZE]);

/*
 * Имитовставка: tag = MSB_128(E_K(sum)), sum = ⊕ H_i⊗(A_i||C_i) ⊕ H_*⊗(lenA||lenC),
 * Z_1 = E_K(1||ICN), incr_l левой половины. icn модифицируется (МСБ установлен).
 */
void mgm_auth(const mgm_ctx *ctx, uint8_t tag[MGM_TAG_SIZE],
              const uint8_t *ct, size_t ct_len,
              const uint8_t *ad, size_t ad_len,
              uint8_t icn[MGM_NONCE_SIZE]);

/* Шифрование+тег: dst = ct||tag, размер dst = pt_len + 16. */
void mgm_seal(const mgm_ctx *ctx, uint8_t *dst,
              const uint8_t nonce[MGM_NONCE_SIZE],
              const uint8_t *pt, size_t pt_len,
              const uint8_t *ad, size_t ad_len);

/* Расшифрование+проверка тега: dst размером ct_len-16. Возврат 0 при успехе, -1 при отказе. */
int mgm_open(const mgm_ctx *ctx, uint8_t *dst,
             const uint8_t nonce[MGM_NONCE_SIZE],
             const uint8_t *ct, size_t ct_len,
             const uint8_t *ad, size_t ad_len);

#endif /* WG_MGM_H */
