#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "bmcu_common.h"
#include "bmcu_cru.h"
#include "bmcu_eflash.h"
#include "bmcu_spi.h"
#include "bmcu_wdt.h"
#include "tusb.h"
#include "bsp.h"

#include "wizchip_conf.h"
#include "w5500.h"
#include "socket.h"

#ifndef BOARD_TUD_RHPORT
#define BOARD_TUD_RHPORT 0
#endif

uint32_t tusb_time_millis_api(void);

/* № 70-M3: wg-развилка в Data Plane живёт выше по файлу, чем блок хуков —
 * инклуды здесь (gw_ctrl.h тянет gwcfg.h; повторный инклуд безопасен). */
#if GW_CTRL
#include "gw_ctrl.h"
#include "wg_link.h"
#endif

/* ============================================================
   === КОНФИГУРАЦИЯ СТЕНДА: единственная точка правки ===
   Смена портов/адресов - только здесь, затем пересборка (make).
   ============================================================ */
#define GW_PORT_LISTEN      5006            /* входящий порт на ETH1 (от источника) */
#define GW_PORT_TARGET      5006            /* порт получателя (СШ/приемник) */
#define GW_TARGET_IP_BYTES  10, 50, 2, 100  /* IP СШ/приемника: 10.50.2.100 */

/* Список UDP-каналов Data Plane: {порт прослушивания на ETH1 и ETH2}.
   Канал ch обслуживается Socket ch; Socket 7 зарезервирован под Control Plane.
   ДОБАВЛЕНИЕ КАНАЛА: дописать порт в таблицу и пересобрать
   (макс. 8 сокетов на чип W5500; см. границы - architecture.md 5.1). */
static const uint16_t s_channel_ports[] = { GW_PORT_LISTEN };
#define GW_CHANNEL_COUNT ((uint8_t)(sizeof(s_channel_ports) / sizeof(s_channel_ports[0])))

#define GW_DATA_SOCKET     0      /* Socket 0: канал 0 Data Plane (Bump-in-the-Wire) */
#define GW_CTRL_SOCKET     7      /* Socket 7 зарезервирован для Control Plane */

/* Целевой адрес приемника (ПК-сервер 10.50.2.100:5006) */
static uint8_t s_target_ip[4] = { GW_TARGET_IP_BYTES };
static uint16_t s_target_port = GW_PORT_TARGET;

/* Буфер пакета */
#define GW_DRAIN_BURST_MAX 32U  /* датаграмм за один проход дренирования RX ETH1 */
#define PKT_BUF_SIZE       1536
static uint8_t s_packet_buffer[PKT_BUF_SIZE];

/*
 * M3-каркас Crypto Plane (№ 52): SPSC-кольца Core0->Core1->Core0.
 * По умолчанию ВЫКЛЮЧЕНО (0): поведение байт-в-байт = v11.
 * Сборка с -DGW_ENABLE_CORE1_RING=1 включает каркас:
 *   Core 0: recvfrom -> rb_push(RX-кольцо)          (продюсер)
 *   Core 1 (в бою - свой цикл): rb_pop -> crypto -> rb_push(TX-кольцо)
 *   Core 0: rb_pop(TX-кольцо) -> sendto ETH2        (потребитель)
 * В каркасе шаги Core 1 вызываются из главного цикла Core 0 (однопоточно,
 * только для проверки бюджета и порядка); боевой перенос на второе ядро -
 * M3-фаза 2 (при плате). Reverse plane остаётся на Core 0 (без колец) до M4.
 */
#ifndef GW_ENABLE_CORE1_RING
#define GW_ENABLE_CORE1_RING 0
#endif

/* № 65: приёмный цикл конфиг-канала (Socket 7 ETH2 :9999). Сборка:
   make GW_CTRL=1. Дефолт 0 — поведение v11/v12 не меняется. */
#ifndef GW_CTRL
#define GW_CTRL 0
#endif
#define GW_RING_SLOTS 8u     /* слотов в каждом кольце (8*1536 = 12 КБ) */
#define GW_RING_SLOT  1536u  /* размер слота: [u16 len][payload до 1534] */

/* Статистика прямого тракта: по каналам (агрегаты для телеметрии - суммы) */
static volatile uint32_t s_rx_packets[GW_CHANNEL_COUNT];
static volatile uint32_t s_tx_packets[GW_CHANNEL_COUNT];
static volatile uint32_t s_rx_bytes[GW_CHANNEL_COUNT];
static volatile uint32_t s_tx_bytes[GW_CHANNEL_COUNT];
static volatile uint32_t s_drop_cnt[GW_CHANNEL_COUNT];

/* Обратный тракт (ETH2 -> ETH1): источник и приемник равнозначны.
   Маршрут ответов = последний отправитель прямого потока (UDP NAT-подход):
   шлюз отвечает источнику от своего адреса 10.50.1.10:<порт канала>, т.е. для
   источника шлюз "представляется приемником" (см. architecture.md).
   Мультипорт: трекинг источника - по каналам; ответ уходит в канал
   последнего отправителя (s_src_channel). Статистика обратного тракта -
   суммарная. */
static uint8_t  s_src_ip[GW_CHANNEL_COUNT][4];
static uint16_t s_src_port[GW_CHANNEL_COUNT];
static uint8_t  s_src_valid[GW_CHANNEL_COUNT];
static uint8_t  s_src_channel = 0;
static volatile uint32_t s_rev_rx_packets = 0;
static volatile uint32_t s_rev_tx_packets = 0;
static volatile uint32_t s_rev_rx_bytes   = 0;
static volatile uint32_t s_rev_tx_bytes   = 0;
static volatile uint32_t s_rev_drop_cnt   = 0;

/* Профилирование: циклы CPU, потраченные на обработку пакетов, и число проходов цикла */
static inline uint32_t rdcycle(void) {
    uint32_t c;
    __asm__ volatile("csrr %0, cycle" : "=r"(c));
    return c;
}
static volatile uint32_t s_busy_cycles = 0;
static volatile uint32_t s_loop_count  = 0;
static volatile uint32_t s_read_cycles = 0;
static volatile uint32_t s_write_cycles = 0;

static void delay_cycles(volatile uint32_t n) {
    while (n--) {
        __asm__ volatile("nop");
    }
}

