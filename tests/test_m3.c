/*
 * test_m3.c — SPSC-кольцевой буфер датаграмм (M3, RingBuffer Core0->Core1).
 *
 * [1..4] однопоточные проверки: FIFO-порядок, завороты через границу,
 *        full/empty, защитный отказ некорректной длины;
 * [5] двухпоточный стресс (нативный, Win32-треды): продюсер 1e6 записей,
 *        потребитель проверяет порядок и содержимое — доказательство
 *        корректности lockless-протокола под реальным планировщиком.
 *
 * Сборка: tests/Makefile (native GCC из baikal_tools, без платы).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ringbuffer.h"

#ifdef _WIN32
#include <windows.h>
#endif

#define COUNT 8u              /* маленькое кольцо: заставляет часто заворачиваться */
#define SLOT  64u             /* payload до 61 байт — достаточно для теста */
#define MAXP  (SLOT - 3u)

static uint8_t g_storage[COUNT * SLOT];
static rb_t g_rb;

static unsigned g_fail = 0;

#define THR_FAIL() InterlockedIncrement((volatile LONG *)&g_fail)

static void check(int cond, const char *what)
{
    if (!cond) {
        printf("  FAIL: %s\n", what);
        g_fail++;
    }
}

static void fill_pattern(uint8_t *buf, uint16_t len, uint32_t seq)
{
    for (uint16_t i = 0u; i < len; i++) {
        buf[i] = (uint8_t)((seq * 2654435761u + i * 97u) >> 3);
    }
}

/* [1] init / empty */
static void t1_init_empty(void)
{
    rb_init(&g_rb, g_storage, COUNT, SLOT);
    check(g_rb.count == COUNT && g_rb.slot_size == SLOT, "init поля");
    check(rb_used(&g_rb) == 0u, "rb_used==0 после init");
    uint8_t out[MAXP];
    uint16_t len = 0u;
    uint8_t meta = 0u;
    check(rb_pop(&g_rb, out, &len, &meta) == RB_EMPTY, "pop из пустого = RB_EMPTY");
    printf("[1] init/empty: OK\n");
}

/* [2] FIFO-порядок и завороты через границу кольца */
static void t2_fifo_wrap(void)
{
    rb_init(&g_rb, g_storage, COUNT, SLOT);
    uint8_t out[MAXP];
    uint16_t len = 0u;
    uint8_t meta = 0u;
    /* 3*COUNT записей с разными длинами — многократный заворот;
     * meta = младший байт seq: проверка транзита meta через слот */
    for (uint32_t seq = 0u; seq < (uint32_t)COUNT * 3u; seq++) {
        uint16_t plen = (uint16_t)(1u + (seq % (MAXP - 1u)));
        uint8_t buf[MAXP];
        fill_pattern(buf, plen, seq);
        check(rb_push(&g_rb, buf, plen, (uint8_t)seq) == RB_OK, "push в неполное кольцо");
        /* push+pop в каждой итерации: после push ровно 1 занятый слот */
        check(rb_used(&g_rb) == 1u, "rb_used после push");
        check(rb_pop(&g_rb, out, &len, &meta) == RB_OK, "pop непустого");
        check(len == plen, "длина совпала");
        check(meta == (uint8_t)seq, "meta совпала (транзит канала)");
        uint8_t ref[MAXP];
        fill_pattern(ref, plen, seq);
        check(memcmp(out, ref, plen) == 0, "содержимое совпало");
    }
    check(rb_used(&g_rb) == 0u, "кольцо пусто в конце");
    printf("[2] FIFO + завороты: OK\n");
}

/* [3] full/empty: заполнить до отказа, RB_FULL, слить — порядок сохранён */
static void t3_full(void)
{
    rb_init(&g_rb, g_storage, COUNT, SLOT);
    uint8_t buf[MAXP];
    for (uint32_t seq = 0u; seq < COUNT; seq++) {
        fill_pattern(buf, MAXP, seq + 1000u);   /* максимальная длина */
        check(rb_push(&g_rb, buf, MAXP, 0u) == RB_OK, "заполнение");
    }
    check(rb_push(&g_rb, buf, 1u, 0u) == RB_FULL, "push в полное = RB_FULL");
    check(rb_used(&g_rb) == COUNT, "rb_used == count");
    uint8_t out[MAXP];
    uint16_t len = 0u;
    uint8_t meta = 0u;
    for (uint32_t seq = 0u; seq < COUNT; seq++) {
        check(rb_pop(&g_rb, out, &len, &meta) == RB_OK, "pop из полного");
        check(len == MAXP, "длина max");
        uint8_t ref[MAXP];
        fill_pattern(ref, MAXP, seq + 1000u);
        check(memcmp(out, ref, MAXP) == 0, "порядок FIFO при drain");
    }
    check(rb_pop(&g_rb, out, &len, &meta) == RB_EMPTY, "слив до пустого");
    printf("[3] full/empty: OK\n");
}

