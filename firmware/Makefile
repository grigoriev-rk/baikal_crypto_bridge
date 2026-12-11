# See SDK/Tools/build/Makefile_template for more information
SDK_DIR = $(realpath $(CURDIR)/../SDK)

BOARD = EVU_LI_2_1
PRJ_NAME = baikal_cryptogateway

# ????? ??? TinyUSB ??? ????????? Baikal BE-U1000
CDEFS += -DCFG_TUSB_MCU=OPT_MCU_BMCU
CDEFS += -DBOARD_TUD_MAX_SPEED=OPT_MODE_HIGH_SPEED
CDEFS += -D_WIZCHIP_=5500
CFLAGS += -Wno-unused-parameter -Wno-missing-field-initializers

# ???????? ????? ????? TinyUSB CDC
# ??????? ???????????: debug-??????? SDK ?? ????????? ???????? ? -Og, ???
# ????????? ??????? ????? SPI-burst ? ????. -O2 ???????? ????????? ?????? ~2x.
OPT = 2

CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src/tusb.c
CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src/common/tusb_fifo.c
CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src/device/usbd_control.c
CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src/device/usbd.c
CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src/class/cdc/cdc_device.c
CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src/portable/bmcu/dcd_bmcu.c
CSRC += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/hw/bsp/bmcu/family.c
CSRC += $(CURDIR)/usb_descriptors.c

# HAL libs: eFlash and SPI
CSRC += $(SDK_DIR)/Drivers/HAL/Src/bmcu_eflash.c
CSRC += $(SDK_DIR)/Drivers/HAL/Src/bmcu_spi.c
# N75: HAL watchdog (WDT_DeInit/WDT_Init; ReloadCounter/Enable are inline)
CSRC += $(SDK_DIR)/Drivers/HAL/Src/bmcu_wdt.c
# CRU lib: needed for bsp_led_init (CRU_PIN_Init/StructInit are not part of
# prebuilt-built specs; without -O2 there were link issues)
CSRC += $(SDK_DIR)/Drivers/HAL/Src/bmcu_cru.c
CSRC += $(CURDIR)/wizchip/wizchip_conf.c
CSRC += $(CURDIR)/wizchip/W5500/w5500.c
CSRC += $(CURDIR)/wizchip/socket.c

# TinyUSB includes
INC_DIR += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/src
INC_DIR += $(SDK_DIR)/Middlewares/Third_Party/TinyUSB/hw
INC_DIR += $(CURDIR)
INC_DIR += $(CURDIR)/wizchip
INC_DIR += $(CURDIR)/wg

# M3-side Crypto Plane (N52): make GW_RING=1 enables SPSC-ring Core0->Core1
# (see development_history.md, session v11).
ifneq ($(GW_RING),)
CDEFS += -DGW_ENABLE_CORE1_RING=$(GW_RING)
endif

# N65: control channel: make GW_CTRL=1 adds Socket 7 TCP-server
# (ETH2 :9999, gwcfg/gw_ctrl). Replaces stubs (v11/v12).
ifeq ($(GW_CTRL),1)
CDEFS += -DGW_CTRL=1
# N70-M3+: LS-tables placed (M5) into TCMA 0x40010000 (x58 faster,
# SRAM path kept). mgm/WG code waits for tables_ready.
CDEFS += -DKUZ_LS_ENABLE=1 -DKUZ_LS_TCMA=1
CSRC += $(CURDIR)/wg/gw_ctrl.c
CSRC += $(CURDIR)/wg/gwcfg.c
CSRC += $(CURDIR)/wg/gwctl.c
CSRC += $(CURDIR)/wg/gwctl_node.c
# N69: persistent config/keypair slots (eFlash main array, base 0xA003F000)
CSRC += $(CURDIR)/wg/slots.c
CSRC += $(CURDIR)/wg/slots_eflash.c
# N71: device keypair + GOST R 34.10-2012 verify (streebog); without
# GW_CTRL these modules are stubs returning 0
CSRC += $(CURDIR)/wg/keypair.c
CSRC += $(CURDIR)/wg/streebog.c
CSRC += $(CURDIR)/wg/streebog_consts.c
CSRC += $(CURDIR)/wg/gost3410.c
CSRC += $(CURDIR)/wg/gost3410_params.c
# N70: WG-link to GS (handshake + transport + gwctl telemetry);
# python mirror lives in m2c_client (see docs)
CSRC += $(CURDIR)/wg/wg_handshake.c
CSRC += $(CURDIR)/wg/wg_transport.c
CSRC += $(CURDIR)/wg/wg_replay.c
CSRC += $(CURDIR)/wg/kuznyechik.c
CSRC += $(CURDIR)/wg/mgm.c
CSRC += $(CURDIR)/wg/wg_link.c
endif

# N71 (todo N68): BUILD_ID embedded in binary, reported in ConfigResponse and
# STATUS; default/staged builds distinguished (firmware/version.h, stringify)
BUILD_TAG ?= v18f

# N75: WDT0 (max ~1.3 s, TOP_USER_15) as safety net for the v18d SPI-guard:
# any infinite loop = reset after ~1.3 s + auto-restart, not a dead board.
# Feeding: main loop top + board_wdt_reload() before eFlash slot write.
# Disable: make GW_WDT=0 (native tests build without this flag).
GW_WDT ?= 1
CDEFS += -DGW_WDT=$(GW_WDT)
ifeq ($(GW_CTRL),1)
CDEFS += -DGW_BUILD_TAG=$(BUILD_TAG)_gwctrl
else
CDEFS += -DGW_BUILD_TAG=$(BUILD_TAG)_def
endif

# Include the main makefile
include $(SDK_DIR)/Tools/build/common.mk
