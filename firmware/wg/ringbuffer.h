/*
 * ringbuffer.h — SPSC-кольцевой буфер датаграмм фиксированного слота (M3).
 *
 * Назначение: развязка Core 0 (Data Plane: SPI/W5500 I/O) и Core 1
 * (Crypto Plane: MGM-поток) на BE-U1000 без RTOS (architecture.md разд. 10,
 * № 36: приём и крипта ОБЯЗАНЫ быть развязаны очередью — в software-тракте
 * № 36 экспериментально подтверждено, что крипта в цикле приёма рвёт дренаж
 * пачек источника).
 *
 * Гарантии: single-producer single-consumer, lockless. Продюсер пишет только
 * head, потребитель — только tail; свободно-бегущие счётчики u32 (разность
 * корректна при переполнении u32, т.к. count — степень двойки).
 * Барьеры: ARM — DMB; x86/нативные тесты — компиляторный барьер (TSO).
 *
 * Freestanding C99, без libc/malloc. Header-only: включать в один файл
 * компиляции на ядро (Core 0 и Core 1 — по своему экземпляру rb_t, общий
 * storage в разделяемой памяти, например TCM).
 *
 * Слот: [u16 len][payload len байт][pad до slot_size].
 * Поведение при переполнении: rb_push возвращает RB_FULL — решение
 * (дренаж/вытеснение) остаётся за продюсером, как у чипа W5500.
 */
#ifndef WG_RINGBUFFER_H
#define WG_RINGBUFFER_H

#include <stdint.h>
#include <stddef.h>

#define RB_OK    0
#define RB_FULL  (-1)
#define RB_EMPTY (-1)

/* Минимальный размер слота: 2 Б заголовка длины + 1 Б meta + 1 Б данных. */
#define RB_SLOT_MIN 4u

typedef struct {
    uint8_t *storage;        /* хранилище слотов (count * slot_size байт) */
    uint16_t count;          /* число слотов, степень двойки */
    uint16_t slot_size;      /* размер одного слота, >= RB_SLOT_MIN */
    volatile uint32_t head;  /* индекс записи (продюсер), свободно-бегущий */
    volatile uint32_t tail;  /* индекс чтения (потребитель), свободно-бегущий */
} rb_t;

/* Барьер памяти: целевой МК BE-U1000 — RISC-V (двухъядерный) — fence;
 * ARM — DMB; нативные тесты на x86 (TSO) — компиляторного барьера достаточно. */
#if defined(__riscv)
#define RB_BARRIER() __asm__ volatile("fence rw,rw" ::: "memory")
#elif defined(__arm__) || defined(__thumb__) || defined(__ARM_ARCH)
#define RB_BARRIER() __asm__ volatile("dmb sy" ::: "memory")
#else
#define RB_BARRIER() __asm__ volatile("" ::: "memory")
#endif

static inline void rb_init(rb_t *rb, void *storage,
                           uint16_t count, uint16_t slot_size)
{
    /* count обязан быть степенью двойки (индексация по маске) */
    rb->storage = (uint8_t *)storage;
    rb->count = count;
    rb->slot_size = (slot_size >= RB_SLOT_MIN) ? slot_size : RB_SLOT_MIN;
    rb->head = 0u;
    rb->tail = 0u;
}

/* Число занятых слотов (корректно и при переполнении счётчиков u32). */
static inline uint32_t rb_used(const rb_t *rb)
{
    return rb->head - rb->tail;   /* u32-арифметика, заворачивается честно */
}

static inline uint32_t rb_free_slots(const rb_t *rb)
{
    return (uint32_t)rb->count - rb_used(rb);
}

/*
 * Продюсер: положить датаграмму + meta (у шлюза — номер канала-источника,
 * чтобы потребитель отправил ответ в тот же канал). len <= slot_size-3,
 * иначе RB_FULL (защита от порчи соседних слотов). RB_OK | RB_FULL.
 */
static inline int rb_push(rb_t *rb, const void *data, uint16_t len, uint8_t meta)
{
    if (rb_used(rb) >= (uint32_t)rb->count) {
        return RB_FULL;
    }
    if (len == 0u || len > (uint16_t)(rb->slot_size - 3u)) {
        return RB_FULL;   /* некорректная длина: не портим кольцо */
    }
    uint8_t *slot = rb->storage +
                    (uint32_t)(rb->head & (uint32_t)(rb->count - 1u)) *
                    rb->slot_size;
    slot[0] = (uint8_t)(len >> 8);
    slot[1] = (uint8_t)(len & 0xFFu);
    slot[2] = meta;
    for (uint16_t i = 0u; i < len; i++) {
        slot[3u + i] = ((const uint8_t *)data)[i];
    }
    RB_BARRIER();          /* данные должны стать видимы ДО публикации head */
    rb->head = rb->head + 1u;
    return RB_OK;
}

/*
 * Потребитель: забрать датаграмму + meta. out_len <= slot_size-3 обязателен.
 * Возвращает RB_OK или RB_EMPTY.
 */
static inline int rb_pop(rb_t *rb, void *out, uint16_t *out_len, uint8_t *meta)
{
    if (rb_used(rb) == 0u) {
        return RB_EMPTY;
    }
    const uint8_t *slot = rb->storage +
                          (uint32_t)(rb->tail & (uint32_t)(rb->count - 1u)) *
                          rb->slot_size;
    uint16_t len = (uint16_t)(((uint16_t)slot[0] << 8) | (uint16_t)slot[1]);
    if (len == 0u || len > (uint16_t)(rb->slot_size - 3u)) {
        /* Порча кольца не должна происходить по построению (SPSC);
         * защитный сброс позиции чтения, чтобы не зависнуть навсегда. */
        rb->tail = rb->tail + 1u;
        if (out_len) { *out_len = 0u; }
        if (meta) { *meta = 0u; }
        return RB_EMPTY;
    }
    uint8_t *dst = (uint8_t *)out;
    /* len и meta читаются ДО барьера вместе с данными: после tail++ слот
     * может быть немедленно переписан продюсером (стресс № 53 поймал ровно
     * эту гонку: meta следующего круга при чтении после tail++). */
    const uint8_t m = slot[2];
    for (uint16_t i = 0u; i < len; i++) {
        dst[i] = slot[3u + i];
    }
    RB_BARRIER();          /* чтение данных завершено ДО публикации tail */
    rb->tail = rb->tail + 1u;
    if (out_len) { *out_len = len; }
    if (meta) { *meta = m; }
    return RB_OK;
}

#endif /* WG_RINGBUFFER_H */
