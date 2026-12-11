target extended-remote :3336
set confirm off
set mem inaccessible-by-default off

# Стирание eFlash
monitor bmcu eFlash erase
monitor bmcu reset

# Запись бинарника в eFlash по базовому адресу 0xa0000000
restore output/debug/blink_evu_li.bin binary 0xa0000000

# Переход на выполнение в eFlash
monitor bmcu jump 0xa0000000
quit
