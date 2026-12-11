/*
 * gwcfg.c — реализация конфиг-канала платы (см. gwcfg.h; № 58).
 *
 * Правила зеркальны server/gwcfg_pb.py; порядок/условия записи полей
 * энкодера повторяют python-писатель вплоть до особенностей (flow.mtu
 * пишется всегда, флаги mode — только когда true, mac/ключ — если заданы).
 */
#include "gwcfg.h"

/* ---------- примитивы ---------- */

static uint32_t rd_le32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void wr_le32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFF);
    p[1] = (uint8_t)((v >> 8) & 0xFF);
    p[2] = (uint8_t)((v >> 16) & 0xFF);
    p[3] = (uint8_t)((v >> 24) & 0xFF);
}

uint32_t gwcfg_crc32(const uint8_t *d, size_t n)
{
    uint32_t c = 0xFFFFFFFFu;
    size_t i;
    int k;
    for (i = 0; i < n; i++) {
        c ^= d[i];
        for (k = 0; k < 8; k++)
            c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return c ^ 0xFFFFFFFFu;
}

/* u32 -> десятичный ASCII (без libc); возвращает число написанных цифр. */
static int u32_to_dec(uint32_t v, char *out)
{
    char tmp[10];
    int n = 0, i;
    do {
        tmp[n++] = (char)('0' + (v % 10u));
        v /= 10u;
    } while (v);
    for (i = 0; i < n; i++)
        out[i] = tmp[n - 1 - i];
    return n;
}

/* u32 (сетевой порядок int(ip)) -> "a.b.c.d"; a = старший байт. */
static void ip_to_str(uint32_t v, char out[16])
{
    int pos = 0, oct;
    for (oct = 3; oct >= 0; oct--) {
        pos += u32_to_dec((v >> (8 * oct)) & 0xFFu, out + pos);
        if (oct)
            out[pos++] = '.';
    }
    out[pos] = 0;
}

/* "a.b.c.d" -> u32; 0 при ошибке (0.0.0.0 неотличим — для энкодера ок). */
static uint32_t ip_from_str(const char *s)
{
    uint32_t acc = 0, val = 0;
    int digits = 0, octets = 0;
    for (; *s; s++) {
        if (*s == '.') {
            if (!digits || val > 255u || octets >= 3)
                return 0;
            acc = (acc << 8) | val;
            val = 0;
            digits = 0;
            octets++;
        } else if (*s >= '0' && *s <= '9') {
            val = val * 10u + (uint32_t)(*s - '0');
            if (val > 255u)
                return 0;
            digits++;
        } else {
            return 0;
        }
    }
    if (!digits || octets != 3 || val > 255u)
        return 0;
    return (acc << 8) | val;
}

/* ---------- protobuf writer ---------- */

typedef struct {
    uint8_t *b;
    size_t cap;
    size_t n;
} pb_buf;

static int pb_put(pb_buf *o, const uint8_t *d, size_t n)
{
    if (o->n + n > o->cap)
        return -1;
    {
        size_t i;
        for (i = 0; i < n; i++)
            o->b[o->n + i] = d[i];
    }
    o->n += n;
    return 0;
}

static int pb_varint(uint64_t v, uint8_t tmp[10])
{
    int n = 0;
    for (;;) {
        uint8_t b = (uint8_t)(v & 0x7F);
        v >>= 7;
        if (v)
            tmp[n++] = (uint8_t)(b | 0x80);
        else {
            tmp[n++] = b;
            return n;
        }
    }
}

static int pb_vfield(pb_buf *o, uint32_t field, uint64_t v)
{
    uint8_t tmp[10], tg[10];
    int n, tn;
    uint64_t key = ((uint64_t)field << 3) | 0u;
    n = pb_varint(v, tmp);
    tn = pb_varint(key, tg);
    if (pb_put(o, tg, (size_t)tn) || pb_put(o, tmp, (size_t)n))
        return -1;
    return 0;
}

static int pb_ffield(pb_buf *o, uint32_t field, uint32_t v)
{
    uint8_t tg[10], v4[4];
    int tn;
    uint64_t key = ((uint64_t)field << 3) | 5u;
    tn = pb_varint(key, tg);
    wr_le32(v4, v);
    if (pb_put(o, tg, (size_t)tn) || pb_put(o, v4, 4))
        return -1;
    return 0;
}

static int pb_lfield(pb_buf *o, uint32_t field, const uint8_t *d, size_t n)
{
    uint8_t tg[10], ln[10];
    int tn, nn;
    uint64_t key = ((uint64_t)field << 3) | 2u;
    tn = pb_varint(key, tg);
    nn = pb_varint((uint64_t)n, ln);
    if (pb_put(o, tg, (size_t)tn) || pb_put(o, ln, (size_t)nn) ||
        pb_put(o, d, n))
        return -1;
    return 0;
}

/* ---------- protobuf reader ---------- */

typedef struct {
    const uint8_t *b;
    size_t n;
    size_t i;
} pb_iter;

/* 0 = ok, -1 = кривой varint (обрезан / >10 байт). */
static int pb_get_varint(const pb_iter *it, size_t *i, uint64_t *out)
{
    uint64_t res = 0;
    int shift = 0;
    for (;;) {
        uint8_t b;
        if (*i >= it->n || shift > 63)
            return -1;
        b = it->b[(*i)++];
        res |= (uint64_t)(b & 0x7F) << shift;
        if (!(b & 0x80)) {
            *out = res;
            return 0;
        }
        shift += 7;
    }
}

/* 1 = поле прочитано, 0 = конец, -1 = структурная ошибка.
 * Для LEN указатели *pd и *plen ссылаются на данные; для скаляров
 * значение попадает в *val. */
static int pb_next(pb_iter *it, uint32_t *field, uint8_t *wt, uint64_t *val,
                   const uint8_t **pd, size_t *plen)
{
    uint64_t key, v;
    size_t i = it->i;
    int n;
    if (i >= it->n)
        return 0;
    n = pb_get_varint(it, &i, &key);
    if (n)
        return -1;
    *field = (uint32_t)(key >> 3);
    *wt = (uint8_t)(key & 7u);
    if (*field == 0)
        return -1;
    switch (*wt) {
    case 0:
        if (pb_get_varint(it, &i, &v))
            return -1;
        *val = v;
        it->i = i;
        return 1;
    case 1:
        if (i + 8 > it->n)
            return -1;
        *val = rd_le32(it->b + i);       /* младшие 4 Б; старшие пропущены */
        i += 8;
        it->i = i;
        return 1;
    case 2: {
        uint64_t ln;
        if (pb_get_varint(it, &i, &ln))
            return -1;
        if (i + ln > it->n)
            return -1;
        *pd = it->b + i;
        *plen = (size_t)ln;
        it->i = i + (size_t)ln;
        return 1;
    }
    case 5:
        if (i + 4 > it->n)
            return -1;
        *val = rd_le32(it->b + i);
        i += 4;
        it->i = i;
        return 1;
    default:
        return -1;                       /* wire types 3/4/6/7 не бывают */
    }
}

/* ---------- decode: GatewayConfig ---------- */

static int dec_endpoint(const uint8_t *d, size_t n, gwcfg_cfg_t *o)
{
    pb_iter it = {d, n, 0};
    uint32_t f;
    uint8_t wt;
    uint64_t v;
    const uint8_t *pd;
    size_t pl;
    int r;
    while ((r = pb_next(&it, &f, &wt, &v, &pd, &pl)) == 1) {
        switch (f) {
        case 1:
            if (wt != 5)
                return -1;
            ip_to_str((uint32_t)v, o->src_ip);
            break;
        case 2:
            if (wt != 2)
                return -1;
            if (pl > 6)
                pl = 6;                  /* python хранит hex любой длины */
            {
                size_t k;
                for (k = 0; k < pl; k++)
                    o->src_mac[k] = pd[k];
            }
            o->src_mac_len = (uint8_t)pl;
            break;
        case 3:
            if (wt != 0)
                return -1;
            o->src_udp_port = (uint32_t)v;
            break;
        default:
            return -1;                   /* python: неизвестное поле = ошибка */
        }
    }
    return r;
}

static int dec_server(const uint8_t *d, size_t n, gwcfg_cfg_t *o)
{
    pb_iter it = {d, n, 0};
    uint32_t f;
    uint8_t wt;
    uint64_t v;
    const uint8_t *pd;
    size_t pl;
    int r;
    while ((r = pb_next(&it, &f, &wt, &v, &pd, &pl)) == 1) {
        switch (f) {
        case 1:
            if (wt != 5)
                return -1;
            ip_to_str((uint32_t)v, o->srv_ip);
            break;
        case 2:
            if (wt != 0)
                return -1;
            o->srv_data_port = (uint32_t)v;
            break;
        case 3:
            if (wt != 0)
                return -1;
            o->srv_wg_port = (uint32_t)v;
            break;
        case 4:
            if (wt != 2)
                return -1;
            if (pl > 33)         /* № 70: K_pub_GS — 33 Б (compressed) */
                pl = 33;
            {
                size_t k;
                for (k = 0; k < pl; k++)
                    o->srv_wg_pub_key[k] = pd[k];
            }
            o->srv_key_len = (uint8_t)pl;
            break;
        default:
            return -1;
        }
    }
    return r;
}

int gwcfg_decode_config(const uint8_t *buf, size_t len, gwcfg_cfg_t *o)
{
    pb_iter it;
    uint32_t f;
    uint8_t wt;
    uint64_t v;
    const uint8_t *pd;
    size_t pl;
    int r, struct_bad = 0, version_bad = 0;
    size_t k;

    if (len > GWCFG_MAX_PAYLOAD)
        return GWCFG_BAD_FORMAT;
    for (k = 0; k < sizeof(*o); k++)
        ((uint8_t *)o)[k] = 0;           /* отсутствующее поле = 0/false */
    o->version = 0;

    it.b = buf;
    it.n = len;
    it.i = 0;
    while ((r = pb_next(&it, &f, &wt, &v, &pd, &pl)) == 1) {
        switch (f) {
        case 1:
            if (wt != 0) {
                struct_bad = 1;
                break;
            }
            o->version = (uint32_t)v;
            version_bad = (v != 1);
            break;
        case 2:
            if (wt != 2 || dec_endpoint(pd, pl, o))
                struct_bad = 1;
            break;
        case 3:
            if (wt != 5)
                struct_bad = 1;
            else
                ip_to_str((uint32_t)v, o->eth1_ip);
            break;
        case 4:
            if (wt != 5)
                struct_bad = 1;
            else
                ip_to_str((uint32_t)v, o->eth2_ip);
            break;
        case 5:
            if (wt != 5)
                struct_bad = 1;
            else
                ip_to_str((uint32_t)v, o->mask_ip);
            break;
        case 6:
            if (wt != 2 || dec_server(pd, pl, o))
                struct_bad = 1;
            break;
        case 7:
            if (wt != 2) {
                struct_bad = 1;
                break;
            }
            {
                pb_iter fl = {pd, pl, 0};
                int r2 = 0;
                while ((r2 = pb_next(&fl, &f, &wt, &v, &pd, &pl)) == 1) {
                    if (f == 1 && wt == 0)
                        o->flow_mtu = (uint32_t)v;
                    else if (f == 2 && wt == 0)
                        o->flow_pps_limit = (uint32_t)v;
                    else {
                        r2 = -1;
                        break;
                    }
                }
                if (r2 != 0)
                    struct_bad = 1;
            }
            break;
        case 8:
            if (wt != 2) {
                struct_bad = 1;
                break;
            }
            {
                pb_iter md = {pd, pl, 0};
                int r2 = 0;
                while ((r2 = pb_next(&md, &f, &wt, &v, &pd, &pl)) == 1) {
                    if (f == 1 && wt == 0)
                        o->passthrough_enabled = (uint8_t)(v != 0);
                    else if (f == 2 && wt == 0)
                        o->dev_mode = (uint8_t)(v != 0);
                    else {
                        r2 = -1;
                        break;
                    }
                }
                if (r2 != 0)
                    struct_bad = 1;
            }
            break;
        default:
            struct_bad = 1;              /* python: unknown -> ValueError */
            break;
        }
        if (struct_bad)
            break;
    }
    if (r < 0)
        struct_bad = 1;
    if (struct_bad)
        return version_bad ? GWCFG_BAD_VERSION : GWCFG_BAD_FORMAT;
    if (o->version != 1)
        return GWCFG_BAD_VERSION;
    return GWCFG_OK;
}

/* ---------- encode: GatewayConfig ---------- */

int gwcfg_encode_config(uint8_t *out, size_t cap, const gwcfg_cfg_t *c)
{
    pb_buf o = {out, cap, 0};
    uint8_t sub[300];
    pb_buf s;

    /* 1: version */
    if (pb_vfield(&o, 1, c->version))
        return -1;

    /* 2: source (писатель python: ip и udp_port всегда, mac — если есть) */
    s.b = sub;
    s.cap = sizeof(sub);
    s.n = 0;
    if (pb_ffield(&s, 1, ip_from_str(c->src_ip)) ||
        (c->src_mac_len &&
         pb_lfield(&s, 2, c->src_mac, c->src_mac_len)) ||
        pb_vfield(&s, 3, c->src_udp_port))
        return -1;
    if (pb_lfield(&o, 2, sub, s.n))
        return -1;

    /* 3..5: фиксированные адреса */
    if (pb_ffield(&o, 3, ip_from_str(c->eth1_ip)) ||
        pb_ffield(&o, 4, ip_from_str(c->eth2_ip)) ||
        pb_ffield(&o, 5, ip_from_str(c->mask_ip)))
        return -1;

    /* 6: server */
    s.n = 0;
    if (pb_ffield(&s, 1, ip_from_str(c->srv_ip)) ||
        pb_vfield(&s, 2, c->srv_data_port) ||
        pb_vfield(&s, 3, c->srv_wg_port) ||
        (c->srv_key_len &&
         pb_lfield(&s, 4, c->srv_wg_pub_key, c->srv_key_len)))
        return -1;
    if (pb_lfield(&o, 6, sub, s.n))
        return -1;

    /* 7: flow (писатель python: mtu пишется ВСЕГДА, pps — только ненулевой) */
    s.n = 0;
    if (pb_vfield(&s, 1, c->flow_mtu))
        return -1;
    if (c->flow_pps_limit && pb_vfield(&s, 2, c->flow_pps_limit))
        return -1;
    if (pb_lfield(&o, 7, sub, s.n))
        return -1;

    /* 8: mode (флаги пишутся только когда true; оба false = пустое LEN-0) */
    s.n = 0;
    if (c->passthrough_enabled && pb_vfield(&s, 1, 1))
        return -1;
    if (c->dev_mode && pb_vfield(&s, 2, 1))
        return -1;
    if (pb_lfield(&o, 8, sub, s.n))
        return -1;

    if (o.n > GWCFG_MAX_PAYLOAD)
        return -1;
    return (int)o.n;
}

/* ---------- encode: ConfigResponse ---------- */

int gwcfg_encode_response(uint8_t *out, size_t cap, uint32_t status,
                          const uint8_t *pub_key, size_t pub_len,
                          const uint8_t *fingerprint, uint32_t crc,
                          const char *build_id)
{
    pb_buf o = {out, cap, 0};
    if (pb_vfield(&o, 1, status))
        return -1;
    /* № 70: длина pub ЯВНО (было захардкожено 32 — 33-й байт K_pub_GS
     * молча терялся; поймано живой сессией: СШ не мог декодировать точку) */
    if (pub_key && pub_len && pb_lfield(&o, 2, pub_key, pub_len))
        return -1;
    if (fingerprint && pb_lfield(&o, 3, fingerprint, 8))
        return -1;
    if (pb_ffield(&o, 4, crc))
        return -1;
    if (build_id && build_id[0]) {
        size_t n = 0;
        while (build_id[n])
            n++;
        if (pb_lfield(&o, 5, (const uint8_t *)build_id, n))
            return -1;
    }
    return (int)o.n;
}

/* ---------- кадр Socket 7 ---------- */

void gwcfg_frame_init(gwcfg_frame_t *f)
{
    f->plen = 0;
    f->got = 0;
    f->stage = 0;
}

int gwcfg_frame_feed(gwcfg_frame_t *f, const uint8_t *d, size_t n,
                     const uint8_t **payload, size_t *plen)
{
    while (n) {
        size_t want, take, k;
        uint8_t *dst;
        if (f->stage == 0) {
            dst = f->hdr + f->got;
            want = 4u - f->got;
        } else if (f->stage == 1) {
            dst = f->pay + f->got;
            want = (size_t)f->plen - f->got;
        } else {
            dst = f->crcb + f->got;
            want = 4u - f->got;
        }
        take = (n < want) ? n : want;
        for (k = 0; k < take; k++)
            dst[k] = d[k];
        d += take;
        n -= take;
        f->got = (uint16_t)(f->got + take);
        if (take < want)
            return GWCFG_FRAME_MORE;     /* стадия ещё не дополнена */

        if (f->stage == 0) {
            f->plen = (uint16_t)(rd_le32(f->hdr) & 0xFFFFu);
            if (rd_le32(f->hdr) == 0 || rd_le32(f->hdr) > GWCFG_MAX_PAYLOAD)
                return GWCFG_FRAME_BAD;  /* len u32: >1024 или 0 */
            f->got = 0;
            f->stage = 1;
        } else if (f->stage == 1) {
            f->got = 0;
            f->stage = 2;
        } else {
            if (rd_le32(f->crcb) != gwcfg_crc32(f->pay, f->plen))
                return GWCFG_FRAME_BAD;
            *payload = f->pay;
            *plen = f->plen;
            return GWCFG_FRAME_DONE;
        }
    }
    return GWCFG_FRAME_MORE;
}

int gwcfg_frame_build(uint8_t *out, size_t cap,
                      const uint8_t *payload, size_t len)
{
    if (!len || len > GWCFG_MAX_PAYLOAD || cap < len + 8)
        return -1;
    wr_le32(out, (uint32_t)len);
    {
        size_t k;
        for (k = 0; k < len; k++)
            out[4 + k] = payload[k];
        wr_le32(out + 4 + len, gwcfg_crc32(payload, len));
    }
    return (int)(len + 8);
}

