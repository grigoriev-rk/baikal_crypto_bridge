/**
 * *****************************************************************************
 * @file        scanner.h
 * @brief       Модуль автосканирования пинов CS для W5500
 * *****************************************************************************
 */
#ifndef __SCANNER_H
#define __SCANNER_H

#include <stdint.h>
#include <stdbool.h>

void scanner_init(void);
void scanner_run(void (*out_fn)(const char *str));

#endif /* __SCANNER_H */
