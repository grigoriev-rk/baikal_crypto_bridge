/**
 * @file slots_eflash.c
 * @brief Реальный бэкенд eFlash для модуля слотов (№ 69).
 *
 * Обвязка над HAL bmcu_eflash (EFLASH_MAIN_ARRAY). EFLASH_Init вызывается
 * лениво при первой операции (частота 200 МГц — как в SDK-примере; тайминги
 * с запасом корректны и при CCLK ниже). Операции program/erase сталлят CPU
 * (XIP из того же банка) на время операции — допустимо: слоты лежат в хвосте
 * массива, далёкого от .text (~0xA0009500), стирание чужого сектора с кодом
 * невозможно (см. slots.h).
 */
#include "slots.h"
#include "bmcu_eflash.h"

static int s_inited;

static int ef_ensure_init(void)
{
    if (s_inited)
        return 0;
    if (EFLASH_Init(200000000UL) != EFLASH_COMPLETE)
        return 1;
    s_inited = 1;
    return 0;
}

static int ef_read(uint32_t addr, uint32_t *out)
{
    if (ef_ensure_init())
        return 1;
    return EFLASH_ReadWord(addr, out, EFLASH_MAIN_ARRAY) != EFLASH_COMPLETE;
}

static int ef_program(uint32_t addr, uint32_t val)
{
    if (ef_ensure_init())
        return 1;
    return EFLASH_ProgramWord(addr, val, EFLASH_MAIN_ARRAY) != EFLASH_COMPLETE;
}

static int ef_erase(uint32_t addr)
{
    if (ef_ensure_init())
        return 1;
    return EFLASH_EraseSector(addr, EFLASH_MAIN_ARRAY) != EFLASH_COMPLETE;
}

static const gw_flash_ops EF_OPS = { ef_read, ef_program, ef_erase };

const gw_flash_ops *gw_slots_eflash_ops(void)
{
    return &EF_OPS;
}