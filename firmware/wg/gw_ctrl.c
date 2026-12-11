/*
 * gw_ctrl.c — TCP-сервер конфиг-канала на Socket 7 (ETH2, № 65).
 * Зависимости: gwcfg.{h,c} (кодек/кадр, № 59), ioLibrary socket API,
 * board_set_active_w5500() из main.c. Freestanding, без malloc.
 * № 69: конфиг персистится в eFlash-слоты (slots.{h,c}, slots_eflash.c);
 * при старте gw_ctrl_init восстанавливает последний сохранённый конфиг.
 */
#include "gw_ctrl.h"
#include "gwcfg.h"
#include "slots.h"
#include "keypair.h"
#include "streebog.h"
#include "version.h"
#include "socket.h"

/* флаг включается только из main.c через -DGW_CTRL=1; без него модуль
 * не линкуется в образ (CSRC добавляет Makefile) */
void board_set_active_w5500(uint8_t chip_id);
#if defined(GW_WDT) && GW_WDT
/* № 75: кормление WDT перед отложенной eFlash-записью слотов (main.c).
 * erase+program+verify 2 КБ слотов заведомо < таймаута WDT0 (~1.3 с),
 * но перезарядка прямо перед записью даёт полный бюджет на операцию. */
void board_wdt_reload(void);
#endif

static gw_ctrl_stats_t s_st;
static gwcfg_frame_t s_frame;
static gwcfg_cfg_t s_cfg;
static uint32_t s_cfg_crc;
static uint8_t s_opened;        /* listen() уже вызван для текущего цикла */
static uint8_t s_in_conn;       /* внутри ESTABLISHED (для счёта accept) */
static uint8_t s_listen_try;    /* № 68: сокет создан, listen ещё не принят */
static uint8_t s_operational;   /* применён dev_mode=false: канал закрыт */

static const char BUILD_ID[] = GW_BUILD_ID;   /* по-сборочно (version.h) */
static uint32_t s_slot_seq;     /* № 69: seq последней записи в слотах */

/* № 69: геометрия слотов — хвост main array (см. slots.h). № 71: ключ и
 * конфиг живут в ОДНОМ рекорде (запись ключа стирала бы конфиг иначе). */
#define SLOT_AREA_BASE  0xA003F000u
#define SLOT_SIZE       1024u
#define SLOT_CNT        2u
extern const gw_flash_ops *gw_slots_eflash_ops(void);

/* № 71: ключевая пара МК + её отпечаток (для ConfigResponse) */
static gw_keypair_t s_kp;
static uint8_t s_fp8[8];

/* № 71: временный источник энтропии — джиттер cycle CSR (16 дельт через
 * переменные паузы, свёртка Стрибогом). Аппаратный TRNG в SDK не найден
 * (key_management.md разд. 6) — заменить при появлении. */
static uint32_t kp_rdcycle(void)
{
    uint32_t c;
    __asm__ volatile("csrr %0, cycle" : "=r"(c));
    return c;
}

static void board_entropy32(uint8_t out[32])
{
    uint8_t pool[128];
    uint32_t prev = kp_rdcycle();
    for (int i = 0; i < 16; i++) {
        volatile uint32_t sink = 0;     /* пауза переменной длины */
        uint32_t c, d = 0;
        for (int k = 0; k <= i; k++)
            sink += kp_rdcycle();
        c = kp_rdcycle();
        d = c - prev;
        prev = c;
        pool[8 * i + 0] = (uint8_t)(c);
        pool[8 * i + 1] = (uint8_t)(c >> 8);
        pool[8 * i + 2] = (uint8_t)(c >> 16);
        pool[8 * i + 3] = (uint8_t)(c >> 24);
        pool[8 * i + 4] = (uint8_t)(d);
        pool[8 * i + 5] = (uint8_t)(d >> 8);
        pool[8 * i + 6] = (uint8_t)(d >> 16);
        pool[8 * i + 7] = (uint8_t)(d >> 24);
        (void)sink;
    }
    streebog(32, pool, sizeof(pool), out);
}

uint32_t gw_ctrl_slot_seq(void) { return s_slot_seq; }

/* № 70-M3: отложенная eFlash-запись конфига (см. gw_ctrl.h) */
static gw_ctrl_idle_fn s_idle_fn;
static uint8_t  s_pend_rec[GW_SLOT_MAXLEN];
static uint16_t s_pend_len;
static uint32_t s_pend_seq;
static uint8_t  s_pend_valid;

void gw_ctrl_set_idle_fn(gw_ctrl_idle_fn fn) { s_idle_fn = fn; }


uint32_t gw_ctrl_cfg_crc(void) { return s_cfg_crc; }
const gw_ctrl_stats_t *gw_ctrl_stats(void) { return &s_st; }

/* № 70: акцессоры для wg_link (конфиг/пара/энтропия) */
const gwcfg_cfg_t *gw_ctrl_cfg(void) { return &s_cfg; }
const gw_keypair_t *gw_ctrl_keypair(void) { return &s_kp; }
void gw_ctrl_entropy32(uint8_t out[32]) { board_entropy32(out); }

