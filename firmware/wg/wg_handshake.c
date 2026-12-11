/* wg_handshake.c — реализация (веха M2b-2). Норматив: noise_protocol.go.
 * Шаги Initiation дословно соответствуют CreateMessageInitiation:
 *   hash=InitialHash; chain=InitialChainKey; mixHash(remoteStatic);
 *   eph; mixKey(Eph); mixHash(Eph);
 *   ss1 = ECDH(eph, remoteStatic); KDF2(chain, key, chain, ss1);
 *   seal(Static = own_pub33, ZeroNonce, aad=hash); mixHash(Static);
 *   ss2 = precomputed ss(own, remote); KDF2(chain, key, chain, ss2);
 *   seal(Timestamp = TAI64N 12, ZeroNonce, aad=hash); mixHash(Timestamp);
 *   MAC1 = HMAC(mac1key, msg[:150]); MAC2 = 0.
 * Response (ConsumeMessageResponse):
 *   mixHash(EphS); mixKey(EphS); mixKey(ss(eph, EphS));
 *   mixKey(ss(static, EphS)); KDF3(chain, tau, key, chain, psk);
 *   mixHash(tau); open(EmptyTag, ZeroNonce, aad=hash); mixHash(EmptyTag);
 *   remoteIndex = Sender.
 * Derive (BeginSymmetricSession, initiator):
 *   KDF2(send, recv, chain, seed=""); zeroize handshake. */
#include "wg_handshake.h"
#include "streebog.h"
#include "mgm.h"
#include "gost3410.h"

/* ---- строковые константы протокола (noise_protocol.go) ---- */
static const char WG_CONSTRUCTION[] =
    "Noise_IKpsk2_GC256A_GOST_R_341112_256_WITH_KUZNYECHIK_MGM";
static const char WG_IDENTIFIER[] = "RU WireGuard v1 2020 zx2c4 Jason@zx2c4.com";
static const char WG_LABEL_MAC1[] = "RU mac1---- 2020";
static const char KDF_LABEL1[] = "KDF_GOST_R_3411_2012_256_LABEL_1";
static const char KDF_LABEL2[] = "KDF_GOST_R_3411_2012_256_LABEL_2";
static const char KDF_LABEL3[] = "KDF_GOST_R_3411_2012_256_LABEL_3";

static const uint8_t ZERO_NONCE[MGM_NONCE_SIZE] = {0};

/* ---- локальные утилиты (без libc) ---- */
static void w_copy(uint8_t *d, const uint8_t *s, size_t n) {
    for (size_t i = 0; i < n; i++) d[i] = s[i];
}
static void w_zero(void *p, size_t n) {
    volatile uint8_t *v = (volatile uint8_t *)p;
    while (n--) *v++ = 0;
}
static int w_is_zero(const uint8_t *p, size_t n) {
    uint8_t acc = 0;
    for (size_t i = 0; i < n; i++) acc |= p[i];
    return acc == 0;
}
static void put_u32le(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}

/* mixHash: hash = Streebog256(hash || data) */
static void mix_hash(uint8_t hash[32], const uint8_t *data, size_t len) {
    streebog_ctx c;
    streebog_init(&c, 32);
    streebog_update(&c, hash, 32);
    streebog_update(&c, data, len);
    uint8_t tmp[32];
    streebog_final(&c, tmp);
    w_copy(hash, tmp, 32);
}

/* KDF1: t1 = KDFTree(key, LABEL1, input, 32) */
static void kdf1(uint8_t t1[32], const uint8_t *key, const uint8_t *in, size_t in_len) {
    kdf_tree_256(key, 32, (const uint8_t *)KDF_LABEL1, sizeof(KDF_LABEL1) - 1,
                 in, in_len, t1, 32);
}
/* KDF2: (t1,t2) = KDFTree(key, LABEL2, input, 64) */
static void kdf2(uint8_t t1[32], uint8_t t2[32],
                 const uint8_t *key, const uint8_t *in, size_t in_len) {
    uint8_t prk[64];
    kdf_tree_256(key, 32, (const uint8_t *)KDF_LABEL2, sizeof(KDF_LABEL2) - 1,
                 in, in_len, prk, 64);
    w_copy(t1, prk, 32);
    w_copy(t2, prk + 32, 32);
    w_zero(prk, 64);
}
/* KDF3: (t1,t2,t3) = KDFTree(key, LABEL3, input, 96) */
static void kdf3(uint8_t t1[32], uint8_t t2[32], uint8_t t3[32],
                 const uint8_t *key, const uint8_t *in, size_t in_len) {
    uint8_t prk[96];
    kdf_tree_256(key, 32, (const uint8_t *)KDF_LABEL3, sizeof(KDF_LABEL3) - 1,
                 in, in_len, prk, 96);
    w_copy(t1, prk, 32);
    w_copy(t2, prk + 32, 32);
    w_copy(t3, prk + 64, 32);
    w_zero(prk, 96);
}

