/**
 * @file test_keypair.c
 * @brief Native acceptance test for firmware/wg/keypair.{h,c} (№ 71) on a
 *        RAM NOR-mock (semantics = test_slots.c: erase->0xFF, program=AND).
 *
 * Phases:
 *  [1] golden vectors m2b1: pack/parse roundtrip, pub(prv) check (5 pairs)
 *  [2] generation: deterministic entropy -> have/prv/pub consistency,
 *      determinism (same entropy -> same pair)
 *  [3] fingerprint: == Streebog256(pub)[0..8], stable, diverges on flip
 *  [4] unified record over slots: save(kp+cfg) -> pick -> restore equal;
 *      RE-SAVE with another cfg keeps the key (the very bug of separate
 *      blocks design); legacy v14 record (pure pb) -> cfg ok, kp untouched
 *  [5] corruption: flip in prv/pub region -> parse rejects; pub[0] -> 0x00
 *      degrades to legacy layout (documented, CRC catches it in practice)
 *  [6] rejects: empty pb, small cap, short 02-record, len=0
 *  [7] fuzz 500: single-byte flip in kp region -> parse must reject
 *      (pub(prv) covers all 65 bytes; flip in cfg region -> parse ok,
 *      slots CRC is responsible there)
 */
#include "../firmware/wg/keypair.h"
#include "../firmware/wg/slots.h"
#include "../firmware/wg/streebog.h"
#include "../firmware/wg/gost3410.h"
#include "vectors_m2b1.h"
#include <stdio.h>
#include <string.h>

#define AREA_BASE 0xA003F000u
#define SLOT_SIZE 1024u
#define SLOT_CNT  2u
#define AREA_WORDS (SLOT_SIZE * SLOT_CNT / 4u)

static uint32_t mem[AREA_WORDS];

static int m_read(uint32_t addr, uint32_t *out)
{
    if (addr < AREA_BASE || addr >= AREA_BASE + AREA_WORDS * 4u) return 1;
    *out = mem[(addr - AREA_BASE) / 4u];
    return 0;
}

static int m_program(uint32_t addr, uint32_t val)
{
    if (addr < AREA_BASE || addr >= AREA_BASE + AREA_WORDS * 4u) return 1;
    {
        uint32_t *p = &mem[(addr - AREA_BASE) / 4u];
        if ((*p & val) != val) return 1;
        *p &= val;
    }
    return 0;
}

static int m_erase(uint32_t any_addr)
{
    (void)any_addr;
    memset(mem, 0xFF, sizeof mem);
    return 0;
}

static const gw_flash_ops OPS = { m_read, m_program, m_erase };

static gw_slots_cfg slot_cfg(void)
{
    gw_slots_cfg c = { AREA_BASE, SLOT_SIZE, (int)SLOT_CNT, &OPS };
    return c;
}

/* deterministic entropy (xorshift32) */
static uint32_t ent_state;
static void ent_det(uint8_t out[32])
{
    for (int i = 0; i < 8; i++) {
        ent_state ^= ent_state << 13;
        ent_state ^= ent_state >> 17;
        ent_state ^= ent_state << 5;
        out[4 * i + 0] = (uint8_t)ent_state;
        out[4 * i + 1] = (uint8_t)(ent_state >> 8);
        out[4 * i + 2] = (uint8_t)(ent_state >> 16);
        out[4 * i + 3] = (uint8_t)(ent_state >> 24);
    }
}

static void ent_fixed(uint8_t out[32]) { memset(out, 0, 32); }

static int hex2bin(const char *h, uint8_t *o, int n)
{
    for (int i = 0; i < n; i++) {
        unsigned v;
        if (sscanf(h + 2 * i, "%2x", &v) != 1) return -1;
        o[i] = (uint8_t)v;
    }
    return 0;
}

static int fails;
#define CHECK(cond, msg) do { if (!(cond)) { \
    printf("  [FAIL] %s (line %d)\n", msg, __LINE__); fails++; } } while (0)

static void phase(const char *name) { printf("[%s]\n", name); }

