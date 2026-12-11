/* Стрибог (ГОСТ Р 34.11-2012) — реализация по эталону gogost/gost34112012
 * (используется в ruwireguard-go). Константы — streebog_consts.c (автогенерация). */
#include "streebog.h"

extern const uint8_t SBOG_PI[256];
extern const uint8_t SBOG_TAU[64];
extern const uint8_t SBOG_C[12][64];
extern const uint64_t SBOG_A[64];

static void xor64(uint8_t *dst, const uint8_t *a, const uint8_t *b) {
    for (int i = 0; i < 64; i++) dst[i] = a[i] ^ b[i];
}

static void add_mod512(uint8_t *dst, const uint8_t *a, const uint8_t *b) {
    unsigned carry = 0;
    for (int i = 0; i < 64; i++) {
        unsigned s = (unsigned)a[i] + b[i] + carry;
        dst[i] = (uint8_t)(s & 0xFF);
        carry = s >> 8;
    }
}

/* подстановка ps: r[tau[i]] = pi[data[i]] */
static void ps(uint8_t *dst, const uint8_t *data) {
    for (int i = 0; i < 64; i++) dst[SBOG_TAU[i]] = SBOG_PI[data[i]];
}

/* L-преобразование: 8 слов по 64 бита (LE), линейная комбинация A[j] по битам MSB→LSB */
static void l(uint8_t *dst, const uint8_t *data) {
    for (int i = 0; i < 8; i++) {
        uint64_t val = 0, res = 0;
        for (int b = 7; b >= 0; b--) val = (val << 8) | data[i * 8 + b];
        for (int j = 0; j < 64; j++) {
            if (val & 0x8000000000000000ULL) res ^= SBOG_A[j];
            val <<= 1;
        }
        for (int b = 0; b < 8; b++) { dst[i * 8 + b] = (uint8_t)(res & 0xFF); res >>= 8; }  /* LE-запись */
    }
}

/* ps + l с промежуточным буфером (ps нельзя in-place: τ-перестановка затирает вход) */
static void sl(uint8_t *dst, const uint8_t *src) {
    uint8_t tmp[64];
    ps(tmp, src);
    l(dst, tmp);
}

/* раундовая функция шифрования E(k, m): 12 раундов с константами C */
static void e_block(uint8_t *out, const uint8_t *k, const uint8_t *msg) {
    uint8_t kk[64], mm[64], t[64];
    for (int i = 0; i < 64; i++) { kk[i] = k[i]; mm[i] = msg[i]; }
    for (int i = 0; i < 12; i++) {
        for (int j = 0; j < 64; j++) t[j] = kk[j] ^ mm[j];
        sl(mm, t);
        for (int j = 0; j < 64; j++) t[j] = kk[j] ^ SBOG_C[i][j];
        sl(kk, t);
    }
    for (int i = 0; i < 64; i++) out[i] = kk[i] ^ mm[i];
}

/* g(n, h, m) = E(ps(h xor n), m) xor h xor m */
static void g_func(uint8_t *out, uint64_t n, const uint8_t *h, const uint8_t *data) {
    uint8_t ns[8], r[64], t[64], e_out[64];
    for (int i = 0; i < 8; i++) { ns[i] = (uint8_t)(n & 0xFF); n >>= 8; }   /* LE */
    for (int i = 0; i < 8; i++) r[i] = h[i] ^ ns[i];
    for (int i = 8; i < 64; i++) r[i] = h[i];
    sl(t, r);               /* t = l(ps(r)) — начальная трансформация ключа */
    e_block(e_out, t, data);
    xor64(r, e_out, h);
    xor64(out, r, data);
}

static void compress(streebog_ctx *c, const uint8_t *block) {
    uint8_t h_new[64];
    g_func(h_new, c->n, c->h, block);
    add_mod512(c->chk, c->chk, block);
    for (int i = 0; i < 64; i++) c->h[i] = h_new[i];
    c->n += SBOG_BLOCK_SIZE * 8;
}

void streebog_init(streebog_ctx *c, uint32_t size) {
    for (int i = 0; i < 64; i++) { c->h[i] = (size == 32) ? 0x01 : 0x00; c->chk[i] = 0; c->buf[i] = 0; }
    c->n = 0;
    c->buflen = 0;
    c->size = size;
}

