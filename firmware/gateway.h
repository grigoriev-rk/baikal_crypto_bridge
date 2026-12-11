/**
 * *****************************************************************************
 * @file        gateway.h
 * @brief       Модуль сетевого моста криптошлюза (ETH1 <-> ETH2)
 * *****************************************************************************
 */
#ifndef __GATEWAY_H
#define __GATEWAY_H

#include <stdint.h>
#include <stdbool.h>

#define UDP_STREAM_PORT         (5006)
#define PACKET_BUF_SIZE         (1472)

/**
 * @brief Инициализация аппаратных шин SPI1, SPI3 и контроллеров W5500 #1 и #2
 */
void gateway_init(void);

/**
 * @brief Один шаг цикла обработки и ретрансляции сетевых пакетов
 */
void gateway_process(void);

#endif /* __GATEWAY_H */
