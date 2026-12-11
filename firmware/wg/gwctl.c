/*
 * gwctl.c — C-реализация канала управления внутри WG-туннеля (№ 62).
 * Зеркально server/gwctl.py; правила вердиктов проверяет кросс-тест
 * tests/test_gwctl.c + server/tools_gwctl_cross.py.
 */
#include "gwctl.h"

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t rd16(const uint8_t *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static void wr32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xFF);
    p[1] = (uint8_t)((v >> 8) & 0xFF);
    p[2] = (uint8_t)((v >> 16) & 0xFF);
    p[3] = (uint8_t)((v >> 24) & 0xFF);
}

static void wr16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xFF);
    p[1] = (uint8_t)((v >> 8) & 0xFF);
}

static size_t s_len(const char *s)
{
    size_t n = 0;
    while (s && s[n])
        n++;
    return n;
}

int gwctl_parse(const uint8_t *d, size_t n, gwctl_frame_t *o)
{
    uint16_t ln;
    if (!d || n < GWCTL_HDR_SIZE)
        return -1;
    if (d[0] != (uint8_t)GWCTL_MARK || d[1] != GWCTL_VERSION)
        return -1;                      /* = is_ctl + ver в python */
    ln = rd16(d + 7);
    if (ln > GWCTL_MAX_JSON)
        return -1;
    if ((size_t)GWCTL_HDR_SIZE + ln != n)
        return -1;                      /* несовпавшая длина -> None */
    o->type = d[2];
    o->seq = rd32(d + 3);
    o->json = d + GWCTL_HDR_SIZE;
    o->json_len = ln;
    return 0;
}

int gwctl_build(uint8_t *out, size_t cap, uint8_t type, uint32_t seq,
                const uint8_t *json, size_t json_len)
{
    size_t need = GWCTL_HDR_SIZE + json_len;
    size_t k;
    if (json_len > GWCTL_MAX_JSON || cap < need)
        return -1;
    out[0] = (uint8_t)GWCTL_MARK;
    out[1] = GWCTL_VERSION;
    out[2] = type;
    wr32(out + 3, seq);
    wr16(out + 7, (uint16_t)json_len);
    for (k = 0; k < json_len; k++)
        out[GWCTL_HDR_SIZE + k] = json[k];
    return (int)need;
}

/* ---------- мини-конструктор JSON ---------- */

static int jput(gwctl_json_t *j, const char *s, size_t n)
{
    size_t k;
    if (j->n + n > j->cap)
        return -1;                      /* переполнение: буфер инвалид */
    for (k = 0; k < n; k++)
        j->b[j->n + k] = (uint8_t)s[k];
    j->n += n;
    return 0;
}

static int jsep(gwctl_json_t *j)
{
    if (!j->first && jput(j, ",", 1))
        return -1;
    j->first = 0;
    return 0;
}

int gwctl_json_begin(gwctl_json_t *j, uint8_t *buf, size_t cap)
{
    j->b = buf;
    j->cap = cap;
    j->n = 0;
    j->first = 1;
    return jput(j, "{", 1);
}

int gwctl_json_add_int(gwctl_json_t *j, const char *key, int64_t v)
{
    char num[22];
    int dn = 0, i;
    uint64_t u;
    if (jsep(j) || jput(j, "\"", 1) ||
        jput(j, key, s_len(key)) || jput(j, "\":", 2))
        return -1;
    if (v < 0) {
        if (jput(j, "-", 1))
            return -1;
        u = (uint64_t)(-(v + 1)) + 1u;  /* INT64_MIN безопасно */
    } else {
        u = (uint64_t)v;
    }
    do {
        num[dn++] = (char)('0' + (int)(u % 10u));
        u /= 10u;
    } while (u);
    for (i = 0; i < dn; i++) {
        char c = num[dn - 1 - i];
        if (jput(j, &c, 1))
            return -1;
    }
    return 0;
}

int gwctl_json_add_str(gwctl_json_t *j, const char *key, const char *v)
{
    size_t i, n;
    if (jsep(j) || jput(j, "\"", 1) ||
        jput(j, key, s_len(key)) || jput(j, "\":\"", 3))
        return -1;
    n = s_len(v);
    for (i = 0; i < n; i++) {
        char c = v[i];
        if (c == '"' || c == '\\') {
            char esc = '\\';
            if (jput(j, &esc, 1))
                return -1;
        }
        if (jput(j, &c, 1))
            return -1;
    }
    return jput(j, "\"", 1);
}

int gwctl_json_end(gwctl_json_t *j)
{
    if (jput(j, "}", 1))
        return -1;
    return (int)j->n;
}