static void CLK_Init(void) {
    CRU_PLL_BypassMode_Disable();
    CRU_PLL_SetSource(CRU_PLL_SRC_C0);
    CRU_PLL_ForceReset();
    CRU_PLL_Config(1UL, 48UL, 6UL, 48UL);
    CRU_PLL_ReleaseReset();

    __delay_cycles(500UL);

    CRU_SetCCLKPrescaler(CRU_CLK_DIV_2);
    CRU_CCLKPrescaler_Enable();
    CRU_SetCCLKSource(CRU_CLK_SRC_PLL);

    CRU_SetPCLK0Prescaler(CRU_CLK_DIV_2);
    CRU_PCLK0Prescaler_Enable();
    CRU_SetPCLK0Source(CRU_CLK_SRC_PLL);

    CRU_SetPCLK1Prescaler(CRU_CLK_DIV_4);
    CRU_PCLK1Prescaler_Enable();
    CRU_SetPCLK1Source(CRU_CLK_SRC_PLL);

    CRU_SetPCLK2Prescaler(CRU_CLK_DIV_2);
    CRU_PCLK2Prescaler_Enable();
    CRU_SetPCLK2Source(CRU_CLK_SRC_PLL);

    CRU_SetHCLKPrescaler(CRU_CLK_DIV_4);
    CRU_HCLKPrescaler_Enable();
    CRU_SetHCLKSource(CRU_CLK_SRC_PLL);

    CRU_SetCCLK1MHzPrescaler(99UL);
    CRU_SetHCLK1MHzPrescaler(49UL);

    CRU_USB_PHY_PLL_Enable();
    __delay_cycles(100UL);
    CRU_USB_PHY_ReleaseReset();
    __delay_us(500UL);
}

static void cdc_puts(const char *str) {
    if (tud_cdc_connected()) {
        tud_cdc_write(str, (uint32_t)strlen(str));
        tud_cdc_write_flush();
    }
}

static uint8_t spi1_transfer(uint8_t tx) {
    /* v18d (№ 74): drain эха ограничен - при заклинившем SPI (event линка
       W5500) не виснем, отдаем 0xFF как при таймауте RX ниже. */
    uint32_t drain = 64UL;
    while (SPI_IsActiveFlag(SPI1, SPI_FLAG_RFNE) && drain--) {
        (void)SPI_ReceiveData8(SPI1);
    }

    uint32_t to = 20000UL;
    while (!SPI_IsActiveFlag(SPI1, SPI_FLAG_TFNF) && --to);
    SPI_TransmitData8(SPI1, tx);

    to = 20000UL;
    while (!SPI_IsActiveFlag(SPI1, SPI_FLAG_RFNE) && --to);
    if (to == 0) return 0xFF;
    return SPI_ReceiveData8(SPI1);
}

static void configure_spi1_mode(SPI_Polarity_TypeDef pol, SPI_Phase_TypeDef phase, uint32_t rx_delay) {
    SPI_Disable(SPI1);

    SPI_InitStruct_TypeDef spi_cfg;
    SPI_StructInit(&spi_cfg);
    spi_cfg.XferMode      = SPI_XFER_TXRX;
    spi_cfg.DataFrameSize = SPI_DATA_FRAME_SIZE_8;
    spi_cfg.Polarity      = pol;
    spi_cfg.Phase         = phase;
    /* SPI 12.5 МГц (PCLK 100 МГц / 8) — ОТКАТ с 25 МГц (v10, № 38).
       v9 (25 МГц) дала редкое зависание W5500#1 (чип переставал отвечать
       на ping, лечился только сбросом питания) - маргинальная целостность
       сигнала на 25 МГц. С выравниванием камерного потока (№ 37: пачка
       кадра <= 8 КБ) дрен 12.5 МГц (~6.3 Мбит/с эфф.) покрывает поток
       1.6 Мбит/с с запасом x4 - 25 МГц не нужны.
       Если VERSIONR вернет 0x02 (сдвиг фазы) - делитель 16. */
    spi_cfg.ClkDivider    = 8;

    SPI_Init(SPI1, &spi_cfg);
    SPI_SetRxSampleDelay(SPI1, rx_delay);
    WRITE_REG(SPI1->SER, 0x01);
    SPI_Enable(SPI1);
}

/* W5500 #1 (ETH1) CS = PA8 */
static void w5500_1_cs_select(void) {
    GPIO_ResetOutputPin(GPIO0, GPIO_PIN_8);
    delay_cycles(100);
}

static void w5500_1_cs_deselect(void) {
    delay_cycles(100);
    GPIO_SetOutputPin(GPIO0, GPIO_PIN_8);
    delay_cycles(100);
}

/* W5500 #2 (ETH2) CS = PA12 */
static void w5500_2_cs_select(void) {
    GPIO_ResetOutputPin(GPIO0, GPIO_PIN_12);
    delay_cycles(100);
}

static void w5500_2_cs_deselect(void) {
    delay_cycles(100);
    GPIO_SetOutputPin(GPIO0, GPIO_PIN_12);
    delay_cycles(100);
}

static void set_active_w5500(uint8_t chip_id) {
    if (chip_id == 1) {
        reg_wizchip_cs_cbfunc(w5500_1_cs_select, w5500_1_cs_deselect);
    } else {
        reg_wizchip_cs_cbfunc(w5500_2_cs_select, w5500_2_cs_deselect);
    }
}

static uint8_t w5500_spi_readbyte(void) {
    return spi1_transfer(0x00);
}

static void w5500_spi_writebyte(uint8_t wb) {
    spi1_transfer(wb);
}

/* Прямые маски битов регистра SR SPI (SPI_Flag_TypeDef = позиция бита) */
#define SPI1_SR_TFNF (1UL << SPI_FLAG_TFNF)
#define SPI1_SR_TFE  (1UL << SPI_FLAG_TFE)
#define SPI1_SR_RFNE (1UL << SPI_FLAG_RFNE)
#define SPI1_SR_BUSY (1UL << SPI_FLAG_BUSY)

