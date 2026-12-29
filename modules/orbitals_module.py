"""Standalone Orbitals module for AutoChemy (Frontier MOs & Publication Figures)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from modules.base_module import BaseModule
from modules.homo_lumo_tab import HomoLumoStudioPanel
from modules.publication_studio import _HScrollStrip, _ScrollableFrame


class OrbitalsModule(BaseModule):
    """Standalone Orbitals workspace placed after Input Creator & Output Viewer."""

    def __init__(self, parent_frame):
        super().__init__(parent_frame)
        self._is_dark = False
        self._panel: HomoLumoStudioPanel | None = None

    def get_name(self) -> str:
        return "Orbitals"

    def _get_autochemy_app(self):
        try:
            top = self.parent_frame.winfo_toplevel()
            return getattr(top, "_orca_app", None)
        except Exception:
            return None

    def _current_theme_mode(self) -> str:
        return "dark" if self._is_dark else "light"

    def create_ui(self):
        self.main_frame = ttk.Frame(self.parent_frame, padding=8)
        self._panel = HomoLumoStudioPanel(
            self.main_frame,
            hstrip_cls=_HScrollStrip,
            scrollframe_cls=_ScrollableFrame,
            app_getter=self._get_autochemy_app,
            theme_getter=self._current_theme_mode,
        )

    def activate(self):
        super().activate()
        if self._panel is not None:
            self._panel.on_tab_shown()

    def get_session_state(self) -> dict | None:
        return self._panel.session_state() if self._panel is not None else None

    def apply_session_state(self, state: dict) -> None:
        if self._panel is not None and isinstance(state, dict) and state.get("format") == "orbitals":
            self._panel.restore_session(state)

    def apply_app_theme(self, ctx: dict) -> None:
        self._is_dark = str((ctx or {}).get("mode", "light")).lower() == "dark"
        if self._panel is not None:
            self._panel.apply_app_theme(ctx)

    def cleanup(self):
        if self._panel is not None:
            try:
                self._panel.cleanup()
            except Exception:
                pass
            self._panel = None
        super().cleanup()
