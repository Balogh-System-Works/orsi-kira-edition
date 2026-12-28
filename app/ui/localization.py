"""English text and the plain Qt widgets. This edition has no translations.

The widgets of O.R.S.I. Desktop import both from here.
"""
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QLabel, QMainWindow, QMenu, QPlainTextEdit,  # noqa: F401
                               QPushButton, QScrollArea, QSpinBox, QTextEdit, QToolButton, QWidget)


def ui_text(source, **values):
    return source.format_map(values) if values else source


ui_extra = ui_text