static void w5500_spi_readburst(uint8_t* pBuf, uint16_t len) {
    /* Конвейерное чтение с ПРЯМЫМ доступом к регистрам SR/DR (без HAL-вызовов
       на каждый байт - именно они съедали ~2700 циклов на байт).
       Окно TX <= 8 = глубина RX FIFO (RXFLR[2:0]), иначе overrun. */
    while (READ_REG(SPI1->SR) & SPI1_SR_RFNE) {
        (void)READ_REG(SPI1->DR[0]);    /* сброс несъеденных эхо прошлых операций */
    }
    uint16_t i = 0;
    uint32_t inflight = 0;
    uint32_t guard = (uint32_t)len * 128UL + 4096UL;   /* страховка от зависания */
    while (i < len && guard--) {
        uint32_t sr = READ_REG(SPI1->SR);   /* одно чтение SR на итерацию */
        if (inflight < 8UL && (sr & SPI1_SR_TFNF)) {
            WRITE_REG(SPI1->DR[0], 0x00);
            inflight++;
        }
        if (sr & SPI1_SR_RFNE) {
            pBuf[i++] = (uint8_t)READ_REG(SPI1->DR[0]);
            inflight--;
        }
    }
    while (inflight && guard--) {       /* дочитываем хвостовые эхо */
        if (READ_REG(SPI1->SR) & SPI1_SR_RFNE) {
            (void)READ_REG(SPI1->DR[0]);
            inflight--;
        }
    }
}

static void w5500_spi_writeburst(uint8_t* pBuf, uint16_t len) {
    /* Конвейерная запись: забиваем TX FIFO (до 64 позиций) без ожидания эхо,
       эхо сбрасываем; в конце ждем реального ухода байтов в провод
       (TFE=1 и BUSY=0) до deassert CS.
       v18d (№ 74): цикл забивки был БЕЗ guard'а - при event'е линка W5500
       (PHY glitch, перетык кабеля) TFNF мог не подняться снова, и MCU
       навечно висел в этом цикле: CDC молчит, WG мертв, светодиоды горят,
       DFU не появляется (ресета нет). Оба клина 06.12: смерть № 1 в
       00:12:47 под стримом (после флапа ETH2 в телеметрии) и смерть № 2 -
       детерминированный repro перетыком ETH2. Теперь guard как в
       readburst; при исчерпании - re-init SPI1 и одна повторная попытка.
       Потеря датаграммы лучше смерти шлюза (UDP + MAC на приемнике). */
    for (uint8_t attempt = 0; attempt < 2; attempt++) {
        uint16_t i = 0;
        uint32_t guard = (uint32_t)len * 256UL + 8192UL;
        while (i < len && guard--) {
            uint32_t sr = READ_REG(SPI1->SR);   /* одно чтение SR на итерацию */
            if (sr & SPI1_SR_TFNF) {
                WRITE_REG(SPI1->DR[0], pBuf[i++]);
            }
            if (sr & SPI1_SR_RFNE) {
                (void)READ_REG(SPI1->DR[0]);    /* эхо не нужно - сбрасываем */
            }
        }
        uint32_t tail = 400000UL;
        while (!(READ_REG(SPI1->SR) & SPI1_SR_TFE) && --tail);
        while ((READ_REG(SPI1->SR) & SPI1_SR_BUSY) && --tail);
        if (i >= len && tail != 0UL) {
            return;                             /* нормальная отправка */
        }
        /* v18d: SPI заклинил - грубое восстановление: ре-инициализация
           контроллера (та же конфигурация 12.5 МГц, RxSampleDelay=1). */
        configure_spi1_mode(SPI_POLARITY_LOW, SPI_PHASE_MIDDLE, 1);
    }
}

/**
 * @brief Функция криптографической трансформации полезной нагрузки (Stub)
 * @details На Этапе 1 работает как прозрачный транзит.
 *          На Этапе 2 будет передавать пакет на Ядро 1 (Core 1) для потокового ГОСТ-шифрования.
 */
static void crypto_transform_packet(uint8_t *payload, uint16_t len) {
    /* Заглушка: прозрачный транзит */
    (void)payload;
    (void)len;
}

#if GW_ENABLE_CORE1_RING
/* ---------- M3: SPSC-кольца Crypto Plane (см. шапку GW_ENABLE_CORE1_RING) ---------- */
#include "ringbuffer.h"

static void ensure_udp_socket_open(uint8_t sn, uint16_t port);   /* fwd: определение ниже */

static uint8_t s_rb_rx_storage[GW_RING_SLOTS * GW_RING_SLOT];
static uint8_t s_rb_tx_storage[GW_RING_SLOTS * GW_RING_SLOT];
static rb_t s_rb_rx;                 /* Core0 -> Core1: датаграммы на шифрование */
static rb_t s_rb_tx;                 /* Core1 -> Core0: зашифрованные на отправку */
static volatile uint32_t s_rb_rx_full = 0;   /* переполнения RX-кольца (как Drop у чипа) */
static volatile uint32_t s_rb_tx_full = 0;
static volatile uint32_t s_rb_c1_done = 0;   /* пакетов обработано Core 1 */

static void core1_rings_init(void) {
    rb_init(&s_rb_rx, s_rb_rx_storage, GW_RING_SLOTS, GW_RING_SLOT);
    rb_init(&s_rb_tx, s_rb_tx_storage, GW_RING_SLOTS, GW_RING_SLOT);
}

/*
 * Шаг Core 1 (в бою — свой цикл на втором ядре): вычитать RX-кольцо,
 * выполнить криптотрансформацию (сейчас — транзит; M3-фаза 2: mgm_seal
 * потока), положить в TX-кольцо. Возвращает число обработанных пакетов.
 */
static uint32_t core1_crypto_step(uint32_t max_pkts) {
    uint32_t done = 0;
    uint8_t meta = 0;
    while (done < max_pkts) {
        uint16_t len = 0;
        if (rb_pop(&s_rb_rx, s_packet_buffer, &len, &meta) != RB_OK) {
            break;
        }
        crypto_transform_packet(s_packet_buffer, len);   /* M3-фаза 2: mgm_seal */
        if (rb_push(&s_rb_tx, s_packet_buffer, len, meta) != RB_OK) {
            s_rb_tx_full++;   /* TX-кольцо полно: пакет теряется (считаем) */
        } else {
            s_rb_c1_done++;
        }
        done++;
    }
    return done;
}

/*
 * Шаг Core 0: вычитать TX-кольцо и отправить в ETH2. Канал берётся из meta
 * слота (канал-источник датаграммы) — сокет и порт соответствуют каналу.
 * Возвращает число отправленных пакетов.
 */
