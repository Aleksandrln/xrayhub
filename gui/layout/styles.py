"""Оформление макета: стиль — словарь style, в секции по имени (`style=s.member`, `s.small | FILL`). Вариант по данным —
`style=If(D.active, s.row_active, s.row)`. Цвета — gui/kit/theme.py, размеры — пиксели при 96 dpi."""
from __future__ import annotations

from magic_filter import MagicFilter

from gui.kit.elements import FILL, D, U, Font, If, Pad
from gui.kit.theme import (ACCENT, BADGE, BG, BORDER, CARD, GREEN, GREY, MUTED, PANEL, RED, ROW_ACTIVE, ROW_HOVER,
                           YELLOW)

_TONES = {"ok": GREEN, "wait": YELLOW, "error": RED, "off": GREY}
_POWER = {"on": ACCENT, "wait": YELLOW, "error": RED, "off": GREY}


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
side_panel = {"size": 420}
toast = {"bg": tone(U.toast_tone), "wrap": 700}

# --- подписки ---

sections = FILL | {"p": Pad((0, 10)), "gap": 12}  # справа место под полосу прокрутки
section_head = {"bg": PANEL, "align": "center", "p": Pad((10, 6), 8), "gap": 4}
arrow = {"font": Font(11), "color": MUTED, "cursor": "hand"}
section_title = {"font": Font(11, bold=True), "cursor": "hand"}
count = {"font": Font(9), "color": MUTED, "m": Pad((4, 0))}
chips = FILL | {"justify": "end", "gap": 4}
chip = {"size": 130, "bg": BADGE, "outline": PANEL, "cursor": "hand", "align": "center", "p": Pad(8, 2), "gap": 2}
chip_selected = chip | {"outline": ACCENT}
chip_name = FILL | {"font": Font(10, bold=True)}
_clickable = {"cursor": "hand", "align": "center"}
row = _clickable | {"hover": ROW_HOVER}
row_active = _clickable | {"bg": ROW_ACTIVE}
stripe = {"size": 3, "self": "stretch"}         # полоса слева у активного сервера
stripe_active = stripe | {"bg": ACCENT}
cc = {"font": Font(8), "chars": 3, "m": Pad(10, 10)}
server_name = FILL | {"m": Pad(y=6)}
port_list = {"font": Font(8, bold=True), "color": ACCENT}
ping_col = {"font": Font(9), "chars": 8, "text": "end", "m": Pad((4, 12))}

# --- группы ---

panel = {"bg": PANEL}
panel_head = {"m": Pad(18, (16, 4))}
power_all = {"self": "center", "m": Pad(y=(0, 8)), "color": D.power.func(_POWER.get), "active": D.power == "on"}
cards = FILL | {"p": Pad((8, 16), (12, 0)), "gap": 12}
box = {"outline": BORDER, "color": MUTED, "p": Pad(8, (0, 8)), "gap": 6}
box_selected = box | {"outline": ACCENT, "color": ACCENT}
port_title = {"font": Font(10, bold=True)}
member = {"p": Pad(12), "gap": 12}
member_power = {"color": If(D.active, ACCENT, tone(D.tone)), "active": D.active}
member_title = FILL | {"font": Font(11, bold=True)}
cc_small = {"font": Font(7), "p": Pad(3, 0)}
muted = small | FILL | {"color": MUTED}
status = {"font": Font(9), "color": MUTED, "text": "end"}
status_alert = status | {"color": tone(D.tone)}   # ожидание и ошибка — цветом тона
status_row = {"bg": CARD, "align": "center", "p": Pad((12, 8), 8), "gap": 6, "m": Pad(y=(1, 0))}
core_text = FILL | {"font": Font(9)}

# --- настройки, лог, диалоги ---

form = {"inline": True, "bg": CARD}
narrow = {"narrow": True}
port_entry = {"chars": 8}
level_combo = {"chars": 9}
log_text = FILL | {"wrap": "none"}
links_box = {"lines": 12, "chars": 1}
