"""Владелец страницы «Лог» (макет gui/layout/log.py). Строки пишутся прямо в виджет TextBox(id="lines")."""
from __future__ import annotations

_MAX_LINES = 3000


class LogPage:
    def append(self, line: str) -> None:
        lines = self.manager.widget("lines")
        lines.configure(state="normal")
        lines.insert("end", line + "\n")
        count = int(lines.index("end-1c").split(".")[0])
        if count > _MAX_LINES:
            lines.delete("1.0", f"{count - _MAX_LINES}.0")
        lines.see("end")
        lines.configure(state="disabled")

    def on_clear(self) -> None:
        lines = self.manager.widget("lines")
        lines.configure(state="normal")
        lines.delete("1.0", "end")
        lines.configure(state="disabled")