static uint32_t core0_tx_step(uint32_t max_pkts) {
    uint32_t sent = 0;
    uint8_t meta = 0;
    while (sent < max_pkts) {
        uint16_t len = 0;
        if (rb_pop(&s_rb_tx, s_packet_buffer, &len, &meta) != RB_OK) {
            break;
        }
        uint8_t ch = (meta < GW_CHANNEL_COUNT) ? meta : 0u;
        set_active_w5500(2);
        ensure_udp_socket_open(ch, s_channel_ports[ch]);
        uint32_t t_write0 = rdcycle();
        int32_t tx_ret = sendto(ch, s_packet_buffer, len, s_target_ip, s_target_port);
        uint32_t t_write1 = rdcycle();
        s_write_cycles += t_write1 - t_write0;
        if (tx_ret > 0) {
            s_tx_packets[ch]++;
            s_tx_bytes[ch] += (uint32_t)tx_ret;
        } else {
            s_drop_cnt[ch]++;
        }
        sent++;
    }
    return sent;
}
#endif /* GW_ENABLE_CORE1_RING */

/**
 * @brief Проверка и открытие UDP-сокета на активном чипе W5500
 */
static void ensure_udp_socket_open(uint8_t sn, uint16_t port) {
    uint8_t sr = getSn_SR(sn);
    if (sr == SOCK_CLOSED) {
        socket(sn, Sn_MR_UDP, port, 0x00);
    }
}

/**
 * @brief Главный диспетчер сквозного шлюза (Data Plane)
 * @details Опрашивает ETH1 (W5500 #1) на наличие входящих UDP пакетов на порту 5006,
 *          пропускает через крипто-заглушку и отправляет в ETH2 (W5500 #2) на сервер.
 */
static void gateway_process_data_plane(uint8_t ch) {
    /* 1. Опрос ETH1 (W5500 #1), канал ch -> Socket ch */
    set_active_w5500(1);
    ensure_udp_socket_open(ch, s_channel_ports[ch]);

    uint16_t rx_len = getSn_RX_RSR(ch);
    if (rx_len > 0) {
        uint8_t remote_ip[4];
        uint16_t remote_port = 0;

        uint32_t t_read0 = rdcycle();
        int32_t ret = recvfrom(ch, s_packet_buffer, sizeof(s_packet_buffer), remote_ip, &remote_port);
        uint32_t t_read1 = rdcycle();
        s_read_cycles += t_read1 - t_read0;
        if (ret > 0) {
            uint16_t pkt_size = (uint16_t)ret;
            s_rx_packets[ch]++;
            s_rx_bytes[ch] += pkt_size;

            /* Запоминаем последнего отправителя прямого потока - адрес
               возврата для обратного тракта (UDP NAT-подход, по каналам). */
            memcpy(s_src_ip[ch], remote_ip, sizeof(s_src_ip[ch]));
            s_src_port[ch]  = remote_port;
            s_src_valid[ch] = 1;
            s_src_channel   = ch;

            /* 2. Криптографическая обработка (Crypto Plane) */
#if GW_ENABLE_CORE1_RING
            /* M3-каркас: пакет уходит в RX-кольцо (meta = канал-источник);
             * отправка — из TX-кольца шагом core0_tx_step в главном цикле.
             * Кольцо полно — теряем пакет осознанно (как чип W5500). */
            if (rb_push(&s_rb_rx, s_packet_buffer, pkt_size, ch) != RB_OK) {
                s_rb_rx_full++;
            }
#else
#if GW_CTRL
            /* № 70-M3: боевой WG-режим (passthrough_enabled=false) — медиа
             * уходит в WG-туннель (type-4, инициатор = МК). Сессии нет —
             * пакет осознанно сбрасывается (счётчик drop). Прозрачный
             * plaintext-релей (Этап 1) остаётся для passthrough=true. */
            {
                const gwcfg_cfg_t *c = gw_ctrl_cfg();
                if (c && c->passthrough_enabled == 0u) {
                    if (wg_link_session_up() &&
                        wg_link_send_media(s_packet_buffer, pkt_size) == 0) {
                        s_tx_packets[ch]++;
                        s_tx_bytes[ch] += pkt_size;
                    } else {
                        s_drop_cnt[ch]++;
                    }
                    return;
                }
            }
#endif
            crypto_transform_packet(s_packet_buffer, pkt_size);

            /* 3. Отправка в ETH2 (W5500 #2) */
            set_active_w5500(2);
            ensure_udp_socket_open(ch, s_channel_ports[ch]);

            uint32_t t_write0 = rdcycle();
            int32_t tx_ret = sendto(ch, s_packet_buffer, pkt_size, s_target_ip, s_target_port);
            uint32_t t_write1 = rdcycle();
            s_write_cycles += t_write1 - t_write0;
            if (tx_ret > 0) {
                s_tx_packets[ch]++;
                s_tx_bytes[ch] += (uint32_t)tx_ret;
            } else {
                s_drop_cnt[ch]++;
            }
#endif
        }
    }
}

/**
 * @brief Обратный тракт шлюза (Reverse Plane): ETH2 -> ETH1
 * @details Принимает UDP-датаграммы на ETH2 (Socket 0, порт 5006) от Сервера
 *          шлюза/приемника и пересылает их источнику - на адрес последнего
 *          отправителя прямого потока (s_src_*). Источник видит ответ от
 *          10.50.1.10:5006: шлюз для него "представляется приемником".
 *          До первого прямого пакета маршрут неизвестен: датаграмма
 *          осознанно сбрасывается со счетчиком s_rev_drop_cnt.
 */
static void gateway_process_reverse_plane(uint8_t ch) {
    set_active_w5500(2);
    ensure_udp_socket_open(ch, s_channel_ports[ch]);

    if (getSn_RX_RSR(ch) == 0) {
        return;
    }

    uint8_t remote_ip[4];
    uint16_t remote_port = 0;
    int32_t ret = recvfrom(ch, s_packet_buffer, sizeof(s_packet_buffer), remote_ip, &remote_port);
    if (ret <= 0) {
        return;
    }
    uint16_t pkt_size = (uint16_t)ret;
    s_rev_rx_packets++;
    s_rev_rx_bytes += pkt_size;

    /* Симметричная крипто-обработка (на Этапе 2 - расшифровка от СШ) */
    crypto_transform_packet(s_packet_buffer, pkt_size);

    if (!s_src_valid[ch]) {
        /* Обратный пакет до первого прямого - маршрут возврата неизвестен */
        s_rev_drop_cnt++;
        return;
    }

    set_active_w5500(1);
    ensure_udp_socket_open(ch, s_channel_ports[ch]);

    int32_t tx_ret = sendto(ch, s_packet_buffer, pkt_size, s_src_ip[ch], s_src_port[ch]);
    if (tx_ret > 0) {
        s_rev_tx_packets++;
        s_rev_tx_bytes += (uint32_t)tx_ret;
    } else {
        s_rev_drop_cnt++;
    }
}

