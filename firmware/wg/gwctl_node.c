/*
 * gwctl_node.c — протокольное ядро gwctl на МК (№ 66). Зеркало поведения
 * gateway_emu (_gwctl_loop/_gwctl_on_msg, № 60); правило эха seq — № 60.
 */
#include "gwctl_node.h"

static gwctl_node_cfg_t s_cfg;
static gwctl_node_stats_t s_st;
static uint32_t s_seq;              /* собственный счётчик периодики */
static uint32_t s_last_hello_ms;
static uint32_t s_last_tel_ms;
static uint32_t s_buf_kb;
static char s_ack_crcs[9];          /* crc32 строкой для ACK */
static int64_t s_pong_t;            /* echo из CMD_PING */

uint32_t gwctl_node_buffer_kb(void) { return s_buf_kb; }
const gwctl_node_stats_t *gwctl_node_stats(void) { return &s_st; }

void gwctl_node_init(const gwctl_node_cfg_t *cfg, uint32_t now_ms)
{
    s_cfg = *cfg;
    s_seq = 0;
    s_last_hello_ms = now_ms;       /* первый HELLO через полный период */
    s_last_tel_ms = now_ms;
    s_buf_kb = cfg->buffer_kb;
    s_st.hello_sent = 0;
    s_st.telemetry_sent = 0;
    s_st.cmds_rx = 0;
    s_st.replies_sent = 0;
    s_st.reconfig_ok = 0;
    s_st.reconfig_deny = 0;
}

/* № 70-M3: режим приходит из применённого конфига (см. gw_ctrl_hook_poll). */
void gwctl_node_set_mode(uint8_t dev_mode, uint8_t passthrough_enabled)
{
    s_cfg.dev_mode = dev_mode;
    s_cfg.passthrough_enabled = passthrough_enabled;
}

/* u32 -> 8 hex-символов lowercase (стринг cfg_crc32 как в эмуляторе). */
static void crc_to_hex(uint32_t v, char out[9])
{
    static const char D[] = "0123456789abcdef";
    int i;
    for (i = 0; i < 8; i++)
        out[i] = D[(v >> (28 - 4 * i)) & 0xFu];
    out[8] = 0;
}

static int build_frame(uint8_t *out, size_t cap, uint8_t type, uint32_t seq,
                       int (*fill)(gwctl_json_t *))
{
    uint8_t json[512];
    gwctl_json_t j;
    int jn = gwctl_json_begin(&j, json, sizeof(json));
    if (jn < 0 || fill(&j) != 0)
        return -1;
    jn = gwctl_json_end(&j);
    if (jn < 0)
        return -1;
    return gwctl_build(out, cap, type, seq, json, (size_t)jn);
}

/* ---------- периодика ---------- */

static int fill_hello(gwctl_json_t *j)
{
    char crcs[9];
    crc_to_hex(s_cfg.cfg_crc(), crcs);
    return gwctl_json_add_str(j, "fw", s_cfg.fw) ||
           gwctl_json_add_str(j, "cfg_crc32", crcs) ||
           gwctl_json_add_int(j, "uptime_s", (int64_t)s_cfg.uptime_s()) ||
           gwctl_json_add_int(j, "dev_mode", s_cfg.dev_mode) ||
           gwctl_json_add_int(j, "passthrough_enabled",
                              s_cfg.passthrough_enabled);
}

static int fill_telemetry(gwctl_json_t *j)
{
    uint32_t rx, tx, drop, used;
    s_cfg.counters(&rx, &tx, &drop, &used);
    return gwctl_json_add_int(j, "rx", rx) ||
           gwctl_json_add_int(j, "tx", tx) ||
           gwctl_json_add_int(j, "drop", drop) ||
           gwctl_json_add_int(j, "buffer_kb", s_buf_kb) ||
           gwctl_json_add_int(j, "buffer_used", used) ||
           gwctl_json_add_int(j, "busy_pct_x10", s_cfg.busy_pct_x10()) ||
           gwctl_json_add_int(j, "bitrate_kbps_x10",
                              s_cfg.bitrate_kbps_x10());
}

int gwctl_node_tick(uint32_t now_ms, uint8_t *out, size_t cap)
{
    int r;
    if ((uint32_t)(now_ms - s_last_hello_ms) >= GWCTL_HELLO_PERIOD_MS) {
        s_last_hello_ms = now_ms;
        s_seq++;
        r = build_frame(out, cap, GWCTL_T_HELLO, s_seq, fill_hello);
        if (r > 0)
            s_st.hello_sent++;
        return r;                   /* длина кадра или -1 */
    }
    if ((uint32_t)(now_ms - s_last_tel_ms) >= GWCTL_TELEMETRY_PERIOD_MS) {
        s_last_tel_ms = now_ms;
        s_seq++;
        r = build_frame(out, cap, GWCTL_T_TELEMETRY, s_seq, fill_telemetry);
        if (r > 0)
            s_st.telemetry_sent++;
        return r;
    }
    return 0;
}

/* ---------- команды ---------- */

static int64_t s_ack_cmd_seq;       /* ЭХО seq команды (правило № 60) */
static int s_ack_ok;
static uint32_t s_ack_status;

