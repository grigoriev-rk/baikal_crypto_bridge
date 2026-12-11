/* ГОСТ Р 34.10-2012 VKO — реализация (веха M2b-1).
 * Семантика сверяется бит-в-бит с bi-zone/ruwireguard-go (см. test_m2b1.c).
 * Freestanding C99: без libc и malloc.
 *
 * Соглашения: gfe хранит LE-лимбы значения < p; арифметика поля — метод
 * Монтгомери (CIOS), т.е. gfe_mul(u,v) = u*v*R^-1 mod p (R = 2^256).
 * В этом «f-алгебраическом» пространстве:
 *   M(x) = x*R — представление истинного значения x;
 *   f(M(x), M(y)) = M(x*y); тождество f — ONE_MONT (= R);
 *   f-возведение в степень k даёт M(z^k) — на этом построены inv и sqrt. */
#include "gost3410.h"
#include "streebog.h"

/* ---------- утилиты ---------- */

static void limbs_zero(uint32_t *d, int n) { for (int i = 0; i < n; i++) d[i] = 0; }

static int limbs_ge(const uint32_t *a, const uint32_t *b, int n) {
    for (int i = n - 1; i >= 0; i--) {
        if (a[i] > b[i]) return 1;
        if (a[i] < b[i]) return 0;
    }
    return 1; /* равно */
}

static int gfe_is_zero(const gfe *a) {
    for (int i = 0; i < G3410_LIMBS; i++) if (a->l[i]) return 0;
    return 1;
}

static int limbs_is_zero(const uint8_t *d, size_t n) {
    for (size_t i = 0; i < n; i++) if (d[i]) return 0;
    return 1;
}

/* big-endian байты -> LE-лимбы */
static void be_to_limbs(uint32_t *out, const uint8_t *be, size_t nbytes) {
    size_t nlimbs = nbytes / 4;
    for (size_t i = 0; i < nlimbs; i++) {
        const uint8_t *p = be + nbytes - 4 * (i + 1);
        out[i] = ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
                 ((uint32_t)p[2] << 8) | (uint32_t)p[3];
    }
}

/* LE-лимбы -> big-endian байты (nbytes кратно 4) */
static void limbs_to_be(uint8_t *be, const uint32_t *in, size_t nbytes) {
    size_t nlimbs = nbytes / 4;
    for (size_t i = 0; i < nlimbs; i++) {
        uint8_t *p = be + nbytes - 4 * (i + 1);
        p[0] = (uint8_t)(in[i] >> 24); p[1] = (uint8_t)(in[i] >> 16);
        p[2] = (uint8_t)(in[i] >> 8);  p[3] = (uint8_t)(in[i]);
    }
}

/* ---------- арифметика поля ---------- */

void gfe_add(gfe *r, const gfe *a, const gfe *b, const gcurve *c) {
    uint32_t carry = 0;
    for (int i = 0; i < G3410_LIMBS; i++) {
        uint64_t v = (uint64_t)a->l[i] + b->l[i] + carry;
        r->l[i] = (uint32_t)v;
        carry = (uint32_t)(v >> 32);
    }
    if (carry || limbs_ge(r->l, c->P.l, G3410_LIMBS)) {
        uint32_t borrow = 0;
        for (int i = 0; i < G3410_LIMBS; i++) {
            uint64_t v = (uint64_t)r->l[i] - c->P.l[i] - borrow;
            r->l[i] = (uint32_t)v;
            borrow = (uint32_t)((v >> 32) & 1);
        }
    }
}

void gfe_sub(gfe *r, const gfe *a, const gfe *b, const gcurve *c) {
    uint32_t borrow = 0;
    for (int i = 0; i < G3410_LIMBS; i++) {
        uint64_t v = (uint64_t)a->l[i] - b->l[i] - borrow;
        r->l[i] = (uint32_t)v;
        borrow = (uint32_t)((v >> 32) & 1);
    }
    if (borrow) {
        uint32_t carry = 0;
        for (int i = 0; i < G3410_LIMBS; i++) {
            uint64_t v = (uint64_t)r->l[i] + c->P.l[i] + carry;
            r->l[i] = (uint32_t)v;
            carry = (uint32_t)(v >> 32);
        }
    }
}