/* № 65/66: gw_ctrl (Socket 7) общается с ETH2 — exposes CS-переключатель */
#if GW_CTRL
#include "gw_ctrl.h"
#include "gwctl_node.h"
#include "wg_link.h"
#include "kuznyechik.h"
#include "kuznyechik_ls.h"
#include "version.h"
static uint32_t s_ctrl_busy_x10, s_ctrl_kbps_x10, s_ctrl_prev_rxb;
static uint32_t s_kuz_ls_cyc;   /* № 70-M3-перф: циклов/блок (LS, 256 бл.) */

/* LS-таблицы в TCMA + бенчмарк блока (однократно при старте).
 * Если TCMA недоступна (шинная ошибка) — увидим зависание здесь,
 * поэтому бенч стоит ДО любых сетевых инициализаций. */
static void kuz_ls_init_bench(void)
{
    kuznyechik_ctx bc;
    uint8_t key[KUZ_KEY_SIZE] = {0};
    uint8_t in[KUZ_BLOCK_SIZE] = {0};
    uint8_t out[KUZ_BLOCK_SIZE];
    uint32_t t0, t1;
    int i;

    kuznyechik_tables_init();
    kuznyechik_init(&bc, key);
    t0 = rdcycle();
    for (i = 0; i < 256; i++)
        kuznyechik_encrypt_block_ls(&bc, out, in);
    t1 = rdcycle();
    s_kuz_ls_cyc = (t1 - t0) / 256u;
}
static uint32_t hook_uptime_s(void)
{
    return tusb_time_millis_api() / 1000u;
}
static void hook_counters(uint32_t *rx, uint32_t *tx, uint32_t *drop,
                          uint32_t *used)
{
    uint32_t a = 0, b = 0, c = 0;
    for (uint8_t ch = 0; ch < GW_CHANNEL_COUNT; ch++) {
        a += s_rx_packets[ch];
        b += s_tx_packets[ch];
        c += s_drop_cnt[ch];
    }
    *rx = a;
    *tx = b;
    *drop = c;
    *used = 0;                  /* буфер Socket 0 читается в тракте */
}
static uint32_t hook_busy_x10(void) { return s_ctrl_busy_x10; }
static uint32_t hook_kbps_x10(void) { return s_ctrl_kbps_x10; }
static uint32_t hook_cfg_crc(void) { return gw_ctrl_cfg_crc(); }
static const gwctl_node_cfg_t s_node_cfg = {
    GW_BUILD_ID, 1u, 1u, 16u,   /* № 71: тот же тег, что в ConfigResponse */
    hook_uptime_s, hook_counters, hook_busy_x10, hook_kbps_x10, hook_cfg_crc
};
void board_set_active_w5500(uint8_t chip_id)
{
    set_active_w5500(chip_id);
}
#if defined(GW_WDT) && GW_WDT
/* № 75: кормление WDT перед долгими операциями (отложенная eFlash-запись
 * слотов в gw_ctrl_poll). WDT0 выключить нельзя (safety-фича МК), поэтому
 * длительную операцию предваряем перезарядкой: erase+program+verify 2 КБ
 * слотов заведомо < таймаута WDT0 (~1.3 с), но бюджет на операцию — полный. */
void board_wdt_reload(void)
{
    WDT_ReloadCounter(WDT0);
}
#endif
/* № 70-M3: предикат простоя Data Plane (для отложенной eFlash-записи).
 * 1 — по каналам нет пакетов дольше 2 с. */
static uint32_t s_dp_last_rx_snap, s_dp_last_act_ms;
static uint8_t dp_idle_2s(void)
{
    uint32_t now = tusb_time_millis_api();
    uint32_t rx = 0;
    uint8_t ch;
    for (ch = 0; ch < GW_CHANNEL_COUNT; ch++)
        rx += s_rx_packets[ch];
    if (rx != s_dp_last_rx_snap) {
        s_dp_last_rx_snap = rx;
        s_dp_last_act_ms = now;
    }
    return (uint8_t)((now - s_dp_last_act_ms) > 2000u);
}

static void gw_ctrl_hook_init(void)
{
    kuz_ls_init_bench();        /* № 70-M3-перф: TCMA-таблицы + бенч блока */
    gw_ctrl_init();
    gw_ctrl_set_idle_fn(dp_idle_2s);   /* № 70-M3: persist в простое */
    gwctl_node_init(&s_node_cfg, tusb_time_millis_api());
    wg_link_init(tusb_time_millis_api());   /* № 70: WG-сессия с платы */
}
static void gw_ctrl_hook_poll(void)
{
    /* № 70-M3: HELLO/STATUS отражают ПРИМЕНЁННЫЙ режим (not стартовые 1/1) */
    {
        const gwcfg_cfg_t *c = gw_ctrl_cfg();
        if (c)
            gwctl_node_set_mode(c->dev_mode, c->passthrough_enabled);
    }
    gw_ctrl_poll();
    /* № 70: wg_link вобрал периодику ядра (gwctl_node_tick): кадры
     * HELLO/TELEMETRY уходят seal'ом type-4 в UDP к СШ, команды СШ —
     * обратно; до получения конфига с wg-полями линк спит (state 0). */
    wg_link_poll(tusb_time_millis_api());
}
#else
static void gw_ctrl_hook_init(void) {}
static void gw_ctrl_hook_poll(void) {}
#endif