/* Мини-сканер: целое значение числового ключа в JSON (без рекурсии). */
static int json_int_key(const uint8_t *d, size_t n, const char *key,
                        int64_t *out)
{
    size_t klen = 0, i, k;
    while (key[klen])
        klen++;
    for (i = 0; i + klen + 2 < n; i++) {
        if (d[i] != '"')
            continue;
        for (k = 0; k < klen; k++)
            if (d[i + 1 + k] != (uint8_t)key[k])
                break;
        if (k != klen || d[i + 1 + klen] != '"')
            continue;
        i += klen + 2;
        while (i < n && (d[i] == ' ' || d[i] == ':'))
            i++;
        if (i >= n || d[i] < '0' || d[i] > '9')
            return -1;
        {
            int64_t v = 0;
            while (i < n && d[i] >= '0' && d[i] <= '9') {
                v = v * 10 + (d[i] - '0');
                i++;
            }
            *out = v;
            return 0;
        }
    }
    return -1;
}

/* ---------- полезные нагрузки ответов ---------- */

static int fill_ack(gwctl_json_t *j)
{
    if (gwctl_json_add_int(j, "ok", s_ack_ok))
        return -1;
    if (s_ack_ok)
        return gwctl_json_add_str(j, "crc32", s_ack_crcs) ||
               gwctl_json_add_int(j, "cmd_seq", s_ack_cmd_seq);
    return gwctl_json_add_int(j, "status", s_ack_status) ||
           gwctl_json_add_int(j, "cmd_seq", s_ack_cmd_seq);
}

static int fill_status(gwctl_json_t *j)
{
    uint32_t rx, tx, drop, used;
    char crcs[9];
    crc_to_hex(s_cfg.cfg_crc(), crcs);
    s_cfg.counters(&rx, &tx, &drop, &used);
    return gwctl_json_add_str(j, "fw", s_cfg.fw) ||
           gwctl_json_add_int(j, "uptime_s", (int64_t)s_cfg.uptime_s()) ||
           gwctl_json_add_int(j, "rx", rx) ||
           gwctl_json_add_int(j, "tx", tx) ||
           gwctl_json_add_int(j, "drop", drop) ||
           gwctl_json_add_int(j, "buffer_kb", s_buf_kb) ||
           gwctl_json_add_int(j, "buffer_used", used) ||
           gwctl_json_add_str(j, "cfg_crc32", crcs) ||
           gwctl_json_add_int(j, "dev_mode", s_cfg.dev_mode) ||
           gwctl_json_add_int(j, "passthrough_enabled",
                              s_cfg.passthrough_enabled);
}

static int fill_pong(gwctl_json_t *j)
{
    return gwctl_json_add_int(j, "echo", s_pong_t);
}

int gwctl_node_on_frame(const gwctl_frame_t *fr, uint8_t *out, size_t cap)
{
    int64_t t;
    if (!fr)
        return 0;
    switch (fr->type) {
    case GWCTL_T_CMD_PING:
        /* эму: {"echo": payload.get("t")}; нет/битый JSON -> 0 (без null) */
        t = 0;
        if (fr->json_len &&
            json_int_key(fr->json, fr->json_len, "t", &s_pong_t) == 0)
            t = s_pong_t;
        else
            s_pong_t = 0;
        (void)t;
        s_ack_cmd_seq = fr->seq;
        s_st.cmds_rx++;
        s_st.replies_sent++;
        return build_frame(out, cap, GWCTL_T_PONG, fr->seq, fill_pong);
    case GWCTL_T_CMD_STATUS:
        s_ack_cmd_seq = fr->seq;
        s_st.cmds_rx++;
        s_st.replies_sent++;
        return build_frame(out, cap, GWCTL_T_STATUS, fr->seq, fill_status);
    case GWCTL_T_CMD_RECONFIG:
        s_ack_cmd_seq = fr->seq;
        s_st.cmds_rx++;
        /* только buffer_kb; ключ dev_mode -> запрет возврата в CONFIG */
        if (fr->json_len &&
            json_int_key(fr->json, fr->json_len, "dev_mode", &t) == 0) {
            s_ack_ok = 0;
            s_ack_status = 5u;  /* сервисная процедура с физдоступом (№ 60) */
            s_st.reconfig_deny++;
            s_st.replies_sent++;
            return build_frame(out, cap, GWCTL_T_ACK, fr->seq, fill_ack);
        }
        if (fr->json_len == 0 ||
            json_int_key(fr->json, fr->json_len, "buffer_kb", &t) ||
            t < 1 || t > 16) {
            s_ack_ok = 0;
            s_ack_status = 2u;  /* кривой патч (=ValueError в эмуляторе) */
            s_st.reconfig_deny++;
        } else {
            s_buf_kb = (uint32_t)t;
            s_ack_ok = 1;
            crc_to_hex(s_cfg.cfg_crc(), s_ack_crcs);
            s_st.reconfig_ok++;
        }
        s_st.replies_sent++;
        return build_frame(out, cap, GWCTL_T_ACK, fr->seq, fill_ack);
    default:
        return 0;               /* не команда — молча (периодика от ядра) */
    }
}