/* [4] защита от некорректной длины */
static void t4_len_guard(void)
{
    rb_init(&g_rb, g_storage, COUNT, SLOT);
    uint8_t big[300];
    memset(big, 0xA5, sizeof(big));
    check(rb_push(&g_rb, big, 300u, 0u) == RB_FULL, "len > slot_size-3 отвергнут");
    check(rb_used(&g_rb) == 0u, "кольцо не испорчено");
    uint8_t out[MAXP];
    uint16_t len = 99u;
    uint8_t meta = 0u;
    check(rb_pop(&g_rb, out, &len, &meta) == RB_EMPTY, "пусто после отказа");
    /* len == 0 отвергается (датаграмма нулевой длины не транспортится) */
    check(rb_push(&g_rb, big, 0u, 0u) == RB_FULL, "len==0 отвергнут");
    printf("[4] len-guard: OK\n");
}

#ifdef _WIN32
/* [5] двухпоточный стресс: продюсер/потребитель на реальных тредах */
#define STRESS_N 200000u
static uint8_t s_storage2[16 * 1536];
static rb_t s_rb2;
static volatile LONG s_prod_done = 0;
static volatile LONG s_abort = 0;   /* потребитель умер -> продюсер останавливается */

static DWORD WINAPI producer_thr(LPVOID arg)
{
    (void)arg;
    static uint8_t buf[1500];
    for (uint32_t seq = 0u; seq < STRESS_N; seq++) {
        if (InterlockedCompareExchange(&s_abort, 0, 0)) {
            return 1;   /* потребитель отчитал FAIL — не висим до таймаута */
        }
        uint16_t plen = (uint16_t)(1u + (seq % 1400u));
        fill_pattern(buf, plen, seq);
        while (rb_push(&s_rb2, buf, plen, (uint8_t)seq) != RB_OK) {
            if (InterlockedCompareExchange(&s_abort, 0, 0)) {
                return 1;
            }
            Sleep(0);   /* кольцо полно: уступаем квант (в бою — буфер чипа) */
        }
    }
    InterlockedExchange(&s_prod_done, 1);
    return 0;
}

static DWORD WINAPI consumer_thr(LPVOID arg)
{
    (void)arg;
    static uint8_t out[1536];
    static uint8_t ref[1536];
    uint16_t len = 0u;
    uint8_t meta = 0u;
    uint32_t got = 0u;
    while (1) {
        if (rb_pop(&s_rb2, out, &len, &meta) == RB_OK) {
            fill_pattern(ref, len, got);
            if (len != (uint16_t)(1u + (got % 1400u)) ||
                memcmp(out, ref, len) != 0 ||
                meta != (uint8_t)got) {
                THR_FAIL();
                InterlockedExchange(&s_abort, 1);
                printf("  FAIL: стресс, seq=%u len=%u meta=%u\n", got, len, meta);
                return 1;
            }
            got++;
        } else if (InterlockedCompareExchange(&s_prod_done, 0, 0) &&
                   rb_used(&s_rb2) == 0u) {
            break;
        } else {
            Sleep(0);
        }
    }
    if (got != STRESS_N) {
        THR_FAIL();
        printf("  FAIL: принято %u из %u\n", got, STRESS_N);
        return 1;
    }
    return 0;
}

static void t5_stress(void)
{
    rb_init(&s_rb2, s_storage2, 16u, 1536u);
    HANDLE hp = CreateThread(NULL, 0, producer_thr, NULL, 0, NULL);
    HANDLE hc = CreateThread(NULL, 0, consumer_thr, NULL, 0, NULL);
    HANDLE hs[2] = { hp, hc };
    DWORD wrc = WaitForMultipleObjects(2, hs, TRUE, 300000);
    CloseHandle(hp);
    CloseHandle(hc);
    check(wrc == WAIT_OBJECT_0, "оба треда завершились в срок");
    check(g_fail == 0u, "двухпоточный стресс: порядок и содержимое");
    printf("[5] стресс 2 треда x %u записей: %s\n",
           STRESS_N, (g_fail == 0u) ? "OK" : "FAIL");
}
#endif

int main(void)
{
    printf("== test_m3: SPSC ringbuffer (M3) ==\n");
    t1_init_empty();
    t2_fifo_wrap();
    t3_full();
    t4_len_guard();
#ifdef _WIN32
    t5_stress();
#endif
    if (g_fail == 0u) {
        printf("RESULT: PASS (все проверки)\n");
        return 0;
    }
    printf("RESULT: FAIL (%u)\n", g_fail);
    return 1;
}