int main(void) {
    EFLASH_Init(100000000UL);
    CLK_Init();

    CLIC_Config(1U, 1U);
    CLIC_SetLevelThreshold(0U);

    bsp_led_init();

    tusb_rhport_init_t dev_init = {
        .role = TUSB_ROLE_DEVICE,
        .speed = TUSB_SPEED_AUTO
    };
    tusb_init(BOARD_TUD_RHPORT, &dev_init);

    __enable_irq();

    CRU_APB0_EnableClock(CRU_APB0_PERIPH_SPI1);
    CRU_APB0_EnableClock(CRU_APB0_PERIPH_GPIO0);
#if GW_WDT
    /* № 75: WDT0 как страховка к SPI-guard'у v18d. Сначала глушим
     * унаследованную собаку: после WDT-ресета она НЕ отключается
     * (safety-фича МК, см. пример SDK WDT_Reset) — если прошивка
     * стартовала по WDT-ресету, счётчик уже бежит со старым конфигом. */
    CRU_APB0_EnableClock(CRU_APB0_PERIPH_WDT0);
    WDT_DeInit(WDT0);
#endif

    /* SPI1 Pins: SCK=PA9, MOSI=PA10, MISO=PA11 */
    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_9, CRU_PIN_AF_1);
    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_10, CRU_PIN_AF_1);
    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_11, CRU_PIN_AF_1);
    CRU_EnablePinInput(CRU_PORT_A, CRU_PIN_11);
    CRU_SetPinPull(CRU_PORT_A, CRU_PIN_11, CRU_PIN_PULL_UP);

    /* W5500 #1 (ETH1): CS1=PA8, RST1=PA0 */
    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_8, CRU_PIN_AF_0);
    GPIO_SetPinMode(GPIO0, GPIO_PIN_8, GPIO_MODE_OUTPUT);
    GPIO_SetOutputPin(GPIO0, GPIO_PIN_8);

    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_0, CRU_PIN_AF_0);
    GPIO_SetPinMode(GPIO0, GPIO_PIN_0, GPIO_MODE_OUTPUT);

    /* W5500 #2 (ETH2): CS2=PA12, RST2=PA13 */
    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_12, CRU_PIN_AF_0);
    GPIO_SetPinMode(GPIO0, GPIO_PIN_12, GPIO_MODE_OUTPUT);
    GPIO_SetOutputPin(GPIO0, GPIO_PIN_12);

    CRU_SetPinAF(CRU_PORT_A, CRU_PIN_13, CRU_PIN_AF_0);
    GPIO_SetPinMode(GPIO0, GPIO_PIN_13, GPIO_MODE_OUTPUT);

    /* Hardware reset both W5500 chips */
    GPIO_ResetOutputPin(GPIO0, GPIO_PIN_0);
    GPIO_ResetOutputPin(GPIO0, GPIO_PIN_13);
    __delay_ms(10UL);
    GPIO_SetOutputPin(GPIO0, GPIO_PIN_0);
    GPIO_SetOutputPin(GPIO0, GPIO_PIN_13);
    __delay_ms(100UL);

    /* Configure SPI1 in Mode 0 (CPOL=LOW, CPHA=MIDDLE) */
    /* RxSampleDelay = 1: компенсация запаздывания MISO на 12.5 МГц (см. development_history.md #7) */
    configure_spi1_mode(SPI_POLARITY_LOW, SPI_PHASE_MIDDLE, 1);

    /* Register W5500 callbacks in official WIZnet ioLibrary_Driver */
    reg_wizchip_spi_cbfunc(w5500_spi_readbyte, w5500_spi_writebyte);
    reg_wizchip_spiburst_cbfunc(w5500_spi_readburst, w5500_spi_writeburst);

    /* ETH1 (вход): RX Socket 0 = 16 КБ (v11, № 47: 12 датаграмм по 1316 Б;
        остаточные ~2-3% потерь № 44/45 рождались в молчаливом discard чипа
        на микро-пачках ключевых кадров - максимальный буфер под один
        принимающий сокет). Сокеты 1-7 на ETH1 не используются
        (канал один - Socket 0; конфиг-канал планируется на Core 2/CDC,
        не на ETH1). Сумма строки = 16 КБ - лимит W5500.
        TX Socket 0 = 2 КБ (одна датаграмма 1316 Б + запас).
        ВАЖНО (№ 44): при перекоммутации кабелей на ногах платы -
        полный power cycle: W5500 кэширует ARP без таймаута, ping при
        этом работает (ICMP отвечает по MAC входящего кадра). */
    uint8_t memsize_eth1[2][8] = {
        {16, 0, 0, 0, 0, 0, 0, 0},   /* RX: Socket 0 - 16 КБ (v11) */
        {2, 2, 2, 2, 2, 2, 2, 2}     /* TX: Socket 0 - 2 КБ */
    };
    /* ETH2 (выход): RX Socket 0 = 4 КБ (обратный тракт: до 3 датаграмм ответов),
       TX Socket 0 = 8 КБ (sendto без ожиданий). Суммы строк = 16 КБ.
       Мультипорт: при добавлении каналов выделите буферы активным сокетам. */
    uint8_t memsize_eth2[2][8] = {
#if GW_CTRL
        /* № 65: Socket 7 = 4 КБ (кадр конфига до 1032 Б). Суммы строк = 16 КБ
           (жёсткое требование W5500; ошибка № 65: суммы были 18 — Socket 7
           не получал корректный буфер, кадры не читались). Освободили
           неиспользуемые Sockets 2-6, излишек отдали Socket 0.
           № 70: Socket 1 = WG UDP.
           ВАЖНО (клин v18/v18b, 06.12): W5500 принимает РАЗМЕРЫ БУФЕРОВ
           ТОЛЬКО степенями двойки 1/2/4/8/16 КБ (w5500.h: "If a different
           size is configured, the data cannot be normally received").
           «Урезание 14→12 КБ» (v18) сделало Socket 0 немым: RX:0 при живом
           линке и пинге (локальный флуд 4000 датаграмм на :5006 — ноль).
           Теперь: S0=8К (медиа), S1=4К (WG), S7=4К (конфиг) — все valid. */
        {8, 4, 0, 0, 0, 0, 0, 4},   /* RX: S0 8К + S1 4К (WG) + S7 4К */
        {8, 4, 0, 0, 0, 0, 0, 4}    /* TX: то же распределение */
#else
        {4, 2, 2, 2, 2, 2, 1, 1},   /* RX: Socket 0 - 4 КБ (обратный поток от СШ/приемника) */
        {8, 2, 1, 1, 1, 1, 1, 1}    /* TX: Socket 0 - 8 КБ */
#endif
    };

    /* Initialize W5500 #1 (ETH1) */
    set_active_w5500(1);
    /* wizchip_init(txsize, rxsize): строка 0 таблиц — RX (по комментарию),
       строка 1 — TX; раньше передавались наоборот (клин-расследование 06.12). */
    wizchip_init(memsize_eth1[1], memsize_eth1[0]);
    wiz_NetInfo net_info_1 = {
        .mac = {0x00, 0x08, 0xDC, 0x55, 0x01, 0x10},
        .ip  = {10, 50, 1, 10},
        .sn  = {255, 255, 255, 0},
        .gw  = {10, 50, 1, 1},
        .dns = {8, 8, 8, 8},
        .dhcp = NETINFO_STATIC
    };
    wizchip_setnetinfo(&net_info_1);

    /* Initialize W5500 #2 (ETH2) */
    set_active_w5500(2);
    wizchip_init(memsize_eth2[1], memsize_eth2[0]);   /* (tx, rx) — см. ETH1 */
    wiz_NetInfo net_info_2 = {
        .mac = {0x00, 0x08, 0xDC, 0x55, 0x02, 0x10},
        .ip  = {10, 50, 2, 10},
        .sn  = {255, 255, 255, 0},
        .gw  = {10, 50, 2, 1},
        .dns = {8, 8, 8, 8},
        .dhcp = NETINFO_STATIC
    };
    wizchip_setnetinfo(&net_info_2);

    /* Предварительно открываем сокеты UDP всех каналов на обоих интерфейсах:
       канал ch -> Socket ch, порт s_channel_ports[ch] */
    for (uint8_t ch = 0; ch < GW_CHANNEL_COUNT; ch++) {
        set_active_w5500(1);
        socket(ch, Sn_MR_UDP, s_channel_ports[ch], 0x00);

        set_active_w5500(2);
        socket(ch, Sn_MR_UDP, s_channel_ports[ch], 0x00);
    }