void streebog_update(streebog_ctx *c, const uint8_t *data, size_t len) {
    while (len > 0) {
        size_t take = SBOG_BLOCK_SIZE - c->buflen;
        if (take > len) take = len;
        for (size_t i = 0; i < take; i++) c->buf[c->buflen + i] = data[i];
        c->buflen += take; data += take; len -= take;
        if (c->buflen == SBOG_BLOCK_SIZE) {
            compress(c, c->buf);
            c->buflen = 0;
        }
    }
}
void streebog_final(const streebog_ctx *c_in, uint8_t *out) {
    streebog_ctx c = *c_in;  /* Ñ€Ð°Ð±Ð¾Ñ‚Ð°ÐµÐ¼ Ñ ÐºÐ¾Ð¿Ð¸ÐµÐ¹ â€” Sum Ð½Ðµ Ð¼ÐµÐ½ÑÐµÑ‚ state */
    uint8_t pad[64], cnt[64], h2[64], t[64];
    for (int i = 0; i < 64; i++) pad[i] = 0;
    for (size_t i = 0; i < c.buflen; i++) pad[i] = c.buf[i];
    pad[c.buflen] = 0x01;
    g_func(h2, c.n, c.h, pad);
    uint64_t bits = c.n + (uint64_t)c.buflen * 8;
    for (int i = 0; i < 64; i++) cnt[i] = 0;
    for (int i = 0; i < 8; i++) { cnt[i] = (uint8_t)(bits & 0xFF); bits >>= 8; } /* LE + нули (как h.tmp эталона) */
    g_func(h2, 0, h2, cnt);
    add_mod512(t, c.chk, pad);
    g_func(h2, 0, h2, t);
    if (c.size == 32) {
        for (int i = 0; i < 32; i++) out[i] = h2[32 + i];
    } else {
        for (int i = 0; i < 64; i++) out[i] = h2[i];
    }
}

void streebog(uint32_t size, const uint8_t *data, size_t len, uint8_t *out) {
    streebog_ctx c;
    streebog_init(&c, size);
    streebog_update(&c, data, len);
    streebog_final(&c, out);
}

/* ---------------- HMAC ---------------- */

void hmac_streebog(uint32_t mac_size, const uint8_t *key, size_t keylen,
                   const uint8_t *data, size_t len, uint8_t *mac) {
    uint8_t kblock[SBOG_BLOCK_SIZE], ipad[SBOG_BLOCK_SIZE], opad[SBOG_BLOCK_SIZE];
    uint8_t khash[64];
    streebog_ctx ctx;

    (void)kblock;
    if (keylen > SBOG_BLOCK_SIZE) {
        streebog(mac_size, key, keylen, khash);
        keylen = mac_size;
        key = khash;
    }
    for (int i = 0; i < SBOG_BLOCK_SIZE; i++) {
        uint8_t kb = (i < (int)keylen) ? key[i] : 0x00;
        ipad[i] = kb ^ 0x36;
        opad[i] = kb ^ 0x5c;
    }
    streebog_init(&ctx, mac_size);
    streebog_update(&ctx, ipad, SBOG_BLOCK_SIZE);
    streebog_update(&ctx, data, len);
    uint8_t inner[64];
    streebog_final(&ctx, inner);
    streebog_init(&ctx, mac_size);
    streebog_update(&ctx, opad, SBOG_BLOCK_SIZE);
    streebog_update(&ctx, inner, mac_size);
    streebog_final(&ctx, mac);
}

/* ---------------- KDF_TREE (r = 1) ---------------- */

int kdf_tree_256(const uint8_t *secret, size_t secret_len,
                 const uint8_t *label, size_t label_len,
                 const uint8_t *seed, size_t seed_len,
                 uint8_t *out, size_t length) {
    if (length == 0 || (length % 32) != 0 || length > 32u * 255u) return -1;
    unsigned L = (unsigned)(8u * length);
    uint8_t Lb[2] = { (uint8_t)(L >> 8), (uint8_t)(L & 0xFF) };
    unsigned n = length / 32;
    size_t off = 0;
    for (unsigned i = 1; i <= n; i++) {
        uint8_t msg[1 + 64 + 1 + 255 + 2];
        size_t p = 0;
        msg[p++] = (uint8_t)i;
        for (size_t j = 0; j < label_len; j++) msg[p++] = label[j];
        msg[p++] = 0x00;
        for (size_t j = 0; j < seed_len; j++) msg[p++] = seed[j];
        msg[p++] = Lb[0]; msg[p++] = Lb[1];
        hmac_streebog(32, secret, secret_len, msg, p, out + off);
        off += 32;
    }
    return 0;
}