/* Монтгомери CIOS: r = a*b*R^-1 mod p */
void gfe_mul(gfe *r, const gfe *a, const gfe *b, const gcurve *c) {
    uint32_t t[G3410_LIMBS + 2];
    limbs_zero(t, G3410_LIMBS + 2);
    for (int i = 0; i < G3410_LIMBS; i++) {
        uint64_t C = 0;
        for (int j = 0; j < G3410_LIMBS; j++) {
            C += (uint64_t)a->l[j] * b->l[i] + t[j];
            t[j] = (uint32_t)C;
            C >>= 32;
        }
        C += t[G3410_LIMBS];
        t[G3410_LIMBS] = (uint32_t)C;
        t[G3410_LIMBS + 1] = (uint32_t)(C >> 32);

        uint32_t m = t[0] * G3410_N0;
        C = ((uint64_t)m * c->P.l[0] + t[0]) >> 32;
        for (int j = 1; j < G3410_LIMBS; j++) {
            C += (uint64_t)m * c->P.l[j] + t[j];
            t[j - 1] = (uint32_t)C;
            C >>= 32;
        }
        C += t[G3410_LIMBS];
        t[G3410_LIMBS - 1] = (uint32_t)C;
        t[G3410_LIMBS] = t[G3410_LIMBS + 1] + (uint32_t)(C >> 32);
    }
    if (t[G3410_LIMBS] || limbs_ge(t, c->P.l, G3410_LIMBS)) {
        uint32_t borrow = 0;
        for (int i = 0; i < G3410_LIMBS; i++) {
            uint64_t v = (uint64_t)t[i] - c->P.l[i] - borrow;
            r->l[i] = (uint32_t)v;
            borrow = (uint32_t)((v >> 32) & 1);
        }
    } else {
        for (int i = 0; i < G3410_LIMBS; i++) r->l[i] = t[i];
    }
}

/* a^(p-2) по Ферма; в f-пространстве даёт M(x^-1) (см. шапку файла) */
void gfe_inv(gfe *r, const gfe *a, const gcurve *c) {
    gfe e; /* e = P - 2 (plain) */
    uint32_t borrow = 0;
    for (int i = 0; i < G3410_LIMBS; i++) {
        uint32_t sub = (i == 0) ? 2u : 0u;
        uint64_t v = (uint64_t)c->P.l[i] - sub - borrow;
        e.l[i] = (uint32_t)v;
        borrow = (uint32_t)((v >> 32) & 1);
    }
    gfe res;
    for (int i = 0; i < G3410_LIMBS; i++) res.l[i] = G3410_ONE_MONT[i];
    for (int bit = 255; bit >= 0; bit--) {
        gfe_mul(&res, &res, &res, c);
        if ((e.l[bit >> 5] >> (bit & 31)) & 1u)
            gfe_mul(&res, &res, a, c);
    }
    *r = res;
}

void gfe_from_bytes_be(gfe *r, const uint8_t be[32], const gcurve *c) {
    gfe plain, r2;
    be_to_limbs(plain.l, be, 32);
    for (int i = 0; i < G3410_LIMBS; i++) r2.l[i] = G3410_R2[i];
    gfe_mul(r, &plain, &r2, c); /* M(x) = f(x, R^2) = x*R */
}

void gfe_to_bytes_be(uint8_t be[32], const gfe *a, const gcurve *c) {
    gfe one, t;
    limbs_zero(one.l, G3410_LIMBS);
    one.l[0] = 1;
    gfe_mul(&t, a, &one, c); /* f(a, 1) = a*R^-1 = истинное значение */
    limbs_to_be(be, t.l, 32);
}

/* ---------- точки (Якоби) ---------- */

void gpoint_set_inf(gpoint *r) {
    limbs_zero(r->X.l, G3410_LIMBS);
    limbs_zero(r->Y.l, G3410_LIMBS);
    limbs_zero(r->Z.l, G3410_LIMBS); /* Z == 0 — бесконечность */
}

void gpoint_double(gpoint *r, const gpoint *p, const gcurve *c) {
    if (gfe_is_zero(&p->Z)) { gpoint_set_inf(r); return; }
    /* локальные снимки: r может алиасить p (внутренние вызовы цикла скаляра) */
    gfe X = p->X, Y = p->Y, Z = p->Z;
    gfe A_, B_, C_, D_, E_, F_, t;
    gfe_mul(&A_, &Y, &Y, c);                                    /* A = Y^2 */
    gfe_mul(&B_, &X, &A_, c);
    gfe_add(&B_, &B_, &B_, c); gfe_add(&B_, &B_, &B_, c);       /* B = 4XA */
    gfe_mul(&C_, &A_, &A_, c);
    gfe_add(&C_, &C_, &C_, c); gfe_add(&C_, &C_, &C_, c);
    gfe_add(&C_, &C_, &C_, c);                                  /* C = 8A^2 */
    gfe_mul(&D_, &X, &X, c);
    gfe_add(&t, &D_, &D_, c); gfe_add(&D_, &t, &D_, c);         /* 3X^2 */
    gfe_mul(&E_, &Z, &Z, c);
    gfe_mul(&E_, &E_, &E_, c);                                  /* Z^4 */
    gfe_mul(&t, &c->A, &E_, c);
    gfe_add(&D_, &D_, &t, c);                                   /* D = 3X^2 + a*Z^4 */
    gfe_mul(&F_, &D_, &D_, c);
    gfe_add(&t, &B_, &B_, c);
    gfe_sub(&F_, &F_, &t, c);                                   /* X' = D^2 - 2B */
    gfe_sub(&t, &B_, &F_, c);
    gfe_mul(&r->Y, &D_, &t, c);
    gfe_sub(&r->Y, &r->Y, &C_, c);                              /* Y' = D(B - X') - C */
    gfe_add(&r->Z, &Y, &Y, c);
    gfe_mul(&r->Z, &r->Z, &Z, c);                               /* Z' = 2YZ */
    r->X = F_;
}

