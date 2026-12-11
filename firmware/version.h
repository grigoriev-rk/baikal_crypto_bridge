#ifndef GW_VERSION_H
#define GW_VERSION_H

/* BUILD_ID по-сборочно (to-do № 68, сделано в № 71): тег пришивается из
 * Makefile: CDEFS += -DGW_BUILD_TAG=v15_gwctrl | v15_def. Строку собирает
 * препроцессор (двухуровневый stringify) — кавычки в командной строке
 * не нужны (cmd.exe). Один тег виден и в ConfigResponse (build_id),
 * и в STATUS gwctl (fw) — телеметрия однозначно определяет сборку. */
#define GW_STR2_(x) #x
#define GW_STR_(x)  GW_STR2_(x)
#ifndef GW_BUILD_TAG
#define GW_BUILD_TAG v15_manual     /* сборка вне Makefile (fallback) */
#endif
#define GW_BUILD_ID GW_STR_(GW_BUILD_TAG)

#endif /* GW_VERSION_H */