#if GW_ENABLE_CORE1_RING
    /* M3: инициализация SPSC-колец Crypto Plane (№ 52) */
    core1_rings_init();
#endif
    gw_ctrl_hook_init();   /* № 65: Socket 7 :9999 (GW_CTRL=1), иначе пусто */

#if GW_WDT
    /* № 75: включаем собаку ПОСЛЕ всей тяжёлой инициализации (eFlash-слоты,
     * генерация пары 34.10, TCMA-бенч). TOP_USER_15 = максимум WDT0 (~1.3 с):
     * любой вечный цикл теперь = ресет через ~1.3 с и автоперезапуск, а не
     * мёртвая плата до power cycle. Кормление: верх главного цикла +
     * board_wdt_reload() перед отложенной eFlash-записью слотов (gw_ctrl_poll).
     * Факт WDT-ресета виден в телеметрии следующего старта (wdt:). */
    {
        WDT_InitStruct_TypeDef wdt_cfg;
        WDT_StructInit(&wdt_cfg);
        wdt_cfg.Mode = WDT_MODE_RESET;
        wdt_cfg.Rstlen = WDT_RST_LEN_32;
        wdt_cfg.Timeout = WDT_TIME_PERIOD_15;
        WDT_Init(WDT0, &wdt_cfg);
        WDT_SetReloadCounter(WDT0, WDT_TIME_PERIOD_15);
        WDT_Enable(WDT0);
        WDT_ReloadCounter(WDT0);
    }