void gw_ctrl_init(void)
{
    board_set_active_w5500(2);
    s_opened = 0;
    s_operational = 0;
    gwcfg_frame_init(&s_frame);
    s_kp.have = 0;
    /* № 69/71: восстановление ЕДИНОГО рекорда [kp 65 Б]+[raw pb] из слотов.
     * Легаси-рекорд v14 (без kp-префикса) тоже валиден: конфиг восстановим,
     * пара сгенерируется ниже. Ошибка слотов не блокирует канал: просто
     * работаем с дефолтами ОЗУ. */
    {
        gw_slots_cfg sc = { SLOT_AREA_BASE, SLOT_SIZE, (int)SLOT_CNT,
                            gw_slots_eflash_ops() };
        static uint8_t blob[GW_SLOT_MAXLEN];
        const uint8_t *pb;
        size_t pbl;
        uint32_t seq;
        uint16_t len;
        if (gw_slots_pick(&sc, NULL, &seq, blob, &len) == 0 &&
            gwkp_record_parse(blob, len, &s_kp, &pb, &pbl) == 0 &&
            gwcfg_decode_config(pb, pbl, &s_cfg) == GWCFG_OK) {
            s_st.slot_reads++;
            s_slot_seq = seq;
            if (s_kp.have)
                s_st.kp_restored++;
        }
        /* № 71: пары нет (пустые слоты/легаси/порча) — генерируем из
         * джиттера; персистенция — вместе со следующим apply конфига
         * (рекорд единый, до первого apply пара живёт только в ОЗУ) */
        if (!s_kp.have) {
            if (gw_keypair_generate(board_entropy32, &s_kp) == 0)
                s_st.kp_generated++;
            else
                s_st.kp_errors++;
        }
    }
    if (s_kp.have)
        gwkp_fingerprint(&s_kp, s_fp8);   /* отпечаток для ConfigResponse */
}

/* Разбор и применение одного валидного кадра; ответ -> out. */
static int handle_config(const uint8_t *pay, size_t plen,
                         uint8_t *out, size_t cap)
{
    int rc = gwcfg_decode_config(pay, plen, &s_cfg);
    uint32_t status;
    if (rc == GWCFG_OK) {
        s_cfg_crc = gwcfg_crc32(pay, plen);
        s_st.decode_ok++;
        s_st.applied++;
        /* № 69/71: персистенция — ЕДИНЫЙ рекорд [kp]+[raw pb] в eFlash.
         * seq монотонный относительно последней записи; отказ записи не
         * валит ответ (конфиг остаётся действующим в ОЗУ, ошибка видна
         * в телеметрии). Если pb+kp не влезает в лимит слота — пишем
         * легаси-рекорд без kp (пара перегенерируется при перезагрузке). */
        {
            /* № 70-M3: eFlash-запись УБРАНА из горячего пути (клин живой
             * платы 05.12: persist при активном медиа вешал чип). Рекорд
             * готовим здесь, пишем в gw_ctrl_poll при простое Data Plane. */
            static uint8_t rec[GW_SLOT_MAXLEN];
            size_t rlen = 0;
            uint32_t nseq = s_slot_seq + 1u;
            if (gwkp_record_build(&s_kp, pay, plen, rec, sizeof(rec),
                                  &rlen) != 0)
                rlen = 0;
            if (!rlen &&
                gwkp_record_build(NULL, pay, plen, rec, sizeof(rec),
                                  &rlen) == 0)
                s_st.kp_errors++;    /* пара не поместилась в рекорд */
            if (rlen) {
                memcpy(s_pend_rec, rec, rlen);
                s_pend_len = (uint16_t)rlen;
                s_pend_seq = nseq;
                s_pend_valid = 1u;
            } else {
                s_st.slot_errors++;
            }
        }
        status = GWCFG_OK;
    } else {
        s_st.decode_bad++;
        status = (uint32_t)rc;  /* 1 = версия, 2 = формат (зеркало АРМ) */
    }
    /* № 71: ConfigResponse теперь несёт K_pub_GW + отпечаток (33+8 Б pb);
     * № 70: длина pub ЯВНО — GWKP_PUB_LEN (было 32, хвост терялся) */
    return gwcfg_encode_response(out, cap, status,
                                 s_kp.have ? s_kp.pub33 : NULL,
                                 s_kp.have ? GWKP_PUB_LEN : 0u,
                                 s_kp.have ? s_fp8 : NULL,
                                 s_cfg_crc, BUILD_ID);
}

/* № 67: ответы уходят КАДРИРОВАННЫМИ (спека config_formats 3.2:
 * [len u32 LE][pb][crc32 u32 LE]). Прежний сырой send() пойман первой
 * живой приёмкой платы (АРМ-деframer ждал хвост и падал по таймауту). */
