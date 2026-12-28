"""The Original theme, the only one in this edition."""
from copy import deepcopy
from pathlib import Path


ASSETS = Path(__file__).with_name("assets")
PALETTE_DEFAULTS = {
    "text": "#dce2ee", "text_muted": "#b1b8c8", "text_disabled": "#777d8b",
    "surface": "#243247", "surface_hover": "#2d4059", "surface_pressed": "#1c2a3f",
    "border": "#40536d", "focus": "#91bfe0", "accent": "#2475ef",
    "selection": "#3b5675", "selection_text": "#f4f6fb", "icon": "#cbd0da",
    "settings_top": "#1d2637", "settings_bottom": "#090c15",
    "composer_top": "#2c3036", "composer_middle": "#2a2e34", "composer_bottom": "#282c32",
    "composer_border": "#373c43", "composer_highlight": "#ffffff08",
    "composer_text": "#dedee0", "placeholder": "#a2a8ba",
    "user_bubble_top": "#2e3a55d2", "user_bubble_bottom": "#262a3cd4",
    "user_bubble_border": "#aabee837", "user_text": "#dce2ee",
    "inline_reference": "#3b3c40", "scrollbar": "#657385",
    "error": "#f2a5a5", "success": "#8fcaac",
}
OPTIONAL_PALETTE_DEFAULTS = {
    "chart_series_1": "#91bfe0", "chart_series_2": "#8fcaac", "chart_series_3": "#f2a5a5",
    "chart_series_4": "#dbc084", "chart_series_5": "#c2a6ed",
    "question_input_background": "#292d36", "question_input_border": "#00000000",
    "question_input_focus": "#00000000",
    "profile_container_background": "#191f2a1e",
    "settings_text": "#e4e5eb", "settings_control_text": "#e4e5eb",
    "settings_active_text": "#e4e5eb", "status_text": "#d6d4d4",
    "switch_track": "#35393f", "switch_thumb": "#e4e5eb",
    "switch_thumb_checked": "#e4e5eb",
    "dialog_surface": "#30332f", "dialog_text": "#f1ede3",
    "dialog_muted": "#c7c5bc", "dialog_input": "#41443e",
    "action_text": "#30332f", "code_surface": "#30332f", "code_text": "#f1ede3",
    "settings_active_background": "#b5a06455",
    "settings_overlay": "#090c15a0", "switch_track_checked": "#2475ef",
}
ICON_FILES = {
    "new_message": "top_new_session.svg", "send": "send.svg", "stop": "stop.svg",
    "folder": "folder.svg", "copy": "copy.svg", "check": "check.svg",
}
ORIGINAL = {"version": 1, "id": "original", "name": "Original", "palette": {}}
ORIGINAL_FALLBACK_COLORS = ("#2b3137", "#20262b", "#101214")


class ThemeError(ValueError):
    pass


class ThemeRepository:
    """Answers like Desktop's theme library, with one built-in theme and no saved ones."""

    def __init__(self, preferences=None):
        self.packages = {"original": {"manifest": deepcopy(ORIGINAL), "assets": {}}}
        self.error = ""

    def selected(self):
        return "original"

    def save_selection(self, identity):
        pass

    def clear(self):
        self.packages.clear()