/* ---- публичные функции ---- */

/* InitialChainKey = St256(Construction); InitialHash = St256(IChain || Identifier) */
int wg_hs_init(wg_hs_ctx *ctx,
               const uint8_t own_static_prv[WG_HS_SCALAR_SIZE],
               const uint8_t remote_static_pub[WG_HS_PUB_SIZE],
               const uint8_t *psk32) {
    w_zero(ctx, sizeof(*ctx));
    w_copy(ctx->own_static_prv, own_static_prv, 32);
    w_copy(ctx->remote_static_pub, remote_static_pub, 33);
    if (psk32) w_copy(ctx->psk, psk32, 32); /* иначе нулевой PSK */

    if (g3410_pubkey_from_private(ctx->own_static_prv, ctx->own_static_pub,
                                  &G3410_PARAMSET_A) != 0)
        return -1;

    /* precomputedStaticStatic = ss(own static, remote static) */
    if (g3410_shared_secret(ctx->own_static_prv, ctx->remote_static_pub,
                            NULL, ctx->precomputed_ss, &G3410_PARAMSET_A) != 0)
        return -2;
    if (w_is_zero(ctx->precomputed_ss, 32)) return -3;

    /* mac1-ключи: для проверки ВХОДЯЩИХ сообщений — по СВОЕМУ публичному
     * (device.go: cookieChecker.Init(publicKey)); для построения ИСХОДЯЩИХ —
     * по публичному УДАЛЁННОГО пира (peer.go: cookieGenerator.Init(pk)). */
    {
        streebog_ctx c;
        streebog_init(&c, 32);
        streebog_update(&c, (const uint8_t *)WG_LABEL_MAC1, sizeof(WG_LABEL_MAC1) - 1);
        streebog_update(&c, ctx->own_static_pub, 33);
        streebog_final(&c, ctx->mac1_key);

        streebog_init(&c, 32);
        streebog_update(&c, (const uint8_t *)WG_LABEL_MAC1, sizeof(WG_LABEL_MAC1) - 1);
        streebog_update(&c, ctx->remote_static_pub, 33);
        streebog_final(&c, ctx->mac1_key_remote);
    }
    ctx->state = WG_HS_IDLE;
    return 0;
}

void wg_hs_set_ephemeral(wg_hs_ctx *ctx, const uint8_t eph_prv[32]) {
    w_copy(ctx->local_eph_prv, eph_prv, 32);
}

