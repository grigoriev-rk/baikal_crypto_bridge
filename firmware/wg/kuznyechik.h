/*
 * kuznyechik.h — блочный шифр «Кузнечик» (ГОСТ Р 34.12-2015 / ГОСТ 34.12-2018).
 *
 * M1 вехи Этапа 3 (см. docs/gost_wireguard_research.md). Реализация freestanding C99:
 * без libc, без динамической памяти — пригодна и для ПК (тесты), и для Core 1 BE-U1000.
 * Эталон сверен: bi-zone/ruwireguard-go (crypto/gost/gost3412128 + crypto/gosthopper),
 * тест-векторы — приложение А ГОСТ Р 34.12-2015.
 */
#ifndef WG_KUZNYECHIK_H
#define WG_KUZNYECHIK_H

#include <stdint.h>
#include <stddef.h>

#define KUZ_KEY_SIZE   32   /* 256 бит */
#define KUZ_BLOCK_SIZE 16   /* 128 бит */
#define KUZ_ROUNDS     10

typedef struct {
    uint8_t ks[KUZ_ROUNDS][KUZ_BLOCK_SIZE]; /* раундовые ключи K_1..K_10 */
} kuznyechik_ctx;

/* Развертка ключа (Feistel, C_i = L(i)). */
void kuznyechik_init(kuznyechik_ctx *ctx, const uint8_t key[KUZ_KEY_SIZE]);

/* Зашифрование одного блока: X_{i+1} = L(S(X_i ^ K_i)), i=0..8; C = X_9 ^ K_9. */
void kuznyechik_encrypt_block(const kuznyechik_ctx *ctx,
                              uint8_t dst[KUZ_BLOCK_SIZE],
                              const uint8_t src[KUZ_BLOCK_SIZE]);

/* Расшифрование одного блока (обратный обход раундов). */
void kuznyechik_decrypt_block(const kuznyechik_ctx *ctx,
                              uint8_t dst[KUZ_BLOCK_SIZE],
                              const uint8_t src[KUZ_BLOCK_SIZE]);

/* --- Публичные хелперы для LS-таблиц (kuznyechik_ls.c) --- */
uint8_t kuz_s_byte(uint8_t v);          /* нелинейность S одного байта */
uint8_t kuz_s_inv_byte(uint8_t v);      /* обратная S */
void kuz_l_public(uint8_t b[16]);       /* линейное преобразование L */
void kuz_l_inv_public(uint8_t b[16]);   /* обратное L */

#endif /* WG_KUZNYECHIK_H */