#endif

    char log[256];
    uint32_t tick = 0;

    for (;;) {
#if GW_WDT
        WDT_ReloadCounter(WDT0);        /* № 75: кормление собаки */
#endif
        tud_task();
        gw_ctrl_hook_poll();   /* № 65: конфиг-канал, неблокирующе */

        /* Обслуживание сквозной ретрансляции (прямой тракт): дренируем RX
           каждого канала ETH1 - до GW_DRAIN_BURST_MAX датаграмм за проход. */
        for (uint8_t ch = 0; ch < GW_CHANNEL_COUNT; ch++) {
            for (uint32_t drained = 0; drained < GW_DRAIN_BURST_MAX; drained++) {
                set_active_w5500(1);
                if (getSn_RX_RSR(ch) == 0) {
                    break;
                }
                uint32_t t0 = rdcycle();
                gateway_process_data_plane(ch);
                s_busy_cycles += rdcycle() - t0;
            }
        }

        /* Обратная ретрансляция: дренируем RX каждого канала ETH2 (ответы
           приемника/СШ источнику) - те же GW_DRAIN_BURST_MAX за проход. */
        for (uint8_t ch = 0; ch < GW_CHANNEL_COUNT; ch++) {
            for (uint32_t drained = 0; drained < GW_DRAIN_BURST_MAX; drained++) {
                set_active_w5500(2);
                if (getSn_RX_RSR(ch) == 0) {
                    break;
                }
                uint32_t t0 = rdcycle();
                gateway_process_reverse_plane(ch);
                s_busy_cycles += rdcycle() - t0;
            }
        }
        s_loop_count++;

#if GW_ENABLE_CORE1_RING
        /* M3-каркас: шаги Crypto Plane. В бою core1_crypto_step выполняет
         * СВОЙ цикл на втором ядре (для этого шаг и вынесен отдельно);
         * здесь однопоточная имитация для проверки порядка и бюджета. */
        (void)core1_crypto_step(GW_DRAIN_BURST_MAX);
        (void)core0_tx_step(GW_DRAIN_BURST_MAX);
#endif

        static uint32_t last_time = 0;
        uint32_t now = tusb_time_millis_api();
        if (now - last_time >= 2000) {
            uint32_t window_ms = now - last_time;
            last_time = now;
            tick++;
            bsp_led_toggle();

            /* Профилирование за окно: busy% времени CPU и среднее время обработки пакета.
               Такт CCLK принят 200 МГц (см. project_overview.md). */
            /* Агрегаты прямого тракта по каналам (для телеметрии - суммы) */
            uint32_t tot_rx = 0, tot_rx_b = 0, tot_tx = 0, tot_tx_b = 0, tot_drop = 0;
            for (uint8_t ch = 0; ch < GW_CHANNEL_COUNT; ch++) {
                tot_rx   += s_rx_packets[ch];
                tot_rx_b += s_rx_bytes[ch];
                tot_tx   += s_tx_packets[ch];
                tot_tx_b += s_tx_bytes[ch];
                tot_drop += s_drop_cnt[ch];
            }
            static uint32_t prev_busy = 0, prev_rx = 0, prev_loop = 0, prev_read = 0, prev_write = 0;
            uint32_t d_busy = s_busy_cycles - prev_busy;
            uint32_t d_rx   = tot_rx  - prev_rx;
            uint32_t d_loop = s_loop_count  - prev_loop;
            uint32_t d_read = s_read_cycles  - prev_read;
            uint32_t d_write = s_write_cycles - prev_write;
            prev_busy = s_busy_cycles;
            prev_rx   = tot_rx;
            prev_loop = s_loop_count;
            prev_read = s_read_cycles;
            prev_write = s_write_cycles;
            uint32_t total_cycles = window_ms * 200000UL;   /* мс -> циклы @200 МГц */
            /* 64-битная арифметика: d_busy*100 не влезает в uint32 (было переполнение -> BUSY 4-7%) */
            uint32_t busy_pct = total_cycles ? (uint32_t)(((uint64_t)d_busy * 100ULL) / total_cycles) : 0;
            uint32_t avg_cyc  = d_rx ? (d_busy / d_rx) : 0;   /* циклов CPU на пакет, без привязки к частоте */
            uint32_t read_cyc  = d_rx ? (d_read / d_rx) : 0;
            uint32_t write_cyc = d_rx ? (d_write / d_rx) : 0;

            /* Status W5500 #1 (статус Socket 0 = канал 0) */
            set_active_w5500(1);
            uint8_t ver1 = getVERSIONR();
            uint8_t phy1 = getPHYCFGR();
            uint8_t sr1  = getSn_SR(0);

            /* Status W5500 #2 */
            set_active_w5500(2);
            uint8_t ver2 = getVERSIONR();
            uint8_t phy2 = getPHYCFGR();
            uint8_t sr2  = getSn_SR(0);

            snprintf(log, sizeof(log),
                     "[%lu] ETH1(V=0x%02X P=0x%02X S0=0x%02X) | ETH2(V=0x%02X P=0x%02X S0=0x%02X) | RX:%lu (%lu B) -> TX:%lu (%lu B) Drop:%lu | REV R:%lu (%lu B) T:%lu (%lu B) D:%lu | LPS:%lu BUSY:%lu%% AVG:%lucyc R:%lucyc W:%lucyc\r\n",
                     (unsigned long)tick,
                     ver1, phy1, sr1,
                     ver2, phy2, sr2,
                     (unsigned long)tot_rx, (unsigned long)tot_rx_b,
                     (unsigned long)tot_tx, (unsigned long)tot_tx_b,
                     (unsigned long)tot_drop,
                     (unsigned long)s_rev_rx_packets, (unsigned long)s_rev_rx_bytes,
                     (unsigned long)s_rev_tx_packets, (unsigned long)s_rev_tx_bytes,
                     (unsigned long)s_rev_drop_cnt,
                     (unsigned long)(d_loop / 2UL),
                     (unsigned long)busy_pct,
                     (unsigned long)avg_cyc,
                     (unsigned long)read_cyc,
                     (unsigned long)write_cyc);
#if GW_ENABLE_CORE1_RING
            snprintf(log + strlen(log), sizeof(log) - strlen(log),
                     " | RB rx_full:%lu tx_full:%lu c1:%lu\r\n",
                     (unsigned long)s_rb_rx_full,
                     (unsigned long)s_rb_tx_full,
                     (unsigned long)s_rb_c1_done);
#endif
#if GW_CTRL
            /* № 66: обновление провайдеров ядра gwctl + строка телеметрии */
            {
                const gwctl_node_stats_t *gs = gwctl_node_stats();
                const gw_ctrl_stats_t *cs = gw_ctrl_stats();
                uint32_t db = tot_rx_b - s_ctrl_prev_rxb;
                s_ctrl_prev_rxb = tot_rx_b;
                s_ctrl_busy_x10 = busy_pct * 10u;
                s_ctrl_kbps_x10 = (uint32_t)((uint64_t)db * 80ULL /
                                             (window_ms ? window_ms : 1u));
                snprintf(log + strlen(log), sizeof(log) - strlen(log),
                         " | GWCTL h:%lu t:%lu cmd:%lu ack:%lu ro:%lu rd:%lu\r\n",
                         (unsigned long)gs->hello_sent,
                         (unsigned long)gs->telemetry_sent,
                         (unsigned long)gs->cmds_rx,
                         (unsigned long)gs->replies_sent,
                         (unsigned long)gs->reconfig_ok,
                         (unsigned long)gs->reconfig_deny);
                cdc_puts(log);
                /* № 68: видимость сервера Socket 7 в COM-телеметрии:
                 * sr7 = Sn_SR соксета (0x00 CLOSED / 0x13 INIT / 0x14
                 * LISTEN / 0x17 ESTABLISHED), of/lf = счётчики отказов.
                 * Отдельный cdc_puts: log[256] не вмещает обе строки. */
                board_set_active_w5500(2);
                {
                    /* № 71: kp = восстановлено/сгенерировано/ошибок пары;
                     * буфер 160: худший случай ~140 символов (9 u32), log2
                     * не обрезается (ловушка № 68 с snprintf) */
                    char log2[160];
                    snprintf(log2, sizeof(log2),
                             "S7 sr:0x%02X of:%lu lf:%lu fr:%lu ap:%lu "
                             "sl:%lu/%lu/%lu kp:%lu/%lu/%lu\r\n",
                             getSn_SR(GW_CTRL_SN),
                             (unsigned long)cs->open_fails,
                             (unsigned long)cs->listen_fails,
                             (unsigned long)cs->frames_ok,
                             (unsigned long)cs->applied,
                             (unsigned long)cs->slot_reads,
                             (unsigned long)cs->slot_saves,
                             (unsigned long)cs->slot_errors,
                             (unsigned long)cs->kp_restored,
                             (unsigned long)cs->kp_generated,
                             (unsigned long)cs->kp_errors);
                    cdc_puts(log2);
                    {
                        /* № 70: WG-линк — st: 0 нет wg-конфига, 1 initiation
                         * отправлен, 2 сессия установлена; m/me = медиа в
                         * туннель/отказы (№ 70-M3); буфер 144 — без обрезки
                         * в худшем случае (ловушка № 68) */
                        const wg_link_stats_t *ws = wg_link_stats();
                        char log3[160];
                        snprintf(log3, sizeof(log3),
                                 "WG st:%u try:%lu ok:%lu tx:%lu rx:%lu "
                                 "oe:%lu te:%lu m:%lu me:%lu kz:%lu "
                                 "wdt:%lu\r\n",
                                 (unsigned)ws->state,
                                 (unsigned long)ws->hs_tries,
                                 (unsigned long)ws->hs_ok,
                                 (unsigned long)ws->ctl_tx,
                                 (unsigned long)ws->ctl_rx,
                                 (unsigned long)ws->open_err,
                                 (unsigned long)ws->tx_err,
                                 (unsigned long)ws->media_tx,
                                 (unsigned long)ws->media_err,
                                 (unsigned long)s_kuz_ls_cyc,
                                 (unsigned long)CRU_IsActiveFlag_WDTHIT());
                        cdc_puts(log3);
                    }
                }
            }
#else
            cdc_puts(log);  /* дефолтная сборка: одна строка лога */
#endif
        }
    }

    return 0;
}
