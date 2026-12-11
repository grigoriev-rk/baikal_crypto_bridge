target extended-remote :3336
set confirm off
set mem inaccessible-by-default off

# Запись бинарника в оперативную память TCMA (0x40010000)
restore output/debug/blink_evu_li.bin binary 0x40010000

# Запуск выполнения из TCMA
monitor bmcu jump 0x40010000
quit
