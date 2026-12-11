/* ГОСТ Р 34.10-2012 — VKO (согласование ключей) на кривой
 * id-tc26-gost-3410-2012-256-paramSetA. Семантика сверяется бит-в-бит
 * с эталоном bi-zone/ruwireguard-go (crypto/gost/gost3410) — веха M2b-1,
 * см. tests/test_m2b1.c и docs/gost_wireguard_research.md.
 *
 * Форматы (как в device/noise_ecdh.go эталона):
 *   приватный ключ  — 32 байта, интерпретация big-endian (wire = BE-скаляр);
 *   публичный ключ  — 33 байта, ANSI X9.62 compressed: 0x02|0x03 + X_be;
 *   общий секрет    — Streebog256( X_le || Y_le ) точки (ukm*co)*d*Pub.
 *
 * Freestanding C99: без libc и malloc (кроме stdint/stddef). */
#ifndef GOST3410_H
#define GOST3410_H

#include <stdint.h>
#include <stddef.h>

#define G3410_LIMBS 8               /* 256 бит = 8 x u32 */
#define G3410_SCALAR_SIZE 32
#define G3410_PUB_COMPRESSED 33     /* 0x02|0x03 + X_be(32) */

/* элемент поля Fp: LE-лимбы; в функциях поля значения в домене Монтгомери,
 * если явно не оговорено иное */
typedef struct { uint32_t l[G3410_LIMBS]; } gfe;

/* точка в координатах Якоби; Z == 0 — бесконечность */
typedef struct { gfe X, Y, Z; } gpoint;

typedef struct {
    gfe P, Q;          /* характеристика поля, порядок подгруппы (plain) */
    gfe A, B;          /* коэффициенты Вейерштрасса (Montgomery) */
    gfe GX, GY;        /* базовая точка (Montgomery) */
    uint32_t cofactor; /* co (у paramSetA = 4; участвует в KEK: u = ukm*co) */
} gcurve;

extern const gcurve G3410_PARAMSET_A;
extern const uint32_t G3410_P[G3410_LIMBS];        /* plain */
extern const uint32_t G3410_Q[G3410_LIMBS];        /* plain */
extern const uint32_t G3410_R2[G3410_LIMBS];       /* R^2 mod p */
extern const uint32_t G3410_ONE_MONT[G3410_LIMBS]; /* R mod p (= mont(1)) */
extern const uint32_t G3410_SQRT_EXP[G3410_LIMBS]; /* (p+1)/4, plain */
extern const uint32_t G3410_N0;                    /* -p^-1 mod 2^32 */

/* --- арифметика поля (вход/выход в Montgomery-домене) --- */
void gfe_add(gfe *r, const gfe *a, const gfe *b, const gcurve *c);
void gfe_sub(gfe *r, const gfe *a, const gfe *b, const gcurve *c);
void gfe_mul(gfe *r, const gfe *a, const gfe *b, const gcurve *c);   /* CIOS */
void gfe_inv(gfe *r, const gfe *a, const gcurve *c);                 /* Ферма a^(p-2) */
void gfe_from_bytes_be(gfe *r, const uint8_t be[32], const gcurve *c); /* -> Montgomery */
void gfe_to_bytes_be(uint8_t be[32], const gfe *a, const gcurve *c);   /* из Montgomery */

/* --- точки (вход/выход в Montgomery-домене) --- */
void gpoint_set_inf(gpoint *r);
void gpoint_double(gpoint *r, const gpoint *p, const gcurve *c);
void gpoint_add(gpoint *r, const gpoint *a, const gpoint *b, const gcurve *c);
/* скалярное умножение double-and-add, scalar_be — big-endian байты */
void gpoint_scalar_be(gpoint *r, const uint8_t *scalar_be, size_t len,
                      const gpoint *p, const gcurve *c);
/* перевод в аффинные; 0 — ok, -1 — бесконечность */
int gpoint_affine(gfe *x, gfe *y, const gpoint *p, const gcurve *c);

/* --- wire-уровень (эквиваленты device/noise_ecdh.go) --- */
/* PublicKey(): ScalarBaseMult + MarshalCompressed; 0 — ok */
int g3410_pubkey_from_private(const uint8_t prv_be[32], uint8_t pub33[33],
                              const gcurve *c);
/* UnmarshalCompressed: разбор 33 байт с восстановлением y (корень по p≡3 mod 4)
 * и проверкой на кривой; 0 — ok, -1 — неверный формат/точка не на кривой */
int g3410_unmarshal_compressed(const uint8_t pub33[33], gfe *x, gfe *y,
                               const gcurve *c);
/* KEK2012256 из эталона (ukm_be8 == NULL => ukm = 1, случай WG-хендшейка):
 * T = d*Pub; T = (ukm*co)*T; out = Streebog256( X_le || Y_le ). 0 — ok */
int g3410_shared_secret(const uint8_t prv_be[32], const uint8_t pub33[33],
                        const uint8_t *ukm_be8, uint8_t out32[32],
                        const gcurve *c);

#endif /* GOST3410_H */
