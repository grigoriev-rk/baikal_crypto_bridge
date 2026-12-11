#ifndef WG_KUZNYECHIK_LS_H
#define WG_KUZNYECHIK_LS_H

#include <stdint.h>
#include "kuznyechik.h"

/* LS-таблицы. FT (64 КБ) — раунд шифрования (полностью табличный).
 * LIN (64 КБ) — линейная часть раунда расшифрования (только при
 * KUZ_LS_WITH_DECRYPT; S_inv остаётся побайтовой — см. шапку .c).
 * Для MGM/WG-тракта достаточно FT. На BE-U1000 размещать в TCM. */
#if !defined(KUZ_LS_TCMA)
extern uint64_t KUZ_FT_H[16][256];
extern uint64_t KUZ_FT_L[16][256];
#ifdef KUZ_LS_WITH_DECRYPT
extern uint64_t KUZ_LIN_H[16][256];
extern uint64_t KUZ_LIN_L[16][256];
#endif
#endif /* !KUZ_LS_TCMA */

/* Идемпотентная генерация таблиц (вызвать один раз при старте). */
void kuznyechik_tables_init(void);
int  kuznyechik_tables_ready(void);

/* Блочная операция шифрования, эквивалентная kuznyechik_encrypt_block (test_m5). */
void kuznyechik_encrypt_block_ls(const kuznyechik_ctx *ctx,
                                 uint8_t dst[KUZ_BLOCK_SIZE],
                                 const uint8_t src[KUZ_BLOCK_SIZE]);

#ifdef KUZ_LS_WITH_DECRYPT
/* Эквивалент kuznyechik_decrypt_block. */
void kuznyechik_decrypt_block_ls(const kuznyechik_ctx *ctx,
                                 uint8_t dst[KUZ_BLOCK_SIZE],
                                 const uint8_t src[KUZ_BLOCK_SIZE]);
#endif

#endif /* WG_KUZNYECHIK_LS_H */