static int send_framed(uint8_t *resp, size_t cap, int rl)
{
    uint8_t fr[8 + GWCFG_MAX_PAYLOAD];
    int fl;
    if (rl <= 0) return -1;
    if ((size_t)rl > GWCFG_MAX_PAYLOAD) return -1;
    fl = gwcfg_frame_build(fr, sizeof(fr), resp, (size_t)rl);
    if (fl <= 0) return -1;
    return send(GW_CTRL_SN, fr, (uint16_t)fl);
}

void gw_ctrl_poll(void)
{
    uint8_t sr;
    /* № 70-M3: отложенная eFlash-запись — только в простое Data Plane
     * (s_idle_fn от main.c). Выполняется и при operational-канале. */
    if (s_pend_valid && (s_idle_fn == NULL || s_idle_fn())) {
        gw_slots_cfg sc = { SLOT_AREA_BASE, SLOT_SIZE, (int)SLOT_CNT,
                            gw_slots_eflash_ops() };
#if defined(GW_WDT) && GW_WDT
        board_wdt_reload();     /* № 75: полный бюджет WDT0 на запись слотов */
#endif
        if (gw_slots_write(&sc, s_pend_seq, s_pend_rec, s_pend_len) == 0) {
            s_st.slot_saves++;
            s_slot_seq = s_pend_seq;
        } else {
            s_st.slot_errors++;
        }
        s_pend_valid = 0;
    }
    if (s_operational)
        return;                 /* канал закрыт до power cycle (№ 60) */
    board_set_active_w5500(2);
    sr = getSn_SR(GW_CTRL_SN);
    if (sr == SOCK_CLOSED) {
        if (s_opened || s_in_conn || s_listen_try) {
            s_opened = 0;
            s_in_conn = 0;
            s_listen_try = 0;
            gwcfg_frame_init(&s_frame);
        }
        /* № 68: если socket() отказывает N раз подряд — жёсткий close()
         * и повтор (самовосстановление при клинье регистра) */
        if (socket(GW_CTRL_SN, Sn_MR_TCP, GW_CTRL_PORT, 0x00) != GW_CTRL_SN) {
            s_st.open_fails++;  /* № 68: счёт отказов socket() */
            if ((s_st.open_fails & 0xFFu) == 0u)
                close(GW_CTRL_SN);  /* периодический жёсткий сброс */
            return;
        }
        s_listen_try = 1;       /* сокет создан (SOCK_INIT): слушать ниже */
        return;
    }
    if (sr == SOCK_INIT) {
        /* № 68: listen() мог отказать один раз при гонке инициализации
         * после power cycle — прежний код навсегда застревал здесь.
         * Повторяем listen() каждый проход, пока W5500 не перейдёт в
         * SOCK_LISTEN (запись команды в SOCK_INIT идемпотентна). */
        if (listen(GW_CTRL_SN) == SOCK_OK) {
            s_listen_try = 0;
            s_opened = 1;
        } else {
            s_st.listen_fails++;
            if ((s_st.listen_fails & 0xFFu) == 0u)
                close(GW_CTRL_SN);  /* жёсткий рестарт сокета */
        }
        return;
    }
    if (sr == SOCK_ESTABLISHED) {
        uint8_t buf[256];
        const uint8_t *pay;
        size_t plen;
        int16_t n;
        if (!s_in_conn) {
            s_in_conn = 1;
            s_st.conn_opens++;
        }
        for (;;) {
            uint16_t rsr = getSn_RX_RSR(GW_CTRL_SN);
            if (rsr == 0)
                break;
            if (rsr > sizeof(buf))
                rsr = sizeof(buf);
            n = recv(GW_CTRL_SN, buf, rsr);
            if (n <= 0)
                break;
            {
                int fr = gwcfg_frame_feed(&s_frame, buf, (size_t)n,
                                          &pay, &plen);
                if (fr == GWCFG_FRAME_BAD) {
                    uint8_t resp[128];
                    int rl;
                    s_st.frames_bad++;
                    gwcfg_frame_init(&s_frame);
                    rl = gwcfg_encode_response(resp, sizeof(resp),
                                               GWCFG_BAD_FORMAT,
                                               NULL, 0u, NULL, 0u, BUILD_ID);
                    if (rl > 0)
                        send_framed(resp, sizeof(resp), rl);
                    s_st.tx_responses++;
                    continue;
                }
                if (fr == GWCFG_FRAME_DONE) {
                    uint8_t resp[128];
                    int rl;
                    s_st.frames_ok++;
                    rl = handle_config(pay, plen, resp, sizeof(resp));
                    if (rl > 0)
                        send_framed(resp, sizeof(resp), rl);
                    s_st.tx_responses++;
                    gwcfg_frame_init(&s_frame);
                    if (s_cfg.dev_mode == 0u) {
                        /* боевой режим: закрываем канал насовсем */
                        disconnect(GW_CTRL_SN);
                        s_operational = 1;
                        s_st.closed_operational++;
                        return;
                    }
                }
            }
        }
        return;
    }
    if (sr == SOCK_CLOSE_WAIT) {
        disconnect(GW_CTRL_SN);
        close(GW_CTRL_SN);
        s_opened = 0;
        s_in_conn = 0;
        gwcfg_frame_init(&s_frame);
    }
}
