# -*- coding: utf-8 -*-
"""Генератор презентации Vision Day 2026 (стиль Актив/Рутокен).

Собирает docs/presents/vision_day_2026.pptx из контента, согласованного
с docs/presents/vision_day_poc.md и docs/presents/vision_day_platform_strategy.md.

Запуск:  python tools/build_vision_day_pptx.py
Зависимости: python-pptx
"""

import os
import re
import sys
import urllib.request

# Кириллица в консоли/редиректах (Windows по умолчанию cp1252)
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, 'reconfigure'):
        _stream.reconfigure(encoding='utf-8', errors='replace')

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.normpath(os.path.join(HERE, '..', 'docs', 'presents'))
ASSETS_DIR = os.path.join(OUT_DIR, 'assets')
OUT_PATH = os.path.join(OUT_DIR, 'vision_day_2026_v2.pptx')
PINOUT_IMG = os.path.join(ASSETS_DIR, 'board_pinout.png')

# ----------------------------------------------------------------------------
# Палитра (извлечена из CSS rutoken.ru: акцент #e95a0c, заголовки #212529)
# ----------------------------------------------------------------------------
ACCENT = RGBColor(0xE9, 0x5A, 0x0C)       # фирменный оранжево-красный (rutoken.ru)
ACCENT_DARK = RGBColor(0xB8, 0x43, 0x05)  # тёмный оттенок акцента
DARK = RGBColor(0x21, 0x25, 0x29)         # цвет заголовков rutoken.ru (почти чёрный)
INK = RGBColor(0x33, 0x37, 0x3B)          # основной текст
GRAY = RGBColor(0x6C, 0x75, 0x7D)         # вторичный текст (сайт)
LIGHT = RGBColor(0xF2, 0xF5, 0xF8)        # фон карточек
LIGHT_BLUE = RGBColor(0xE3, 0xED, 0xF5)   # голубой фон карточек
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
LINE = RGBColor(0xDE, 0xE2, 0xE6)         # линии (сайт: #dee2e6)

FONT = 'Arial'

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

# Контентные константы
AUTHOR = 'Григорьев Роман'
BRAND = 'РУТОКЕН'
TOTAL_MAIN = 11  # число основных слайдов (без резерва)


def probe_brand_colors():
    """Справочно: частота HEX-цветов на главной rutoken.ru (печатает топ-10)."""
    try:
        req = urllib.request.Request(
            'https://www.rutoken.ru/',
            headers={'User-Agent': 'Mozilla/5.0 (brand-color probe)'})
        html = urllib.request.urlopen(req, timeout=15).read().decode('utf-8', 'ignore')
        colors = re.findall(r'#[0-9a-fA-F]{6}\b', html)
        freq = {}
        for c in colors:
            key = c.lower()
            freq[key] = freq.get(key, 0) + 1
        top = sorted(freq.items(), key=lambda kv: -kv[1])[:10]
        print('Top-10 HEX на rutoken.ru (справочно):')
        for c, n in top:
            print('  %s x%d' % (c, n))
    except Exception as e:
        print('Бренд-проба недоступна: %s' % e)