void gpoint_add(gpoint *r, const gpoint *a, const gpoint *b, const gcurve *c) {
    if (gfe_is_zero(&a->Z)) { *r = *b; return; }
    if (gfe_is_zero(&b->Z)) { *r = *a; return; }
    gfe z1z1, z2z2, u1, u2, s1, s2, h, rr, hh, hhh, v, t;
    gfe_mul(&z1z1, &a->Z, &a->Z, c);
    gfe_mul(&z2z2, &b->Z, &b->Z, c);
    gfe_mul(&u1, &a->X, &z2z2, c);
    gfe_mul(&u2, &b->X, &z1z1, c);
    gfe_mul(&s1, &a->Y, &b->Z, c); gfe_mul(&s1, &s1, &z2z2, c); /* Y1*Z2^3 */
    gfe_mul(&s2, &b->Y, &a->Z, c); gfe_mul(&s2, &s2, &z1z1, c); /* Y2*Z1^3 */
    gfe_sub(&h, &u2, &u1, c);
    gfe_sub(&rr, &s2, &s1, c);
    if (gfe_is_zero(&h)) {
        if (gfe_is_zero(&rr)) { gpoint_double(r, a, c); return; }
        gpoint_set_inf(r); return;
    }
    gfe_mul(&hh, &h, &h, c);
    gfe_mul(&hhh, &h, &hh, c);
    gfe_mul(&v, &u1, &hh, c);
    gfe_mul(&r->X, &rr, &rr, c);
    gfe_sub(&r->X, &r->X, &hhh, c);
    gfe_add(&t, &v, &v, c);
    gfe_sub(&r->X, &r->X, &t, c);                               /* X3 */
    gfe_sub(&t, &v, &r->X, c);
    gfe_mul(&r->Y, &rr, &t, c);
    gfe_mul(&t, &s1, &hhh, c);
    gfe_sub(&r->Y, &r->Y, &t, c);                               /* Y3 */
    gfe_mul(&r->Z, &a->Z, &b->Z, c);
    gfe_mul(&r->Z, &r->Z, &h, c);                               /* Z3 */
}

void gpoint_scalar_be(gpoint *r, const uint8_t *scalar_be, size_t len,
                      const gpoint *p, const gcurve *c) {
    gpoint acc, tmp;
    gpoint_set_inf(&acc);
    for (size_t i = 0; i < len; i++) {
        uint8_t byte = scalar_be[i];
        for (int bit = 7; bit >= 0; bit--) {
            gpoint_double(&acc, &acc, c);
            if ((byte >> bit) & 1u) {
                gpoint_add(&tmp, &acc, p, c);
                acc = tmp;
            }
        }
    }
    *r = acc;
}

int gpoint_affine(gfe *x, gfe *y, const gpoint *p, const gcurve *c) {
    if (gfe_is_zero(&p->Z)) return -1;
    gfe zinv, zinv2, zinv3;
    gfe_inv(&zinv, &p->Z, c);
    gfe_mul(&zinv2, &zinv, &zinv, c);
    gfe_mul(&zinv3, &zinv2, &zinv, c);
    gfe_mul(x, &p->X, &zinv2, c);
    gfe_mul(y, &p->Y, &zinv3, c);
    return 0;
}

/* ---------- wire-уровень ---------- */

int g3410_pubkey_from_private(const uint8_t prv_be[32], uint8_t pub33[33],
                              const gcurve *c) {
    if (limbs_is_zero(prv_be, 32)) return -1;
    gpoint G, T;
    for (int i = 0; i < G3410_LIMBS; i++) {
        G.X.l[i] = c->GX.l[i];
        G.Y.l[i] = c->GY.l[i];
        G.Z.l[i] = G3410_ONE_MONT[i];
    }
    gpoint_scalar_be(&T, prv_be, 32, &G, c);
    gfe x, y;
    if (gpoint_affine(&x, &y, &T, c) != 0) return -2;
    uint8_t xb[32], yb[32];
    gfe_to_bytes_be(xb, &x, c);
    gfe_to_bytes_be(yb, &y, c);
    pub33[0] = (uint8_t)(0x02u | (yb[31] & 1u));
    for (int i = 0; i < 32; i++) pub33[1 + i] = xb[i];
    return 0;
}