int wg_hs_create_initiation(wg_hs_ctx *ctx, uint32_t sender_index,
                            const uint8_t timestamp12[WG_HS_TIMESTAMP_SIZE],
                            uint8_t out[WG_HS_MSG_INIT_SIZE]) {
    uint8_t InitialChainKey[32], InitialHash[32];

    /* InitialChainKey = St256(Construction) */
    streebog(32, (const uint8_t *)WG_CONSTRUCTION, sizeof(WG_CONSTRUCTION) - 1,
             InitialChainKey);
    /* InitialHash = St256(IChain || Identifier) */
    {
        streebog_ctx c;
        streebog_init(&c, 32);
        streebog_update(&c, InitialChainKey, 32);
        streebog_update(&c, (const uint8_t *)WG_IDENTIFIER, sizeof(WG_IDENTIFIER) - 1);
        streebog_final(&c, InitialHash);
    }

    w_copy(ctx->hash, InitialHash, 32);
    w_copy(ctx->chain_key, InitialChainKey, 32);

    mix_hash(ctx->hash, ctx->remote_static_pub, 33);

    /* эфемерная пара — устанавливается вызывающим через wg_hs_set_ephemeral
     * (энтропия — внешняя зависимость прошивки) */
    uint8_t eph_pub[33];
    if (g3410_pubkey_from_private(ctx->local_eph_prv, eph_pub,
                                  &G3410_PARAMSET_A) != 0)
        return -1;

    kdf1(ctx->chain_key, ctx->chain_key, eph_pub, 33); /* mixKey(chain, chain, Eph) */
    mix_hash(ctx->hash, eph_pub, 33);

    /* ss1 = ECDH(eph, remoteStatic) */
    uint8_t ss1[32], key[32];
    if (g3410_shared_secret(ctx->local_eph_prv, ctx->remote_static_pub,
                            NULL, ss1, &G3410_PARAMSET_A) != 0)
        return -2;
    if (w_is_zero(ss1, 32)) return -3;
    kdf2(ctx->chain_key, key, ctx->chain_key, ss1, 32);
    w_zero(ss1, 32);

    /* Static: seal(own_pub33, ZeroNonce, aad=hash) -> 49 Б */
    uint8_t *st_field = out + 8 + 33;
    {
        mgm_ctx m;
        mgm_init(&m, key);
        mgm_seal(&m, st_field, ZERO_NONCE, ctx->own_static_pub, 33,
                 ctx->hash, 32);
    }
    mix_hash(ctx->hash, st_field, 49);

    /* ss2 = precomputed ss(own, remote); KDF2 */
    kdf2(ctx->chain_key, key, ctx->chain_key, ctx->precomputed_ss, 32);

    /* Timestamp: seal(ts12, ZeroNonce, aad=hash) -> 28 Б */
    uint8_t *ts_field = st_field + 49;
    {
        mgm_ctx m;
        mgm_init(&m, key);
        mgm_seal(&m, ts_field, ZERO_NONCE, timestamp12, 12, ctx->hash, 32);
    }
    mix_hash(ctx->hash, ts_field, 28);

    /* заголовок */
    put_u32le(out, 1u);              /* Type */
    put_u32le(out + 4, sender_index);
    w_copy(out + 8, eph_pub, 33);
    ctx->local_index = sender_index;

    /* MAC1 = HMAC(mac1_key_remote, msg[:118]) — ключ по публичному ПОЛУЧАТЕЛЯ
     * (peer.go: cookieGenerator.Init(remote pk)); поле MAC1 = [118:150); MAC2 = 0 */
    {
        uint8_t mac[32];
        hmac_streebog(32, ctx->mac1_key_remote, 32, out, 118, mac);
        w_copy(out + 118, mac, 32);
    }
    w_zero(out + 150, 32);

    w_copy(ctx->last_init, out, WG_HS_MSG_INIT_SIZE);
    ctx->state = WG_HS_INIT_CREATED;
    w_zero(key, 32);
    return 0;
}

int wg_hs_consume_response(wg_hs_ctx *ctx,
                           const uint8_t msg[WG_HS_MSG_RESP_SIZE]) {
    if (ctx->state != WG_HS_INIT_CREATED) return -1;
    if (msg[0] != 2u || msg[1] != 0u || msg[2] != 0u || msg[3] != 0u) return -2;

    /* MAC1: msg[:61] (Type+Sender+Receiver+Eph+Empty), MAC1 = [61:93);
     * ключ — наш mac1_key (ответчик строил MAC по нашему публичному ключу) */
    {
        uint8_t mac[32];
        hmac_streebog(32, ctx->mac1_key, 32, msg, 61, mac);
        for (int i = 0; i < 32; i++)
            if (mac[i] != msg[61 + i]) return -3;
    }

    uint8_t eph_b[33];
    w_copy(eph_b, msg + 12, 33);

    mix_hash(ctx->hash, eph_b, 33);
    kdf1(ctx->chain_key, ctx->chain_key, eph_b, 33); /* mixKey */

    /* ss(eph, EphB) */
    uint8_t ss[32];
    if (g3410_shared_secret(ctx->local_eph_prv, eph_b, NULL, ss,
                            &G3410_PARAMSET_A) != 0) return -4;
    kdf1(ctx->chain_key, ctx->chain_key, ss, 32);
    w_zero(ss, 32);
    /* ss(static, EphB) */
    if (g3410_shared_secret(ctx->own_static_prv, eph_b, NULL, ss,
                            &G3410_PARAMSET_A) != 0) return -4;
    kdf1(ctx->chain_key, ctx->chain_key, ss, 32);
    w_zero(ss, 32);

    /* PSK */
    uint8_t tau[32], key[32];
    kdf3(ctx->chain_key, tau, key, ctx->chain_key, ctx->psk, 32);
    mix_hash(ctx->hash, tau, 32);
    w_zero(tau, 32);

    /* Empty-тег: [45:61) — открыть 16 байт, pt_len = 0, aad = hash */
    {
        mgm_ctx m;
        uint8_t scratch[16];
        mgm_init(&m, key);
        if (mgm_open(&m, scratch, ZERO_NONCE, msg + 45, 16,
                     ctx->hash, 32) != 0) {
            w_zero(key, 32);
            return -5;
        }
    }
    mix_hash(ctx->hash, msg + 45, 16);

    ctx->remote_index = (uint32_t)msg[4] | ((uint32_t)msg[5] << 8) |
                        ((uint32_t)msg[6] << 16) | ((uint32_t)msg[7] << 24); /* Sender */
    ctx->state = WG_HS_RESPONSE_CONSUMED;
    w_zero(key, 32);
    return 0;
}

