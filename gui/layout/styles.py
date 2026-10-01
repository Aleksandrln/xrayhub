"""Оформление макета: стиль — словарь style, в секции по имени (`style=s.card`, `s.small | FILL`). Вариант по данным —
`style=If(D.active, s.row_active, s.row)`. Цвета — gui/kit/theme.py, размеры — пиксели при 96 dpi."""
from __future__ import annotations

from magic_filter import MagicFilter

from gui.kit.elements import FILL, D, U, Font, If, Pad
from gui.kit.theme import (ACCENT, BADGE, BG, BORDER, CARD, GREEN, GREY, MUTED, PANEL, RED, ROW_ACTIVE, ROW_HOVER,
                           YELLOW)

_TONES = {"ok": GREEN, "wait": YELLOW, "error": RED, "off": GREY}


def tone(value: MagicFilter) -> MagicFilter:
    """Цвет тона "ok", "wait", "error", "off" — состояния порта, ядра, тоста."""
    return value.func(_TONES.get)


# --- общие ---

page = {"bg": BG, "p": Pad(18, (16, 18)), "gap": 10}
small = {"font": Font(9)}
note = {"font": Font(8), "color": MUTED}        # второстепенная строка под основной
error = small | {"color": RED}
hint = {"font": Font(9), "color": MUTED, "wrap": 280, "m": Pad(6, 10)}   # пустой список
accent = {"kind": "accent"}
tool = {"kind": "tool"}
line = {"align": "center", "gap": 6}           # строка «индикатор, текст, контролы»
start = {"self": "start"}
end = {"self": "end"}
divider = {"color": BORDER}

# --- окно ---

window = {"bg": BG}
sidebar = {"size": 64, "bg": PANEL, "p": Pad(4, (14, 0)), "gap": 18}
logo = {"font": Font(13, bold=True), "color": ACCENT, "text": "center"}
tabs = {"selected": BADGE, "gap": 6}
tab_icon = {"font": Font(16), "text": "center"}
tab_caption = {"font": Font(7), "color": MUTED, "text": "center"}
side_panel = {"size": 340}
toast = {"bg": tone(U.toast_tone), "wrap": 700}

# --- подписки ---

groups = FILL | {"p": Pad((0, 10)), "gap": 12}  # справа место под полосу прокрутки
group_head = {"bg": PANEL, "align": "center", "p": Pad((10, 6), 8), "gap": 4}
arrow = {"font": Font(11), "color": MUTED, "cursor": "hand"}
group_title = {"font": Font(11, bold=True), "cursor": "hand"}
count = {"font": Font(9), "color": MUTED, "m": Pad((4, 0))}
chips = FILL | {"justify": "end", "gap": 4}
chip = {"bg": BADGE, "outline": PANEL, "cursor": "hand", "align": "center", "p": Pad(8, 2), "gap": 2}
chip_selected = chip | {"outline": ACCENT}
chip_port = {"font": Font(9, bold=True)}
_clickable = {"cursor": "hand", "align": "center"}
row = _clickable | {"hover": ROW_HOVER}
row_active = _clickable | {"bg": ROW_ACTIVE}
stripe = {"size": 3, "self": "stretch"}         # полоса слева у активного сервера
stripe_active = stripe | {"bg": ACCENT}
cc = {"font": Font(8), "chars": 3, "m": Pad(10, 10)}
server_name = FILL | {"m": Pad(y=6)}
port_list = {"font": Font(8, bold=True), "color": ACCENT}
ping_col = {"font": Font(9), "chars": 8, "text": "end", "m": Pad((4, 12))}

# --- порты ---

panel = {"bg": PANEL}
panel_head = {"m": Pad(14, (16, 8))}
cards = FILL | {"p": Pad(8), "gap": 8}
card = {"p": Pad(12, (10, 8)), "gap": 4}
port_title = FILL | {"font": Font(11, bold=True)}
cc_small = {"font": Font(7), "p": Pad(3, 0)}
status = {"font": Font(8), "color": MUTED, "wrap": 280}
status_alert = status | {"color": tone(D.tone)}   # ожидание и ошибка — цветом тона
tools = {"align": "center", "gap": 2}
core_row = {"bg": CARD, "align": "center", "p": Pad((12, 8), 10), "gap": 6}
core_text = FILL | {"font": Font(9), "color": MUTED, "wrap": 250}

# --- настройки, лог, диалоги ---

form = {"inline": True, "bg": CARD}
narrow = {"narrow": True}
port_entry = {"chars": 8}
level_combo = {"chars": 9}
log_text = FILL | {"wrap": "none"}
links_box = {"lines": 12, "chars": 1}