/* minimal fake GatewayConfig pb: version field tag 0x08 + filler */
static size_t fake_pb(uint8_t *pb, size_t n, uint8_t seed)
{
    pb[0] = 0x08;
    pb[1] = 0x01;
    for (size_t i = 2; i < n; i++) pb[i] = (uint8_t)(seed + i);
    return n;
}

static int kp_equal(const gw_keypair_t *a, const gw_keypair_t *b)
{
    return a->have == b->have &&
           memcmp(a->prv_be, b->prv_be, GWKP_PRV_LEN) == 0 &&
           memcmp(a->pub33, b->pub33, GWKP_PUB_LEN) == 0;
}

int main(void)
{
    /* ---- [1] golden vectors ---- */
    phase("1 golden vectors m2b1 (pub(prv) via pack/parse)");
    for (int v = 0; v < G3410_VECTORS; v++) {
        gw_keypair_t a, b;
        uint8_t blob[GWKP_BLOB_LEN];
        memset(&a, 0, sizeof a);
        memset(&b, 0, sizeof b);
        CHECK(hex2bin(G3410_V[v].prv_a, a.prv_be, 32) == 0, "hex prv");
        CHECK(hex2bin(G3410_V[v].pub_a, a.pub33, 33) == 0, "hex pub");
        a.have = 1;
        gwkp_pack(&a, blob);
        CHECK(blob[0] == 0x02 || blob[0] == 0x03, "blob starts 02/03");
        CHECK(gwkp_parse(blob, &b) == 0, "parse ok");
        b.have = 1;                 /* parse fills fields; have = caller's */
        CHECK(kp_equal(&a, &b), "roundtrip equal");
        /* negative: flip last pub byte -> mismatch */
        blob[GWKP_BLOB_LEN - 1] ^= 0x01;
        CHECK(gwkp_parse(blob, &b) != 0, "parse rejects corrupt pub");
    }

    /* ---- [2] generation ---- */
    phase("2 generation (deterministic entropy)");
    {
        gw_keypair_t k1, k2;
        ent_state = 0xC0FFEE11u;
        CHECK(gw_keypair_generate(ent_det, &k1) == 0, "generate ok");
        CHECK(k1.have == 1, "have=1");
        {
            int nonzero = 0;
            for (int i = 0; i < 32; i++) nonzero |= k1.prv_be[i];
            CHECK(nonzero != 0, "prv nonzero");
        }
        {
            uint8_t chk[33];
            CHECK(g3410_pubkey_from_private(k1.prv_be, chk,
                                            &G3410_PARAMSET_A) == 0 &&
                  memcmp(chk, k1.pub33, 33) == 0, "pub(prv) consistent");
        }
        ent_state = 0xC0FFEE11u;
        CHECK(gw_keypair_generate(ent_det, &k2) == 0, "generate 2 ok");
        CHECK(kp_equal(&k1, &k2), "deterministic");
        /* fixed entropy (all-zero seed) still produces a valid pair */
        CHECK(gw_keypair_generate(ent_fixed, &k2) == 0, "zero-seed ok");
        CHECK(k2.have == 1, "zero-seed have");
        /* NULL args */
        CHECK(gw_keypair_generate(NULL, &k1) != 0, "NULL entropy rejected");
    }

    /* ---- [3] fingerprint ---- */
    phase("3 fingerprint");
    {
        gw_keypair_t k;
        uint8_t f1[8], f2[8], d[32];
        ent_state = 7u;
        CHECK(gw_keypair_generate(ent_det, &k) == 0, "gen");
        gwkp_fingerprint(&k, f1);
        gwkp_fingerprint(&k, f2);
        CHECK(memcmp(f1, f2, 8) == 0, "stable");
        streebog(32, k.pub33, 33, d);
        CHECK(memcmp(f1, d, 8) == 0, "first 8 of streebog(pub)");
        k.pub33[20] ^= 0x40;
        gwkp_fingerprint(&k, f2);
        CHECK(memcmp(f1, f2, 8) != 0, "diverges on pub flip");
    }

    /* ---- [4] unified record over slots ---- */
    phase("4 unified record: save/restore, re-save keeps key, legacy");
    {
        gw_slots_cfg sc = slot_cfg();
        gw_keypair_t kp, back;
        uint8_t rec[GW_SLOT_MAXLEN], pb1[40], pb2[40], blob[GW_SLOT_MAXLEN];
        const uint8_t *pb;
        size_t rlen, pbl;
        uint16_t blen;
        uint32_t seq;

        fake_pb(pb1, sizeof pb1, 0x10);
        fake_pb(pb2, sizeof pb2, 0x20);
        ent_state = 0x5150u;
        CHECK(gw_keypair_generate(ent_det, &kp) == 0, "gen");

        /* 4a: save kp+cfg, power-cycle, restore both */
        CHECK(gwkp_record_build(&kp, pb1, sizeof pb1, rec, sizeof rec,
                                &rlen) == 0, "build");
        CHECK(rlen == GWKP_BLOB_LEN + sizeof pb1, "record len");
        CHECK(gw_slots_write(&sc, 1, rec, (uint16_t)rlen) == 0, "write");
        memset(&back, 0, sizeof back);
        CHECK(gw_slots_pick(&sc, NULL, &seq, blob, &blen) == 0, "pick");
        CHECK(gwkp_record_parse(blob, blen, &back, &pb, &pbl) == 0, "parse");
        CHECK(back.have == 1 && kp_equal(&kp, &back), "kp restored");
        CHECK(pbl == sizeof pb1 && memcmp(pb, pb1, pbl) == 0, "cfg restored");
        CHECK(seq == 1, "seq");

        /* 4b: re-save with ANOTHER cfg (erases the area!) -> key survives */
        CHECK(gwkp_record_build(&kp, pb2, sizeof pb2, rec, sizeof rec,
                                &rlen) == 0, "build 2");
        CHECK(gw_slots_write(&sc, 2, rec, (uint16_t)rlen) == 0, "write 2");
        memset(&back, 0, sizeof back);
        CHECK(gw_slots_pick(&sc, NULL, &seq, blob, &blen) == 0, "pick 2");
        CHECK(gwkp_record_parse(blob, blen, &back, &pb, &pbl) == 0, "parse 2");
        CHECK(back.have == 1 && kp_equal(&kp, &back),
              "KEY SURVIVES cfg re-save");
        CHECK(pbl == sizeof pb2 && memcmp(pb, pb2, pbl) == 0, "cfg2 ok");

        /* 4c: legacy v14 record (pure pb) in a fresh area */
        m_erase(AREA_BASE);
        CHECK(gwkp_record_build(NULL, pb1, sizeof pb1, rec, sizeof rec,
                                &rlen) == 0, "legacy build");
        CHECK(rlen == sizeof pb1, "legacy len");
        CHECK(gw_slots_write(&sc, 1, rec, (uint16_t)rlen) == 0, "legacy wr");
        memset(&back, 0xAA, sizeof back);   /* parse must not touch on legacy */
        CHECK(gw_slots_pick(&sc, NULL, &seq, blob, &blen) == 0, "legacy pick");
        CHECK(gwkp_record_parse(blob, blen, &back, &pb, &pbl) == 0,
              "legacy parse");
        CHECK(back.have == 0xAA, "kp untouched on legacy");
        CHECK(pbl == sizeof pb1 && memcmp(pb, pb1, pbl) == 0, "legacy cfg");
    }

    /* ---- [5] corruption ---- */
    phase("5 corruption: prv/pub flips rejected; pub[0]->0x00 = legacy");
    {
        gw_keypair_t k, back;
        uint8_t blob[GWKP_BLOB_LEN], rec[80];
        size_t rlen, pbl;
        const uint8_t *pb;
        ent_state = 99u;
        CHECK(gw_keypair_generate(ent_det, &k) == 0, "gen");
        gwkp_pack(&k, blob);
        for (int i = 1; i < GWKP_PUB_LEN; i += 8) {
            blob[i] ^= 0x10;                /* flip in pub (not [0]) */
            CHECK(gwkp_parse(blob, &k) != 0, "corrupt pub rejected");
            blob[i] ^= 0x10;
        }
        for (int i = GWKP_PUB_LEN; i < GWKP_BLOB_LEN; i += 8) {
            blob[i] ^= 0x08;                /* flip in prv region */
            CHECK(gwkp_parse(blob, &k) != 0, "corrupt prv rejected");
            blob[i] ^= 0x08;
        }
        /* pub[0] 0x02 <-> 0x03: still compressed, mismatch -> rejected */
        blob[32] ^= 0x01;
        CHECK(gwkp_parse(blob, &k) != 0, "02<->03 rejected");
        blob[32] ^= 0x01;
        /* pub[0] -> 0x00: record level degrades to legacy (documented;
         * in practice CRC32 of the record catches such damage first) */
        CHECK(gwkp_record_build(&k, (const uint8_t *)"\x08\x01", 2, rec,
                                sizeof rec, &rlen) == 0, "rec");
        CHECK(rec[0] == 0x02 || rec[0] == 0x03, "record starts 02/03");
        rec[0] = 0x00;
        memset(&back, 0x55, sizeof back);
        CHECK(gwkp_record_parse(rec, rlen, &back, &pb, &pbl) == 0,
              "degraded parse ok");
        CHECK(back.have == 0x55, "kp untouched");
        CHECK(pbl == rlen, "whole blob as pb");
    }

    /* ---- [6] rejects ---- */
    phase("6 rejects");
    {
        gw_keypair_t k;
        uint8_t rec[GW_SLOT_MAXLEN], pb[40];
        size_t rlen, l;
        const uint8_t *p;
        ent_state = 3u;
        CHECK(gw_keypair_generate(ent_det, &k) == 0, "gen");
        fake_pb(pb, sizeof pb, 1);
        CHECK(gwkp_record_build(&k, NULL, 5, rec, sizeof rec, &rlen) != 0,
              "NULL pb");
        CHECK(gwkp_record_build(&k, pb, 0, rec, sizeof rec, &rlen) != 0,
              "empty pb");
        CHECK(gwkp_record_build(&k, pb, sizeof pb, rec, 40, &rlen) != 0,
              "cap too small");
        CHECK(gwkp_record_build(&k, pb, sizeof pb, rec, sizeof rec,
                                &rlen) == 0, "ok build");
        CHECK(gwkp_record_parse(rec, 0, &k, &p, &l) != 0, "len 0");
        CHECK(gwkp_record_parse(NULL, 10, &k, &p, &l) != 0, "NULL blob");
        CHECK(gwkp_record_parse(rec, 30, &k, &p, &l) != 0, "02-record < 65");
    }

    /* ---- [7] fuzz ---- */
    phase("7 fuzz 500 (single-byte flip in kp region must reject)");
    {
        gw_keypair_t k;
        uint8_t blob[GWKP_BLOB_LEN];
        uint32_t st = 0xBEEFu;
        int rejected = 0;
        ent_state = 0x1234u;
        CHECK(gw_keypair_generate(ent_det, &k) == 0, "gen");
        gwkp_pack(&k, blob);
        for (int it = 0; it < 500; it++) {
            uint8_t save;
            int idx;
            st ^= st << 13;
            st ^= st >> 17;
            st ^= st << 5;
            idx = (int)(st % (GWKP_BLOB_LEN - 1)) + 1;   /* 1..64 */
            save = blob[idx];
            blob[idx] = (uint8_t)(save ^ (uint8_t)(1u + (st >> 7) % 255u));
            if (gwkp_parse(blob, &k) != 0)
                rejected++;
            blob[idx] = save;
        }
        CHECK(rejected == 500, "all flips rejected");
        printf("  flips rejected: %d/500\n", rejected);
    }

    printf(fails ? "FAIL: %d check(s)\n" : "PASS (%d failures)\n", fails);
    return fails ? 1 : 0;
}