int wg_hs_derive_keys(wg_hs_ctx *ctx,
                      uint8_t send_key[WG_HS_KEY_SIZE],
                      uint8_t recv_key[WG_HS_KEY_SIZE]) {
    uint8_t t1[32], t2[32];
    if (ctx->state == WG_HS_RESPONSE_CONSUMED) {
        /* инициатор: KDF2(send, recv, chain, seed="") */
        kdf2(send_key, recv_key, ctx->chain_key, (const uint8_t *)0, 0);
    } else if (ctx->state == WG_HS_RESPONSE_CREATED) {
        /* ответчик: ключи симметрично меняются местами */
        kdf2(t1, t2, ctx->chain_key, (const uint8_t *)0, 0);
        w_copy(send_key, t2, 32);
        w_copy(recv_key, t1, 32);
        w_zero(t1, 32);
        w_zero(t2, 32);
    } else {
        return -1;
    }
    w_zero(ctx->chain_key, 32);
    w_zero(ctx->hash, 32);
    w_zero(ctx->local_eph_prv, 32);
    ctx->state = WG_HS_IDLE;
    return 0;
}

/* ==== РОЛЬ ОТВЕТЧИКА (зеркально ConsumeMessageInitiation /
 * CreateMessageResponse из noise_protocol.go; сценарий в diffgen_wghs) ==== */

static void hs_initial_states(uint8_t hash[32], uint8_t chain[32]) {
    streebog(32, (const uint8_t *)WG_CONSTRUCTION, sizeof(WG_CONSTRUCTION) - 1, chain);
    streebog_ctx c;
    streebog_init(&c, 32);
    streebog_update(&c, chain, 32);
    streebog_update(&c, (const uint8_t *)WG_IDENTIFIER, sizeof(WG_IDENTIFIER) - 1);
    streebog_final(&c, hash);
}

int wg_hs_consume_initiation(wg_hs_ctx *ctx,
                             const uint8_t msg[WG_HS_MSG_INIT_SIZE],
                             uint8_t ts_out[WG_HS_TIMESTAMP_SIZE]) {
    if (ctx->state != WG_HS_IDLE) return -1;
    if (msg[0] != 1u || msg[1] != 0u || msg[2] != 0u || msg[3] != 0u) return -2;

    /* MAC1: msg[:118], ключ по СВОЕМУ публичному (cookieChecker.Init) */
    {
        uint8_t mac[32];
        hmac_streebog(32, ctx->mac1_key, 32, msg, 118, mac);
        for (int i = 0; i < 32; i++)
            if (mac[i] != msg[118 + i]) return -2;
    }

    hs_initial_states(ctx->hash, ctx->chain_key);
    mix_hash(ctx->hash, ctx->own_static_pub, 33);   /* B.mixHash(свой pub) */

    uint8_t eph_a[33];
    w_copy(eph_a, msg + 8, 33);
    w_copy(ctx->remote_eph_pub, eph_a, 33);
    ctx->remote_index = (uint32_t)msg[4] | ((uint32_t)msg[5] << 8) |
                        ((uint32_t)msg[6] << 16) | ((uint32_t)msg[7] << 24);

    /* B: mixHash(eph) ДО mixKey (как в эталоне-ответчике) */
    mix_hash(ctx->hash, eph_a, 33);
    kdf1(ctx->chain_key, ctx->chain_key, eph_a, 33);

    /* ss(свой static, eph инициатора) → открыть Static */
    uint8_t key[32];
    if (g3410_shared_secret(ctx->own_static_prv, eph_a, NULL, key,
                            &G3410_PARAMSET_A) != 0) return -3;
    if (w_is_zero(key, 32)) { w_zero(key, 32); return -3; }
    kdf2(ctx->chain_key, key, ctx->chain_key, key, 32); /* chain', key = KDF2 */
    {
        mgm_ctx m;
        uint8_t opened[33];
        mgm_init(&m, key);
        if (mgm_open(&m, opened, ZERO_NONCE, msg + 41, 49, ctx->hash, 32) != 0) {
            w_zero(key, 32);
            return -3;
        }
        for (int i = 0; i < 33; i++) {
            if (opened[i] != ctx->remote_static_pub[i]) {
                w_zero(key, 32);
                w_zero(opened, 33);
                return -4;
            }
        }
        w_zero(opened, 33);
    }
    mix_hash(ctx->hash, msg + 41, 49);

    /* ss(precomputed) → открыть Timestamp */
    kdf2(ctx->chain_key, key, ctx->chain_key, ctx->precomputed_ss, 32);
    {
        mgm_ctx m;
        mgm_init(&m, key);
        if (mgm_open(&m, ts_out, ZERO_NONCE, msg + 90, 28, ctx->hash, 32) != 0) {
            w_zero(key, 32);
            return -5;
        }
    }
    mix_hash(ctx->hash, msg + 90, 28);
    w_zero(key, 32);
    ctx->state = WG_HS_INITIATION_CONSUMED;
    return 0;
}