# ----------------------------------------------------------------------------
# Базовые помощники
# ----------------------------------------------------------------------------
def blank_slide(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def rect(slide, x, y, w, h, fill=None, line_color=None, line_w=None,
         shape=MSO_SHAPE.RECTANGLE):
    sp = slide.shapes.add_shape(shape, x, y, w, h)
    if fill is None:
        sp.fill.background()
    else:
        sp.fill.solid()
        sp.fill.fore_color.rgb = fill
    if line_color is None:
        sp.line.fill.background()
    else:
        sp.line.color.rgb = line_color
        sp.line.width = line_w or Pt(1)
    sp.shadow.inherit = False
    return sp


def textbox(slide, x, y, w, h, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    return tb, tf


def set_run(run, text, size, color=INK, bold=False, italic=False, font=FONT):
    run.text = text
    f = run.font
    f.name = font
    f.size = Pt(size)
    f.color.rgb = color
    f.bold = bold
    f.italic = italic


def para(tf, text, size, color=INK, bold=False, italic=False,
         align=PP_ALIGN.LEFT, space_before=0, space_after=0, first=False,
         bullet=None, line_spacing=None):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.space_before = Pt(space_before)
    p.space_after = Pt(space_after)
    if line_spacing:
        p.line_spacing = line_spacing
    if bullet:
        r0 = p.add_run()
        set_run(r0, bullet + ' ', size, ACCENT, bold=True)
    r = p.add_run()
    set_run(r, text, size, color, bold, italic)
    return p


def rich_para(tf, chunks, align=PP_ALIGN.LEFT, space_before=0, space_after=0,
              first=False, line_spacing=None):
    """chunks: список кортежей (text, size, color, bold)."""
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.space_before = Pt(space_before)
    p.space_after = Pt(space_after)
    if line_spacing:
        p.line_spacing = line_spacing
    for text, size, color, bold in chunks:
        r = p.add_run()
        set_run(r, text, size, color, bold)
    return p

def brand_header(slide, title, kicker=None, num=None, total=None):
    """Шапка в стиле Рутокен: акцентная лента слева, кикер, заголовок."""
    rect(slide, 0, 0, Inches(0.14), SLIDE_H, fill=ACCENT)          # боковая лента
    rect(slide, 0, 0, SLIDE_W, Inches(0.06), fill=DARK)            # верхняя линия
    y = Inches(0.42)
    if kicker:
        tb, tf = textbox(slide, Inches(0.55), y, Inches(11.5), Inches(0.3))
        para(tf, kicker.upper(), 11, ACCENT, bold=True, first=True)
        y = y + Inches(0.34)
    tb, tf = textbox(slide, Inches(0.55), y, Inches(12.2), Inches(0.9))
    para(tf, title, 27, DARK, bold=True, first=True)
    rect(slide, Inches(0.55), y + Inches(1.02), Inches(1.6), Pt(2.6), fill=ACCENT)
    if num is not None:
        tb, tf = textbox(slide, Inches(12.1), Inches(7.08), Inches(1.1), Inches(0.3))
        para(tf, '%d / %d' % (num, total), 10, GRAY, first=True, align=PP_ALIGN.RIGHT)


def footer(slide, text='Vision Day 2026 · Григорьев Роман · Актив/Рутокен'):
    tb, tf = textbox(slide, Inches(0.55), Inches(7.08), Inches(9), Inches(0.3))
    para(tf, text, 10, GRAY, first=True)


def notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text


def card(slide, x, y, w, h, title, body, accent=ACCENT, fill=LIGHT,
         title_size=14, body_size=12, body_color=INK, title_color=DARK):
    """Карточка с цветной боковой полосой."""
    rect(slide, x, y, w, h, fill=fill)
    rect(slide, x, y, Pt(3.2), h, fill=accent)
    tb, tf = textbox(slide, x + Inches(0.22), y + Inches(0.14),
                     w - Inches(0.4), h - Inches(0.26))
    para(tf, title, title_size, title_color, bold=True, first=True)
    if body:
        if isinstance(body, str):
            body = [body]
        for line in body:
            para(tf, line, body_size, body_color, space_before=4, line_spacing=1.05)
    return tf


def chip(slide, x, y, w, h, text, fill=LIGHT_BLUE, color=DARK, size=11, bold=True):
    rect(slide, x, y, w, h, fill=fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE)
    tb, tf = textbox(slide, x + Inches(0.08), y, w - Inches(0.16), h,
                     anchor=MSO_ANCHOR.MIDDLE)
    para(tf, text, size, color, bold=bold, align=PP_ALIGN.CENTER, first=True)


def arrow(slide, x, y, w, h, fill=DARK):
    return rect(slide, x, y, w, h, fill=fill, shape=MSO_SHAPE.RIGHT_ARROW)



def add_title_slide(prs):
    s = blank_slide(prs)
    rect(s, 0, 0, SLIDE_W, SLIDE_H, fill=WHITE)
    rect(s, 0, 0, Inches(0.14), SLIDE_H, fill=ACCENT)
    rect(s, Inches(8.9), 0, Inches(4.43), SLIDE_H, fill=DARK)
    # Брендовый блок
    tb, tf = textbox(s, Inches(0.6), Inches(0.5), Inches(5), Inches(0.4))
    rich_para(tf, [(BRAND, 20, ACCENT, True), ('   компания «Актив»', 12, GRAY, False)], first=True)
    # Заголовок
    tb, tf = textbox(s, Inches(0.6), Inches(2.2), Inches(8), Inches(2.6))
    para(tf, 'Криптомост на Байкале', 40, DARK, bold=True, first=True)
    para(tf, 'и планирование аппаратных платформ', 40, DARK, bold=True, space_before=2)
    para(tf, 'Proof of Concept на отечественном микроконтроллере + концепция обоснованного выбора платформ',
         16, GRAY, space_before=14)
    # Нижняя строка
    tb, tf = textbox(s, Inches(0.6), Inches(6.4), Inches(8), Inches(0.6))
    para(tf, AUTHOR, 16, INK, bold=True, first=True)
    para(tf, 'Vision Day 2026 · выступление 7 минут + 5 минут вопросы', 12, GRAY, space_before=2)
    # Правая тёмная панель
    tb, tf = textbox(s, Inches(9.35), Inches(2.4), Inches(3.6), Inches(3))
    para(tf, 'Baikal BE-U1000', 18, WHITE, bold=True, first=True)
    para(tf, 'ГОСТ Р 34.12-2015', 14, RGBColor(0xC8, 0xD8, 0xE8), space_before=10)
    para(tf, 'WireGuard (экспериментальный)', 14, RGBColor(0xC8, 0xD8, 0xE8), space_before=6)
    para(tf, 'без отдельного SE', 14, RGBColor(0xC8, 0xD8, 0xE8), space_before=6)
    para(tf, 'ориентир ≥ 10 Мбит/с', 14, RGBColor(0xC8, 0xD8, 0xE8), space_before=6)
    notes(s, '[Титул, ~20 сек]\nДобрый день. Два связанных результата: (1) практически проверенный прототип '
             'Криптомоста на отечественном микроконтроллере Байкал и (2) концепция, которая превращает '
             'результаты такого эксперимента в системное планирование аппаратных платформ Рутокен.')


def add_s2_problem(prs):
    s = blank_slide(prs)
    brand_header(s, 'Какую аппаратную платформу выбрать для Криптомоста?',
                 kicker='Задача', num=2, total=TOTAL_MAIN)
    y = Inches(2.1)
    card(s, Inches(0.55), y, Inches(3.95), Inches(2.6),
         'Реестровость ≠ пригодность',
         ['BE-U1000 имеет подтверждённый 2-й уровень в реестре российской радиоэлектронной продукции.',
          'Но паспорт компонента не отвечает на главный вопрос: можно ли на нём реализовать функции Криптомоста?'])
    card(s, Inches(4.7), y, Inches(3.95), Inches(2.6),
         'Криптография без отдельного SE',
         ['Можно ли выполнять необходимые криптографические операции прямо на микроконтроллере, '
          'без отдельного защищённого элемента?',
          'Это ключевая неопределённость архитектуры.'], accent=DARK, fill=LIGHT_BLUE)
    card(s, Inches(8.85), y, Inches(3.95), Inches(2.6),
         'Цена ошибки — инвестиции',
         ['Начать полноценную разработку без проверки — риск вложений в платформу, '
          'которая не потянет продукт.',
          'Неопределённость нужно снять до разработки.'], accent=GRAY)
    # Вывод-лента
    rect(s, Inches(0.55), Inches(5.2), Inches(12.25), Inches(1.1), fill=DARK)
    tb, tf = textbox(s, Inches(0.85), Inches(5.2), Inches(11.7), Inches(1.1),
                     anchor=MSO_ANCHOR.MIDDLE)
    para(tf, 'Ответ даёт измеренный эксперимент, а не паспорт компонента', 18, WHITE,
         bold=True, first=True)
    footer(s)
    notes(s, '[~40 сек]\nКриптомосту нужны разные исполнения под разные требования. Байкал BE-U1000 — '
             'реестровый отечественный МК, но реестровость не доказывает пригодность. Главные вопросы: '
             'тянет ли МК криптографию и можно ли обойтись без отдельного защищённого элемента. '
             'Снимать неопределённость дешевле экспериментом, чем разработкой.')


def add_s3_idea(prs):
    s = blank_slide(prs)
    brand_header(s, 'PoC «Криптомост на Байкале»: что делаем',
                 kicker='Часть 1 · Proof of Concept', num=3, total=TOTAL_MAIN)
    y = Inches(2.05)
    tb, tf = textbox(s, Inches(0.55), y, Inches(12.2), Inches(0.8))
    rich_para(tf, [
        ('Экспериментальный прототип: ', 15, INK, True),
        ('BE-U1000 принимает сетевой трафик, шифрует его на ГОСТ-алгоритмах прямо на микроконтроллере '
         '(без отдельного SE) и передаёт на демонстрационный сервер через экспериментальный канал '
         'на основе WireGuard.', 15, INK, False)], first=True, line_spacing=1.1)
    # Результаты — 4 карточки
    y = Inches(3.1)
    w, h = Inches(2.95), Inches(2.1)
    card(s, Inches(0.55), y, w, h, '1 · Работающий стенд',
         ['Сквозной защищённый тракт: источник → шлюз → сервер → приёмник.'],
         title_size=13, body_size=11.5)
    card(s, Inches(3.65), y, w, h, '2 · Протокол измерений',
         ['Скорость, задержка, потери, память.', 'Ориентир: ≥ 10 Мбит/с в течение часа.'],
         title_size=13, body_size=11.5, accent=DARK, fill=LIGHT_BLUE)
    card(s, Inches(6.75), y, w, h, '3 · Заключение о применимости',
         ['Подтверждённые возможности и ограничения BE-U1000 без SE.'],
         title_size=13, body_size=11.5)
    card(s, Inches(9.85), y, w, h, '4 · Матрица архитектур',
         ['Сравнение: SE, МК ± SE, прикладной процессор ± SE.'],
         title_size=13, body_size=11.5, accent=DARK, fill=LIGHT_BLUE)
    # Лестница классов защиты
    yl = Inches(5.5)
    tb, tf = textbox(s, Inches(0.55), yl, Inches(12.2), Inches(0.3))
    para(tf, 'ОРИЕНТИРЫ ПО КЛАССАМ ЗАЩИТЫ', 10.5, ACCENT, bold=True, first=True)
    yl = yl + Inches(0.32)
    # Ступень 1-2: PoC без SE
    rect(s, Inches(0.55), yl, Inches(7.4), Inches(0.75), fill=LIGHT_BLUE)
    tb, tf = textbox(s, Inches(0.75), yl, Inches(7.0), Inches(0.75), anchor=MSO_ANCHOR.MIDDLE)
    rich_para(tf, [
        ('PoC: МК без SE → ', 13, DARK, True),
        ('КС1–КС2', 13, ACCENT, True),
        (' (оценочно; подтверждается испытаниями и документированием)', 12, INK, False)],
        first=True)
    arrow(s, Inches(8.05), yl + Inches(0.17), Inches(0.5), Inches(0.4), fill=GRAY)
    # Ступень 3: с SE
    rect(s, Inches(8.65), yl, Inches(4.15), Inches(0.75), fill=DARK)
    tb, tf = textbox(s, Inches(8.85), yl, Inches(3.8), Inches(0.75), anchor=MSO_ANCHOR.MIDDLE)
    rich_para(tf, [
        ('МК + SE → ', 13, WHITE, True),
        ('теоретически КС3', 13, RGBColor(0xFF, 0xC8, 0x9E), True)], first=True)
    para(tf, 'рассматривается за пределами PoC', 10.5, RGBColor(0xC8, 0xD8, 0xE8), space_before=1)
    tb, tf = textbox(s, Inches(0.55), Inches(6.55), Inches(12.2), Inches(0.45))
    para(tf, 'Каждый результат PoC — это данные для решения: продолжать разработку, изменить требования '
             'или выбрать другую архитектуру.', 12.5, GRAY, italic=True, first=True)
    footer(s)
    notes(s, '[~45 сек]\nСуть PoC: шифрование выполняется на самом МК. Четыре измеримых результата: стенд, '
             'протокол измерений (≥ 10 Мбит/с), заключение о применимости, матрица архитектур. '
             'По классам защиты: исполнение без SE ориентируется на КС1–КС2 (оценочно), а вариант с '
             'отдельным SE, который рассмотрим за пределами хакатона, потенциально открывает путь к КС3.')



def add_s4_architecture(prs):
    s = blank_slide(prs)
    brand_header(s, 'Архитектура PoC: шифрование на микроконтроллере',
                 kicker='Часть 1 · Proof of Concept', num=4, total=TOTAL_MAIN)
    # ---- Схема тракта ----
    y_top = Inches(2.35)
    h_box = Inches(1.5)
    # Источник
    rect(s, Inches(0.55), y_top, Inches(1.9), h_box, fill=LIGHT)
    tb, tf = textbox(s, Inches(0.65), y_top + Inches(0.12), Inches(1.7), h_box - Inches(0.24))
    para(tf, 'ИСТОЧНИК', 13, DARK, bold=True, first=True)
    para(tf, 'IP-камера / ноутбук', 11, GRAY, space_before=4)
    para(tf, 'видеотрафик UDP', 11, GRAY, space_before=2)
    arrow(s, Inches(2.55), y_top + Inches(0.55), Inches(0.75), Inches(0.4))
    # Шлюз
    gx, gw = Inches(3.4), Inches(3.6)
    rect(s, gx, y_top, gw, h_box, fill=DARK)
    tb, tf = textbox(s, gx + Inches(0.15), y_top + Inches(0.1), gw - Inches(0.3), h_box - Inches(0.2))
    para(tf, 'КРИПТОШЛЮЗ', 14, WHITE, bold=True, first=True)
    para(tf, 'BE-U1000 · EVU-LI-2.1', 11, RGBColor(0xC8, 0xD8, 0xE8), space_before=3)
    para(tf, 'ГОСТ на МК · WireGuard', 11, RGBColor(0xC8, 0xD8, 0xE8), space_before=2)
    para(tf, 'без отдельного SE', 11, RGBColor(0xFF, 0xC8, 0xCB), space_before=2, bold=True)
    arrow(s, gx + gw + Inches(0.1), y_top + Inches(0.55), Inches(0.75), Inches(0.4), fill=ACCENT)
    # Сервер
    rect(s, Inches(7.95), y_top, Inches(2.3), h_box, fill=LIGHT)
    tb, tf = textbox(s, Inches(8.05), y_top + Inches(0.12), Inches(2.1), h_box - Inches(0.24))
    para(tf, 'ДЕМОНСТРАЦИОННЫЙ СЕРВЕР', 12, DARK, bold=True, first=True)
    para(tf, 'расшифрование, контроль целостности', 10.5, GRAY, space_before=4)
    arrow(s, Inches(10.35), y_top + Inches(0.55), Inches(0.6), Inches(0.4))
    # Приёмник
    rect(s, Inches(11.05), y_top, Inches(1.75), h_box, fill=LIGHT)
    tb, tf = textbox(s, Inches(11.15), y_top + Inches(0.12), Inches(1.55), h_box - Inches(0.24))
    para(tf, 'ПРИЁМНИК', 13, DARK, bold=True, first=True)
    para(tf, 'VLC / обработчик', 11, GRAY, space_before=4)
    # Подписи интерфейсов
    tb, tf = textbox(s, Inches(2.4), y_top + Inches(1.55), Inches(1.2), Inches(0.3))
    para(tf, 'ETH1', 10, GRAY, first=True, align=PP_ALIGN.CENTER)
    tb, tf = textbox(s, Inches(7.15), y_top + Inches(1.55), Inches(1.0), Inches(0.3))
    para(tf, 'ETH2', 10, GRAY, first=True, align=PP_ALIGN.CENTER)
    # Защищаемый сегмент
    seg_y = Inches(4.0)
    rect(s, Inches(3.4), seg_y, Inches(6.85), Inches(0.5), fill=LIGHT_BLUE)
    tb, tf = textbox(s, Inches(3.55), seg_y, Inches(6.6), Inches(0.5), anchor=MSO_ANCHOR.MIDDLE)
    para(tf, 'Защищаемый сегмент Шлюз ↔ Сервер шлюза: экспериментальный WireGuard-канал, ГОСТ · ориентир ≥ 10 Мбит/с',
         11, DARK, bold=True, first=True, align=PP_ALIGN.CENTER)
    # ---- Плата (стилизованная иллюстрация) ----
    draw_board(s, Inches(0.55), Inches(4.75), Inches(4.2), Inches(1.75))
    # ---- ТТХ ----
    y = Inches(4.75)
    rows = [
        ('ПЛАТФОРМА', 'BE-U1000: 3× RISC-V @ 200 МГц · eFlash/SRAM · 2-й уровень реестра РФ'),
        ('СЕТЬ', '2× W5500 по SPI (≥ 12 МГц) · UDP-тракт «точка-точка» · часовой нагрузочный тест'),
        ('КРИПТОГРАФИЯ', 'ГОСТ «Кузнечик»/«Магма» на Core 1 · инструкции xgost · экспериментальный WireGuard · ≥ 10 Мбит/с'),
    ]
    yy = y
    for label, value in rows:
        rect(s, Inches(5.05), yy, Inches(7.75), Inches(0.56), fill=LIGHT)
        rect(s, Inches(5.05), yy, Pt(3.2), Inches(0.56), fill=ACCENT)
        tb, tf = textbox(s, Inches(5.25), yy, Inches(1.65), Inches(0.56), anchor=MSO_ANCHOR.MIDDLE)
        para(tf, label, 11, DARK, bold=True, first=True)
        tb, tf = textbox(s, Inches(7.0), yy, Inches(5.7), Inches(0.56), anchor=MSO_ANCHOR.MIDDLE)
        para(tf, value, 11, INK, first=True, line_spacing=1.0)
        yy = yy + Inches(0.62)
    footer(s)
    notes(s, '[~50 сек]\nТракт: источник → шлюз на BE-U1000 → демонстрационный сервер → приёмник; шлюз '
             'имитирует приёмник, сервер — источник. Ключевые ТТХ: три ядра RISC-V 200 МГц, два W5500, '
             'ГОСТ на Core 1 с аппаратными инструкциями xgost, ориентир ≥ 10 Мбит/с за час теста. '
             'Шифрование на самом МК, без отдельного SE.')


def draw_board(s, x, y, w, h):
    """Стилизованная иллюстрация отладочной платы EVU-LI-2.1 (нативные фигуры)."""
    rect(s, x, y, w, h, fill=RGBColor(0x26, 0x32, 0x38))                 # текстолит
    rect(s, x + Inches(0.08), y + Inches(0.08), w - Inches(0.16), h - Inches(0.16),
         fill=None, line_color=RGBColor(0x45, 0x5A, 0x64), line_w=Pt(1))  # кант платы
    # Крепёжные отверстия
    for dx in (Inches(0.14), w - Inches(0.26)):
        for dy in (Inches(0.14), h - Inches(0.26)):
            rect(s, x + dx, y + dy, Inches(0.12), Inches(0.12),
                 fill=RGBColor(0x26, 0x32, 0x38), shape=MSO_SHAPE.OVAL)
    # Главный чип BE-U1000
    cx, cy, cw, ch = x + w / 2 - Inches(0.55), y + h / 2 - Inches(0.42), Inches(1.1), Inches(0.84)
    rect(s, cx, cy, cw, ch, fill=RGBColor(0x37, 0x47, 0x4F))
    rect(s, cx + Inches(0.09), cy + Inches(0.09), cw - Inches(0.18), ch - Inches(0.18), fill=DARK)
    tb, tf = textbox(s, cx, cy + Inches(0.16), cw, Inches(0.55), anchor=MSO_ANCHOR.MIDDLE)
    para(tf, 'BE-U1000', 12, WHITE, bold=True, first=True, align=PP_ALIGN.CENTER)
    para(tf, '3× RISC-V 200 МГц', 8, RGBColor(0xB0, 0xBE, 0xC5), align=PP_ALIGN.CENTER)
    # Два W5500
    for wx, wtag in ((x + Inches(1.05), 'W5500 #1'), (x + w - Inches(1.55), 'W5500 #2')):
        rect(s, wx, y + Inches(0.28), Inches(0.5), Inches(0.5), fill=RGBColor(0x45, 0x5A, 0x64))
        tb, tf = textbox(s, wx - Inches(0.25), y + Inches(0.8), Inches(1.0), Inches(0.25))
        para(tf, wtag, 8, RGBColor(0xB0, 0xBE, 0xC5), first=True, align=PP_ALIGN.CENTER)
    # Ethernet-разъёмы по краям
    for ex, etag in ((x + Inches(0.32), 'ETH1'), (x + w - Inches(0.82), 'ETH2')):
        rect(s, ex, y + Inches(0.22), Inches(0.5), Inches(0.62), fill=RGBColor(0xC0, 0xA5, 0x4E))
        tb, tf = textbox(s, ex - Inches(0.1), y + Inches(0.86), Inches(0.7), Inches(0.22))
        para(tf, etag, 8.5, WHITE, bold=True, first=True, align=PP_ALIGN.CENTER)
    # USB-C снизу по центру
    rect(s, x + w / 2 - Inches(0.3), y + h - Inches(0.32), Inches(0.6), Inches(0.16),
         fill=RGBColor(0x90, 0xA4, 0xAE))
    tb, tf = textbox(s, x + w / 2 - Inches(0.6), y + h - Inches(0.16), Inches(1.2), Inches(0.16))
    para(tf, 'USB-C', 7.5, RGBColor(0xB0, 0xBE, 0xC5), first=True, align=PP_ALIGN.CENTER)
    # Подпись под иллюстрацией
    tb, tf = textbox(s, x, y + h + Inches(0.02), w, Inches(0.25))
    para(tf, 'Отладочная плата EVU-LI-2.1 (стилизованная схема)', 9.5, GRAY,
         italic=True, first=True, align=PP_ALIGN.CENTER)



def add_s5_hypotheses(prs):
    s = blank_slide(prs)
    brand_header(s, 'Проверяемые гипотезы и критерии успеха',
                 kicker='Часть 1 · Proof of Concept', num=5, total=TOTAL_MAIN)
    y = Inches(2.1)
    w, h = Inches(6.0), Inches(1.85)
    card(s, Inches(0.55), y, w, h, 'H1 · Техническая: функции Криптомоста на BE-U1000 без SE',
         ['Шифрование трафика на ГОСТ-алгоритмах выполняется на МК, расшифрование на сервере; '
          'корректность восстановленных данных подтверждена.'])
    card(s, Inches(6.8), y, w, h, 'H2 · Техническая: производительность достаточна',
         ['Устойчивая передача не менее 10 Мбит/с полезных данных в течение часа; '
          'фиксируются скорость, задержка, потери, память.'], accent=DARK, fill=LIGHT_BLUE)
    card(s, Inches(0.55), y + Inches(2.0), w, h, 'H3 · Продуктовая: эксперимент обосновывает следующий шаг',
         ['Заключение: для каких нагрузок платформу рассматривать дальше и что закрыть до разработки.'])
    card(s, Inches(6.8), y + Inches(2.0), w, h, 'H4 · Дополнительная: опыт PoC — основа планирования платформ',
         ['Результаты эксперимента включаются в сопоставимое описание архитектур '
          '(мост к части 2 выступления).'], accent=DARK, fill=LIGHT_BLUE)
    # Критерии
    rect(s, Inches(0.55), Inches(6.1), Inches(12.25), Inches(0.62), fill=LIGHT)
    tb, tf = textbox(s, Inches(0.8), Inches(6.1), Inches(11.9), Inches(0.62), anchor=MSO_ANCHOR.MIDDLE)
    rich_para(tf, [
        ('Критерии приёмки K1–K6: ', 12.5, DARK, True),
        ('сквозная передача · корректность и целостность · часовой тест ≥ 10 Мбит/с · '
         'воспроизводимый комплект · заключение о применимости · матрица архитектур', 12.5, INK, False)],
        first=True)
    footer(s)
    notes(s, '[~35 сек]\nЧетыре гипотезы: две технические (реализуемость и 10 Мбит/с), продуктовая '
             '(эксперимент обосновывает следующий шаг) и дополнительная (результаты годятся для '
             'планирования платформ). Критерии приёмки делают результат проверяемым.')




def add_s6_bridge(prs):
    s = blank_slide(prs)
    brand_header(s, 'От одного эксперимента — к системе планирования',
                 kicker='Мост · Часть 1 → Часть 2', num=6, total=TOTAL_MAIN)
    # Слева — результат PoC
    y = Inches(2.15)
    card(s, Inches(0.55), y, Inches(4.35), Inches(1.9), 'Результат PoC — данные',
         ['Паспорт BE-U1000 пополняется фактами:',
          '· производительность и её пределы;',
          '· ограничения памяти и ПО;',
          '· криптография без отдельного SE.'],
         title_size=14, body_size=11.5)
    arrow(s, Inches(4.98), Inches(2.8), Inches(0.55), Inches(0.5), fill=ACCENT)
    # Справа — концепция
    card(s, Inches(5.62), y, Inches(7.18), Inches(1.9), 'Концепция — система решений',
         ['Единый формат планирования платформ для всех продуктов: профили требований · '
          'матрица архитектур · реестр рисков · план применения и правила пересмотра.'],
         title_size=14, body_size=12, accent=DARK, fill=LIGHT_BLUE)
    # ---- Тепловая карта применимости (иллюстративно) ----
    yt = Inches(4.35)
    tb, tf = textbox(s, Inches(0.55), yt, Inches(7.2), Inches(0.3))
    para(tf, 'ПРОФИЛИ НАГРУЗКИ И ПРИМЕНИМОСТЬ АРХИТЕКТУР (ИЛЛЮСТРАТИВНО)', 10, ACCENT, bold=True, first=True)
    x0, y0 = Inches(0.55), yt + Inches(0.34)
    lw, cw_, ch_ = Inches(2.3), Inches(1.55), Inches(0.46)
    cols = ['10 Мбит/с', '50 Мбит/с', '200+ Мбит/с']
    rows_t = [
        ('МК без SE · PoC', [DARK, ACCENT, LINE]),
        ('МК + SE', [DARK, DARK, ACCENT]),
        ('Прикладной ЦП', [DARK, DARK, DARK]),
    ]
    for j, cname in enumerate(cols):
        tb, tf = textbox(s, x0 + lw + j * cw_, y0, cw_, Inches(0.32), anchor=MSO_ANCHOR.MIDDLE)
        para(tf, cname, 10.5, DARK, bold=True, first=True, align=PP_ALIGN.CENTER)
    yy = y0 + Inches(0.36)
    for rname, cells in rows_t:
        tb, tf = textbox(s, x0 + Inches(0.06), yy, lw - Inches(0.1), ch_, anchor=MSO_ANCHOR.MIDDLE)
        para(tf, rname, 11, INK, bold=True, first=True)
        for j, cfill in enumerate(cells):
            rect(s, x0 + lw + j * cw_, yy, cw_ - Inches(0.06), ch_, fill=cfill)
        yy = yy + ch_ + Inches(0.05)
    tb, tf = textbox(s, Inches(0.55), yy + Inches(0.02), Inches(7.2), Inches(0.55))
    rich_para(tf, [
        ('■', 11, DARK, True), (' пригодна   ', 10.5, GRAY, False),
        ('■', 11, ACCENT, True), (' на грани — проверить испытанием   ', 10.5, GRAY, False),
        ('■', 11, LINE, True), (' не пригодна. Фактические границы даёт PoC и последующие испытания.',
         10.5, GRAY, False)], first=True, line_spacing=1.1)
    # Цитата справа
    tb, tf = textbox(s, Inches(8.3), Inches(4.75), Inches(4.5), Inches(1.6))
    para(tf, '«Планы — ничто, планирование — всё»', 15, DARK, italic=True, bold=True, first=True)
    para(tf, 'Дуайт Эйзенхауэр', 11, GRAY, space_before=4)
    footer(s)
    notes(s, '[~35 сек]\nPoC даёт не только проверку платформы, но и метод. Иллюстративная карта: для '
             'видеонаблюдения (10 Мбит/с) МК без SE пригоден, для 50 Мбит/с — на грани, для серверных '
             '200+ нужен прикладной ЦП. Реальные границы определяет эксперимент — это и есть суть '
             'обоснованного планирования.')


def add_s7_passport(prs):
    s = blank_slide(prs)
    brand_header(s, 'Концепция: паспорт платформы и матрица архитектур',
                 kicker='Часть 2 · Стратегия', num=7, total=TOTAL_MAIN)
    # Слева — паспорт платформы
    y = Inches(2.15)
    card(s, Inches(0.55), y, Inches(4.4), Inches(4.0), 'Паспорт платформы',
         ['Единая карточка каждой платформы:',
          '· архитектура и характеристики;',
          '· происхождение и реестровый статус;',
          '· подтверждённые результаты испытаний;',
          '· оценки — отделены от фактов;',
          '· зависимости: поставщики, инфраструктура;',
          '· стоимость освоения и повторного использования.'],
         title_size=15, body_size=12)
    # Справа — матрица архитектур (4 строки) — рисуется в add_s7_matrix
    add_s7_matrix(s)
    tb, tf = textbox(s, Inches(5.35), Inches(6.45), Inches(7.4), Inches(0.5))
    para(tf, 'Подтверждённые сведения отделяются от оценок; недостаток данных обозначается явно.',
         11.5, GRAY, italic=True, first=True)
    footer(s)
    notes(s, '[~45 сек]\nЯдро концепции: паспорт платформы — единая карточка с фактами, оценками и '
             'зависимостями. Матрица начинается с текущей архитектуры токенов Рутокен — дискретный SE, '
             'далее варианты МК без SE (наш PoC, ориентир КС1–КС2), МК с SE (вне PoC, теоретически КС3) '
             'и прикладные процессоры. Подтверждённое отделяем от оценённого.')


def add_s7_matrix(s):
    rows = [
        ('SE · токен (сегодня у Рутокен)', 'Сертифицированная криптография, доверенная среда', 'Встраивание в сетевые устройства: стоимость, скорость', False),
        ('МК без SE · наш PoC', 'Стоимость, компактность, отечественная база (BE-U1000)', 'Криптопроизводительность, хранение ключей; ориентир КС1–КС2', True),
        ('МК + SE', 'Доверенное хранение ключей; теоретически КС3', 'Стоимость, два компонента; рассматривается вне PoC', False),
        ('Прикладной ЦП', 'Производительность, многоканальность', 'Стоимость, происхождение', False),
        ('Прикладной ЦП + SE', 'Максимум производительности + доверенное хранение', 'Наибольшая сложность и стоимость освоения', False),
    ]
    x0, y0 = Inches(5.35), Inches(2.15)
    w_col0, w_col = Inches(2.6), Inches(2.25)
    # Заголовки матрицы
    rect(s, x0, y0, w_col0 + w_col * 2, Inches(0.5), fill=DARK)
    tb, tf = textbox(s, x0 + Inches(0.12), y0, w_col0 - Inches(0.2), Inches(0.5), anchor=MSO_ANCHOR.MIDDLE)
    para(tf, 'Архитектура', 12, WHITE, bold=True, first=True)
    tb, tf = textbox(s, x0 + w_col0 + Inches(0.1), y0, w_col - Inches(0.2), Inches(0.5), anchor=MSO_ANCHOR.MIDDLE)
    para(tf, 'Сильные стороны', 12, WHITE, bold=True, first=True)
    tb, tf = textbox(s, x0 + w_col0 + w_col + Inches(0.1), y0, w_col - Inches(0.2), Inches(0.5), anchor=MSO_ANCHOR.MIDDLE)
    para(tf, 'Ключевые вопросы', 12, WHITE, bold=True, first=True)
    ry = y0 + Inches(0.5)
    rh = Inches(0.72)
    for name, strong, weak, hero in rows:
        fill_row = LIGHT_BLUE if hero else LIGHT
        rect(s, x0, ry, w_col0, rh, fill=fill_row)
        rect(s, x0 + w_col0, ry, w_col, rh, fill=fill_row)
        rect(s, x0 + w_col0 + w_col, ry, w_col, rh, fill=fill_row)
        tb, tf = textbox(s, x0 + Inches(0.12), ry, w_col0 - Inches(0.24), rh, anchor=MSO_ANCHOR.MIDDLE)
        para(tf, name, 11.5, DARK, bold=True, first=True, line_spacing=1.0)
        tb, tf = textbox(s, x0 + w_col0 + Inches(0.1), ry, w_col - Inches(0.2), rh, anchor=MSO_ANCHOR.MIDDLE)
        para(tf, strong, 10, INK, first=True, line_spacing=1.0)
        tb, tf = textbox(s, x0 + w_col0 + w_col + Inches(0.1), ry, w_col - Inches(0.2), rh, anchor=MSO_ANCHOR.MIDDLE)
        para(tf, weak, 10, GRAY, first=True, line_spacing=1.0)
        ry = ry + rh


def add_s8_revisions(prs):
    s = blank_slide(prs)
    brand_header(s, 'План применения и правила пересмотра решений',
                 kicker='Часть 2 · Стратегия', num=8, total=TOTAL_MAIN)
    y = Inches(2.1)
    tb, tf = textbox(s, Inches(0.55), y, Inches(12.2), Inches(0.7))
    rich_para(tf, [
        ('План применения: ', 14.5, INK, True),
        ('для каждого сценария развития Криптомоста — архитектура-кандидат, ограничения, резервный '
         'вариант и необходимые проверки. Решения заранее снабжены условиями пересмотра:', 14.5, INK, False)],
        first=True, line_spacing=1.1)
    # Два триггера
    y = Inches(3.2)
    w, h = Inches(6.0), Inches(2.7)
    card(s, Inches(0.55), y, w, h, 'Триггер 1 · Рост требуемой нагрузки',
         ['Затрагивает: производительность, память, интерфейсы.',
          'Действия: повторное испытание на новой нагрузке; рассмотрение более производительной '
          'архитектуры (МК → прикладной ЦП); проверка резервного варианта.'],
         title_size=14, body_size=12)
    card(s, Inches(6.8), y, w, h, 'Триггер 2 · Недоступность компонента',
         ['Затрагивает: происхождение, жизненный цикл, стоимость.',
          'Действия: переход на резервную платформу из матрицы; оценка переносимости ПО '
          '(драйверы/библиотеки); обновление плана применения.'],
         title_size=14, body_size=12, accent=DARK, fill=LIGHT_BLUE)
    tb, tf = textbox(s, Inches(0.55), Inches(6.2), Inches(12.2), Inches(0.5))
    para(tf, 'Изменение требований или внешних условий — это не кризис плана, а предусмотренная процедура.',
         13, GRAY, italic=True, first=True)
    footer(s)
    notes(s, '[~35 сек]\nДля трёх сценариев Криптомоста формируется план применения. Два примера '
             'пересмотра: рост нагрузки и недоступность компонента. Каждый триггер связан с '
             'конкретными действиями и альтернативами.')


def add_s9_roadmap(prs):
    s = blank_slide(prs)
    brand_header(s, 'Дорожная карта: как подход встраивается в практику',
                 kicker='Часть 2 · Стратегия', num=9, total=TOTAL_MAIN)
    steps = [
        ('1 · Пилот', 'Применение подхода в нескольких продуктовых направлениях: общие и специализированные критерии.'),
        ('2 · Каталог платформ', 'Накопление паспортов, результатов испытаний, ограничений и оснований решений.'),
        ('3 · Карта освоения', 'Что исследуем, что используем повторно, к чему готовим замену.'),
        ('4 · Связь с ЖЦ продукта', 'Пересмотр платформ: концепция → архитектура → производство → сопровождение.'),
        ('5 · Линейка Криптомоста', 'Исполнения под нагрузку, стоимость, происхождение и классы защиты.'),
        ('6 · Проверка эффекта', 'Время выбора, повторное использование, отсутствие поздних замен.'),
    ]
    x0, y0 = Inches(0.55), Inches(2.25)
    w, h = Inches(3.95), Inches(1.75)
    for i, (title, body) in enumerate(steps):
        col = i % 3
        row = i // 3
        x = x0 + col * (w + Inches(0.2))
        y = y0 + row * (h + Inches(0.25))
        accent = ACCENT if row == 0 else DARK
        fill = LIGHT if row == 0 else LIGHT_BLUE
        card(s, x, y, w, h, title, [body], accent=accent, fill=fill,
             title_size=14, body_size=11.5)
    footer(s)
    notes(s, '[~40 сек]\nШесть шагов внедрения: от пилота в продуктовых направлениях до каталога '
             'платформ и карты освоения. Подход связывается с жизненным циклом продуктов и развитием '
             'линейки Криптомоста. Эффект проверяем измеримо.')


def add_s10_value(prs):
    s = blank_slide(prs)
    brand_header(s, 'Ценность для компании',
                 kicker='Итоги', num=10, total=TOTAL_MAIN)
    items = [
        ('Новый вариант развития Криптомоста', 'Отечественная элементная база: проверка возможностей BE-U1000 практически.', ACCENT, LIGHT),
        ('Снижение неопределённости инвестиций', 'Критичные предположения проверены до начала полноценной разработки.', DARK, LIGHT_BLUE),
        ('Обоснованная локализация', 'Понимание, как компонент влияет на возможности и закупочные сценарии продукта.', ACCENT, LIGHT),
        ('Повторное использование', 'Общие драйверы, библиотеки и экспертиза переносятся между исполнениями.', DARK, LIGHT_BLUE),
        ('Управление зависимостями', 'Резервные варианты платформ и заранее определённые условия перехода.', ACCENT, LIGHT),
        ('Согласованное развитие линейки', 'Единый формат решений: какие платформы осваивать и для каких исполнений.', DARK, LIGHT_BLUE),
    ]
    x0, y0 = Inches(0.55), Inches(2.2)
    w, h = Inches(3.95), Inches(1.95)
    for i, (title, body, accent, fill) in enumerate(items):
        col = i % 3
        row = i // 3
        x = x0 + col * (w + Inches(0.2))
        y = y0 + row * (h + Inches(0.22))
        card(s, x, y, w, h, title, [body], accent=accent, fill=fill,
             title_size=13.5, body_size=11.5)
    tb, tf = textbox(s, Inches(0.55), Inches(6.5), Inches(12.2), Inches(0.4))
    para(tf, 'Экономические эффекты — ожидаемые; их количественное подтверждение — предмет следующих этапов.',
         11.5, GRAY, italic=True, first=True)
    footer(s)
    notes(s, '[~35 сек]\nШесть эффектов: от нового варианта развития Криптомоста на отечественной базе '
             'до снижения неопределённости инвестиций и управляемых зависимостей. Честная оговорка: '
             'экономика — предмет следующих этапов.')


def add_s11_thesis(prs):
    s = blank_slide(prs)
    rect(s, 0, 0, SLIDE_W, SLIDE_H, fill=WHITE)
    rect(s, 0, 0, Inches(0.14), SLIDE_H, fill=ACCENT)
    rect(s, 0, 0, SLIDE_W, Inches(0.06), fill=DARK)
    # Тезис
    tb, tf = textbox(s, Inches(0.8), Inches(1.5), Inches(11.7), Inches(1.8))
    para(tf, 'Планировать применение аппаратных платформ, а не закупать отдельные компоненты',
         30, DARK, bold=True, first=True, line_spacing=1.05)
    rect(s, Inches(0.8), Inches(3.35), Inches(1.6), Pt(3), fill=ACCENT)
    # Подтезисы
    y = Inches(3.75)
    tb, tf = textbox(s, Inches(0.8), y, Inches(11.7), Inches(1.3))
    para(tf, 'PoC «Криптомост на Байкале» даёт измеренное основание: BE-U1000 без отдельного SE, ГОСТ на МК, '
             'ориентир ≥ 10 Мбит/с.', 15, INK, first=True, line_spacing=1.15)
    para(tf, 'Концепция планирования превращает эти данные в систему: паспорта платформ, матрица архитектур, '
             'реестр рисков и план применения.', 15, INK, space_before=8, line_spacing=1.15)
    # Следующие шаги
    y = Inches(5.6)
    steps = ['Провести PoC и часовой тест', 'Обновить паспорт BE-U1000', 'Пилот концепции в продуктовых направлениях']
    x = Inches(0.8)
    for i, st in enumerate(steps):
        chip(s, x, y, Inches(3.7), Inches(0.62), st, fill=LIGHT_BLUE, color=DARK, size=12)
        x = x + Inches(3.95)
    tb, tf = textbox(s, Inches(0.8), Inches(6.6), Inches(11.7), Inches(0.5))
    para(tf, AUTHOR + ' · Vision Day 2026', 12, GRAY, first=True)
    notes(s, '[~30 сек, всего ~7 мин]\nГлавная мысль: системное планирование платформ вместо разовых '
             'закупок. Три следующих шага: провести PoC, обновить паспорт платформы, запустить пилот '
             'концепции. Спасибо — готов ответить на вопросы.')


def add_backup_slides(prs):
    # B1. Детальная архитектура шлюза
    s = blank_slide(prs)
    brand_header(s, 'Резерв · Детальная архитектура криптошлюза')
    y = Inches(2.05)
    card(s, Inches(0.55), y, Inches(6.0), Inches(2.2), 'Три ядра BE-U1000 (RISC-V, 200 МГц)',
         ['Core 0 — Data Plane: два W5500 (SPI1, CS1/CS2), прозрачный UDP-тракт, SPSC-очереди в общей SRAM;',
          'Core 1 — Crypto Plane: ГОСТ «Кузнечик»/«Магма», экспериментальный WireGuard, инструкции xgost;',
          'Core 2 — Control Plane: служебный канал с сервером шлюза, телеметрия, конфигурация.'],
         title_size=14, body_size=11.5)
    card(s, Inches(6.8), y, Inches(6.0), Inches(2.2), 'Ключи и доверие',
         ['Ключи и конфигурация — во встроенном eFlash (обратимые методы хранения);',
          'при хендшейках приватный ключ читается из eFlash, используется в SRAM и немедленно затирается;',
          'АРМ инициализации — вне боевого тракта: обмен ключами, доставка конфигурации, перевод в боевой режим.'],
         title_size=14, body_size=11.5, accent=DARK, fill=LIGHT_BLUE)
    card(s, Inches(0.55), Inches(4.5), Inches(12.25), Inches(1.9), 'Границы прозрачности Data Plane',
         ['UDP-тракт «точка-точка»: полная прозрачность содержимого, канал фиксированной конфигурации (порты и адресат задаются конфигурацией);',
          'IP-маршрутизация, multicast и TCP-прокси — вне объёма PoC; мультипорт-каркас готов (новый канал = строка в таблице);',
          'Ориентир нагрузки PoC — ≥ 10 Мбит/с полезных данных, часовой тест без деградации.'],
         title_size=14, body_size=11.5, accent=GRAY)
    footer(s)
    notes(s, 'Резервный слайд. Использовать при вопросах о внутреннем устройстве шлюза, хранении ключей '
             'и границах прозрачности тракта.')

    # B2. Гипотезы полностью
    s = blank_slide(prs)
    brand_header(s, 'Резерв · Гипотезы PoC полностью')
    rows = [
        ('H1 · Техническая', 'Функции Криптомоста реализуемы на BE-U1000 без отдельного SE.',
         'Проверка: сквозная передача с шифрованием на МК и расшифрованием на сервере; корректность восстановленных данных.'),
        ('H2 · Техническая', 'Производительность достаточна: ≥ 10 Мбит/с полезных данных в течение часа.',
         'Проверка: нагрузочный тест — скорость, задержка, потери, память, сбои; при недостижении фиксируются фактические значения.'),
        ('H3 · Продуктовая', 'Эксперимент обосновывает следующий шаг развития исполнения.',
         'Проверка: заключение с областью применения, ограничениями и следующими проверками; факты отделены от предположений.'),
        ('H4 · Дополнительная', 'Опыт PoC — основа планирования аппаратных платформ.',
         'Проверка: компактная матрица вариантов и пример пересмотра решения (рост нагрузки / недоступность компонента).'),
    ]
    yy = Inches(2.05)
    for tag, claim, check in rows:
        rect(s, Inches(0.55), yy, Inches(12.25), Inches(1.02), fill=LIGHT)
        rect(s, Inches(0.55), yy, Pt(3.2), Inches(1.02), fill=ACCENT)
        tb, tf = textbox(s, Inches(0.8), yy + Inches(0.08), Inches(11.9), Inches(0.9))
        rich_para(tf, [(tag + '. ', 12.5, DARK, True), (claim, 12.5, INK, False)], first=True)
        para(tf, check, 11, GRAY, space_before=2)
        yy = yy + Inches(1.12)
    footer(s)
    notes(s, 'Резервный слайд. Полные формулировки гипотез и способов их проверки.')

    # B3. Критерии приёмки
    s = blank_slide(prs)
    brand_header(s, 'Резерв · Критерии приёмки (обе части)')
    card(s, Inches(0.55), Inches(2.05), Inches(6.0), Inches(4.2), 'PoC «Криптомост» (K1–K6)',
         ['K1 — сквозная передача с шифрованием на МК (H1);',
          'K2 — корректность и контроль целостности (H1);',
          'K3 — часовой нагрузочный тест, ориентир ≥ 10 Мбит/с (H2);',
          'K4 — воспроизводимый комплект демонстрации;',
          'K5 — заключение о применимости платформы (H3);',
          'K6 — материал по развитию аппаратных платформ (H4).'],
         title_size=14, body_size=12)
    card(s, Inches(6.8), Inches(2.05), Inches(6.0), Inches(4.2), 'Концепция планирования (K1–K7)',
         ['K1 — описан процесс планирования (H1);',
          'K2 — матрица архитектур: ≥ 4 вариантов (H1);',
          'K3 — план применения: ≥ 3 сценариев (H1);',
          'K4 — продемонстрирован пересмотр решений (H2);',
          'K5 — реестр ключевых рисков;',
          'K6 — практическая проверка BE-U1000 (H3);',
          'K7 — эксперимент повлиял на выводы (H3).'],
         title_size=14, body_size=12, accent=DARK, fill=LIGHT_BLUE)
    footer(s)
    notes(s, 'Резервный слайд. Сводные критерии приёмки обеих частей; завершённость концептуальной и '
             'технической частей оценивается раздельно.')

    # B4. Границы, допущения, риски
    s = blank_slide(prs)
    brand_header(s, 'Резерв · Границы, допущения и ключевые риски')
    card(s, Inches(0.55), Inches(2.05), Inches(6.0), Inches(2.5), 'Что не входит в PoC',
         ['· серийное устройство, своя плата, корпус;',
          '· полная функциональность Криптомоста, ЦУС, АРМ;',
          '· интеграция с производственной инфраструктурой;',
          '· вариант с отдельным SE (рассматривается вне PoC: теоретически КС3);',
          '· сертификация: PoC без SE ориентируется на КС1–КС2 (оценочно), но класс не подтверждает;'],
         title_size=14, body_size=11.5)
    card(s, Inches(6.8), Inches(2.05), Inches(6.0), Inches(2.5), 'Допущения',
         ['· базовая инфраструктура готовится заранее;',
          '· открытые компоненты, текущая реализация компании не используется;',
          '· совместимость со штатным WireGuard не заявляется;',
          '· ГОСТ-алгоритмы сами по себе не доказывают безопасность и сертифицируемость;',
          '· реестровый статус конечного изделия не подтверждается.'],
         title_size=14, body_size=11.5, accent=DARK, fill=LIGHT_BLUE)
    card(s, Inches(0.55), Inches(4.8), Inches(12.25), Inches(1.7), 'Ключевые риски (реестр концепции)',
         ['· производительность криптографии на МК может не достичь 10 Мбит/с — риск снимает или подтверждает часовой тест PoC;',
          '· 2-й уровень реестра BE-U1000 не переносится на изделие автоматически — учитывается в паспорте платформы;',
          '· зависимость от одного компонента — управляется матрицей архитектур и резервными вариантами.'],
         title_size=14, body_size=11.5, accent=GRAY)
    footer(s)
    notes(s, 'Резервный слайд. Границы эксперимента, допущения и ключевые риски с мерами.')

    # B5. Глоссарий
    s = blank_slide(prs)
    brand_header(s, 'Резерв · Глоссарий')
    terms = [
        ('SE', 'Secure Element — отдельный защищённый элемент для доверенного хранения ключей и криптографических операций.'),
        ('ГОСТ Р 34.12-2015', 'Российский стандарт блочного шифрования: алгоритмы «Кузнечик» (128 бит) и «Магма» (64 бита).'),
        ('WireGuard', 'Современный VPN-протокол; в PoC используется открытая реализация с заменой примитивов на ГОСТ.'),
        ('Baikal BE-U1000', 'Отечественный RISC-V микроконтроллер (3 ядра × 200 МГц), плата EVU-LI-2.1; 2-й уровень реестра российской радиоэлектронной продукции.'),
        ('Криптомост', 'Продуктовое направление: аппаратное решение для защиты трафика устройств (например, видеонаблюдения).'),
        ('КС1–КС3', 'Классы защиты средств криптографической защиты информации по требованиям регулятора (КС3 — высший из ряда).'),
        ('Реестровые уровни', 'Уровни локализации продукции в реестре российской радиоэлектронной продукции.'),
        ('ЦУС', 'Центр управления и сбора — серверная часть системы управления устройствами.'),
    ]
    yy = Inches(2.05)
    for term, desc in terms:
        tb, tf = textbox(s, Inches(0.55), yy, Inches(12.25), Inches(0.55))
        rich_para(tf, [(term + ' — ', 12, DARK, True), (desc, 12, INK, False)], first=True)
        yy = yy + Inches(0.56)
    footer(s)
    notes(s, 'Резервный слайд. Краткие определения терминов для вопросов из зала.')

    # B6. Распиновка платы (из руководства EVU-LI-2.1)
    s = blank_slide(prs)
    brand_header(s, 'Резерв · Распиновка разъёмов платы EVU-LI-2.1')
    if os.path.exists(PINOUT_IMG):
        # Изображение квадратное ~1170px: впишем по высоте
        img_h = Inches(4.75)
        img_w = img_h  # квадрат
        pic = s.shapes.add_picture(PINOUT_IMG,
                                   int((SLIDE_W - img_w) / 2), Inches(2.0),
                                   width=img_w, height=img_h)
        pic.shadow.inherit = False
    else:
        tb, tf = textbox(s, Inches(0.55), Inches(2.2), Inches(12), Inches(0.8))
        para(tf, 'Файл распиновки не найден: %s' % PINOUT_IMG, 12, ACCENT, first=True)
    tb, tf = textbox(s, Inches(0.55), Inches(6.85), Inches(12.25), Inches(0.3))
    para(tf, 'Источник: руководство по отладочной плате EVU-LI-2.1 (рис. 3-6, 3-7). '
             'W5500 #1/#2 подключены к SPI1 (SCK/MOSI/MISO), CS1/CS2 — выбор кристалла.',
         10, GRAY, italic=True, first=True)
    notes(s, 'Резервный слайд. Распиновка XP1/XP2 из руководства платы — для вопросов по подключению '
             'W5500 к SPI1 и выбору кристаллов CS1/CS2.')


def build():
    probe_brand_colors()
    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H

    add_title_slide(prs)
    add_s2_problem(prs)
    add_s3_idea(prs)
    add_s4_architecture(prs)
    add_s5_hypotheses(prs)
    add_s6_bridge(prs)
    add_s7_passport(prs)
    add_s8_revisions(prs)
    add_s9_roadmap(prs)
    add_s10_value(prs)
    add_s11_thesis(prs)
    add_backup_slides(prs)

    os.makedirs(OUT_DIR, exist_ok=True)
    prs.save(OUT_PATH)
    print('Сохранено: %s (слайдов: %d)' % (OUT_PATH, len(prs.slides)))


if __name__ == '__main__':
    build()