int g3410_unmarshal_compressed(const uint8_t pub33[33], gfe *x, gfe *y,
                               const gcurve *c) {
    if (pub33[0] != 0x02u && pub33[0] != 0x03u) return -1;
    uint32_t xplain[G3410_LIMBS];
    be_to_limbs(xplain, pub33 + 1, 32);
    if (limbs_ge(xplain, c->P.l, G3410_LIMBS)) return -1; /* x >= p */
    gfe rhs, yy;
    gfe_from_bytes_be(x, pub33 + 1, c);
    gfe_mul(&rhs, x, x, c);
    gfe_mul(&rhs, &rhs, x, c);                  /* x^3 */
    gfe_mul(&yy, &c->A, x, c);
    gfe_add(&rhs, &rhs, &yy, c);
    gfe_add(&rhs, &rhs, &c->B, c);              /* rhs = x^3 + a*x + b */
    for (int i = 0; i < G3410_LIMBS; i++) yy.l[i] = G3410_ONE_MONT[i];
    for (int bit = 255; bit >= 0; bit--) {      /* y = rhs^((p+1)/4) */
        gfe_mul(&yy, &yy, &yy, c);
        if ((G3410_SQRT_EXP[bit >> 5] >> (bit & 31)) & 1u)
            gfe_mul(&yy, &yy, &rhs, c);
    }
    gfe chk;
    gfe_mul(&chk, &yy, &yy, c);
    for (int i = 0; i < G3410_LIMBS; i++)
        if (chk.l[i] != rhs.l[i]) return -1;    /* нет квадратного корня */
    uint8_t yb[32];
    gfe_to_bytes_be(yb, &yy, c);
    if ((yb[31] & 1u) != (pub33[0] & 1u)) {     /* y = p - y */
        gfe zero, neg;
        limbs_zero(zero.l, G3410_LIMBS);
        gfe_sub(&neg, &zero, &yy, c);
        *y = neg;
    } else {
        *y = yy;
    }
    return 0;
}

int g3410_shared_secret(const uint8_t prv_be[32], const uint8_t pub33[33],
                        const uint8_t *ukm_be8, uint8_t out32[32],
                        const gcurve *c) {
    if (limbs_is_zero(prv_be, 32)) return -1;
    gfe qx, qy;
    if (g3410_unmarshal_compressed(pub33, &qx, &qy, c) != 0) return -2;
    gpoint Q;
    Q.X = qx; Q.Y = qy;
    for (int i = 0; i < G3410_LIMBS; i++) Q.Z.l[i] = G3410_ONE_MONT[i];

    gpoint T;                                   /* T = d * Pub */
    gpoint_scalar_be(&T, prv_be, 32, &Q, c);

    /* u = ukm * co (кофактор!). NewUKM эталона: значение = raw little-endian */
    uint32_t ul[4];
    if (ukm_be8 == NULL) {
        ul[0] = 1u; ul[1] = 0u;
    } else {
        ul[0] = ((uint32_t)ukm_be8[0]) | ((uint32_t)ukm_be8[1] << 8) |
                ((uint32_t)ukm_be8[2] << 16) | ((uint32_t)ukm_be8[3] << 24);
        ul[1] = ((uint32_t)ukm_be8[4]) | ((uint32_t)ukm_be8[5] << 8) |
                ((uint32_t)ukm_be8[6] << 16) | ((uint32_t)ukm_be8[7] << 24);
        if (ul[0] == 0u && ul[1] == 0u) return -3; /* ukm == 0 запрещён */
    }
    uint64_t carry = 0;
    for (int i = 0; i < 2; i++) {
        carry += (uint64_t)ul[i] * c->cofactor;
        ul[i] = (uint32_t)carry;
        carry >>= 32;
    }
    ul[2] = (uint32_t)carry;
    ul[3] = 0u;
    if (!(ul[0] == 1u && ul[1] == 0u && ul[2] == 0u)) { /* u != 1 */
        uint8_t ub[16];
        limbs_to_be(ub, ul, 16);
        gpoint T2;
        gpoint_scalar_be(&T2, ub, 16, &T, c);
        T = T2;
    }

    gfe x, y;
    if (gpoint_affine(&x, &y, &T, c) != 0) return -4;
    uint8_t xb[32], yb[32], raw[64];
    gfe_to_bytes_be(xb, &x, c);
    gfe_to_bytes_be(yb, &y, c);
    for (int i = 0; i < 32; i++) {              /* Raw = X_le || Y_le */
        raw[i] = xb[31 - i];
        raw[32 + i] = yb[31 - i];
    }
    streebog(32, raw, 64, out32);               /* KEK2012256 */
    return 0;
}