int wg_hs_create_response(wg_hs_ctx *ctx, uint32_t sender_index,
                          uint8_t out[WG_HS_MSG_RESP_SIZE]) {
    if (ctx->state != WG_HS_INITIATION_CONSUMED) return -1;

    uint8_t eph_pub[33];
    if (g3410_pubkey_from_private(ctx->local_eph_prv, eph_pub,
                                  &G3410_PARAMSET_A) != 0) return -2;

    /* B: mixHash(ephB) ДО mixKey */
    mix_hash(ctx->hash, eph_pub, 33);
    kdf1(ctx->chain_key, ctx->chain_key, eph_pub, 33);

    /* ss(ephB, ephA) → mixKey */
    {
        uint8_t ss[32];
        if (g3410_shared_secret(ctx->local_eph_prv, ctx->remote_eph_pub,
                                NULL, ss, &G3410_PARAMSET_A) != 0) return -2;
        if (w_is_zero(ss, 32)) { w_zero(ss, 32); return -2; }
        kdf1(ctx->chain_key, ctx->chain_key, ss, 32);
        w_zero(ss, 32);
    }
    /* ss(ephB, staticA) → mixKey (зеркало ss(A_static, ephB) инициатора) */
    {
        uint8_t ss[32];
        if (g3410_shared_secret(ctx->local_eph_prv, ctx->remote_static_pub,
                                NULL, ss, &G3410_PARAMSET_A) != 0) return -2;
        if (w_is_zero(ss, 32)) { w_zero(ss, 32); return -2; }
        kdf1(ctx->chain_key, ctx->chain_key, ss, 32);
        w_zero(ss, 32);
    }

    uint8_t tau[32], key[32];
    kdf3(ctx->chain_key, tau, key, ctx->chain_key, ctx->psk, 32);
    mix_hash(ctx->hash, tau, 32);
    w_zero(tau, 32);

    /* Empty-тег: [45:61) */
    {
        mgm_ctx m;
        mgm_init(&m, key);
        mgm_seal(&m, out + 45, ZERO_NONCE, NULL, 0, ctx->hash, 32);
    }
    mix_hash(ctx->hash, out + 45, 16);
    w_zero(key, 32);

    /* заголовок: Type | Sender(наш) | Receiver(инициатор) | EphB */
    put_u32le(out, 2u);
    put_u32le(out + 4, sender_index);
    put_u32le(out + 8, ctx->remote_index);
    w_copy(out + 12, eph_pub, 33);
    ctx->local_index = sender_index;

    /* MAC1 по публичному ПОЛУЧАТЕЛЯ (инициатора A) */
    {
        uint8_t mac[32];
        hmac_streebog(32, ctx->mac1_key_remote, 32, out, 61, mac);
        w_copy(out + 61, mac, 32);
    }
    w_zero(out + 93, 32);
    ctx->state = WG_HS_RESPONSE_CREATED;
    return 0;
}


