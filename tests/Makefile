# M1: юнит-тесты Кузнечик + MGM (native, без платы)
# M2a: юнит-тесты Стрибог + HMAC + KDF (native, без платы)
# Компилятор: portable WinLibs GCC из %LOCALAPPDATA%\baikal_tools (см. tools_install)
GCC := $(LOCALAPPDATA)\baikal_tools\winlibs\mingw64\bin\gcc.exe
WGDIR := ..\firmware\wg
CFLAGS := -std=c99 -O2 -Wall -Wextra -I$(WGDIR)

test_m1.exe: test_m1.c $(WGDIR)\kuznyechik.c $(WGDIR)\mgm.c
	$(GCC) $(CFLAGS) test_m1.c $(WGDIR)\kuznyechik.c $(WGDIR)\mgm.c -o $@

test_m2a.exe: test_m2a.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c
	$(GCC) $(CFLAGS) test_m2a.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c -o $@

test_m2b1.exe: test_m2b1.c vectors_m2b1.h $(WGDIR)\gost3410.c $(WGDIR)\gost3410_params.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c
	$(GCC) $(CFLAGS) test_m2b1.c $(WGDIR)\gost3410.c $(WGDIR)\gost3410_params.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c -o $@

# M5: LS-таблицы Кузнечика (эквивалентность + бенчмарк); нужен компилятор с ws2_32 для клиента
test_m5.exe: test_m5.c $(WGDIR)\kuznyechik.c $(WGDIR)\kuznyechik_ls.c $(WGDIR)\mgm.c
	$(GCC) $(CFLAGS) -DKUZ_LS_WITH_DECRYPT test_m5.c $(WGDIR)\kuznyechik.c $(WGDIR)\kuznyechik_ls.c $(WGDIR)\mgm.c -o $@

# M3: SPSC-кольцевой буфер (header-only); нативные треды Win32 для стресса
test_m3.exe: test_m3.c $(WGDIR)\ringbuffer.h
	$(GCC) $(CFLAGS) test_m3.c -o $@

# № 56: эквивалентность + бенчмарк mul128 MGM (u64 против побайтового эталона)
test_mgm_mul.exe: test_mgm_mul.c $(WGDIR)\mgm.c $(WGDIR)\kuznyechik.c
	$(GCC) $(CFLAGS) -DWG_MUL_REF_KEEP test_mgm_mul.c $(WGDIR)\mgm.c $(WGDIR)\kuznyechik.c -o $@

# № 58: кросс-тест C-кодека конфиг-канала (векторы из vectors_gwcfg.h)
test_gwcfg.exe: test_gwcfg.c vectors_gwcfg.h $(WGDIR)\gwcfg.c $(WGDIR)\gwcfg.h
	$(GCC) $(CFLAGS) test_gwcfg.c $(WGDIR)\gwcfg.c -o $@

# № 62: кросс-тест C-реализации gwctl (векторы из vectors_gwctl.h)
test_gwctl.exe: test_gwctl.c vectors_gwctl.h $(WGDIR)\gwctl.c $(WGDIR)\gwctl.h
	$(GCC) $(CFLAGS) test_gwctl.c $(WGDIR)\gwctl.c -o $@

# № 66: нативный тест протокольного ядра gwctl (периодика + диспетчер)
test_gwctl_node.exe: test_gwctl_node.c vectors_gwctl.h $(WGDIR)\gwctl_node.c $(WGDIR)\gwctl.c $(WGDIR)\gwctl.h
	$(GCC) $(CFLAGS) test_gwctl_node.c $(WGDIR)\gwctl_node.c $(WGDIR)\gwctl.c -o $@

# № 67: eFlash-слоты (NOR-мок: program=AND, erase=0xFFFFFFFF)
test_slots.exe: test_slots.c $(WGDIR)\slots.c $(WGDIR)\slots.h
	$(GCC) $(CFLAGS) test_slots.c $(WGDIR)\slots.c -o $@

# № 71: ключевая пара МК (генерация/рекорд/отпечаток) поверх RAM NOR-мока
test_keypair.exe: test_keypair.c vectors_m2b1.h $(WGDIR)\keypair.c $(WGDIR)\slots.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c $(WGDIR)\gost3410.c $(WGDIR)\gost3410_params.c
	$(GCC) $(CFLAGS) test_keypair.c $(WGDIR)\keypair.c $(WGDIR)\slots.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c $(WGDIR)\gost3410.c $(WGDIR)\gost3410_params.c -o $@

run_keypair: test_keypair.exe
	.\test_keypair.exe

m2c_client.exe: m2c_client.c $(WGDIR)\wg_handshake.c $(WGDIR)\wg_transport.c $(WGDIR)\wg_replay.c $(WGDIR)\gost3410.c $(WGDIR)\gost3410_params.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c $(WGDIR)\kuznyechik.c $(WGDIR)\mgm.c
	$(GCC) $(CFLAGS) -static m2c_client.c $(WGDIR)\wg_handshake.c $(WGDIR)\wg_transport.c $(WGDIR)\wg_replay.c $(WGDIR)\gost3410.c $(WGDIR)\gost3410_params.c $(WGDIR)\streebog.c $(WGDIR)\streebog_consts.c $(WGDIR)\kuznyechik.c $(WGDIR)\mgm.c -o $@ -lws2_32

run: run_m1 run_m2a run_m2b1 run_m5

run_m1: test_m1.exe
	.\test_m1.exe

run_m2a: test_m2a.exe
	.\test_m2a.exe

run_m2b1: test_m2b1.exe
	.\test_m2b1.exe

run_m5: test_m5.exe
	.\test_m5.exe

run_m3: test_m3.exe
	.\test_m3.exe

run_mgm_mul: test_mgm_mul.exe
	.\test_mgm_mul.exe

clean:
	del /Q test_m1.exe test_m2a.exe test_m2b1.exe test_m5.exe test_m3.exe test_mgm_mul.exe m2c_client.exe dbg_m5.exe dbg_m5.c

.PHONY: run run_m1 run_m2a run_m2b1 run_m5 run_m3 run_mgm_mul clean
