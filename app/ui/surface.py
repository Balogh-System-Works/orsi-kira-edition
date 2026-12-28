"""O.R.S.I.'s background, glass edge and window style, taken from Desktop's main window."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect

from app.ui.composer import COMPOSER_STYLE
from app.ui.localization import QWidget
from app.ui.theme_runtime import color, controller_for, paint_composer_shadow, paint_theme_background, theme_color
from app.ui.themes import ORIGINAL_FALLBACK_COLORS

_ICON_DIRECTORY = Path(__file__).with_name("assets")
_BOTTOM_GLASS_TOP_FEATHER = 34
_MIDDLE_PANEL_WIDTH = 1120
_BACKGROUND_TOP_CROP = 68


class BottomGlassPane(QWidget):
    """Fade the transcript into the theme background behind the composer."""

    def __init__(self, parent: ChatSurface):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAutoFillBackground(False)
        self._background_cache = None

    def invalidate_background(self):
        self._background_cache = None
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        del event
        backdrop = self._background()
        if backdrop.isNull():
            return
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), backdrop)
        composer = getattr(self.parentWidget(), "composer", None)
        if composer is not None and composer.isVisible() and composer._panel_visible:
            effect = composer.graphicsEffect()
            if isinstance(effect, QGraphicsOpacityEffect):
                painter.setOpacity(effect.opacity())
            rect = QRectF(composer.geometry()).translated(-self.x(), -self.y())
            paint_composer_shadow(self, painter, rect)

    def _background(self) -> QPixmap:
        # Only the wallpaper belongs here. Scrolling and streaming never
        # require a snapshot of the widgets underneath the composer.
        surface = self.parentWidget()
        scale = self.devicePixelRatioF()
        key = (self.geometry(), surface.geometry(), surface.parentWidget().size(), scale)
        if self._background_cache is None or self._background_cache[0] != key:
            backdrop = QPixmap(self.size() * scale)
            backdrop.setDevicePixelRatio(scale)
            backdrop.fill(Qt.GlobalColor.transparent)
            with QPainter(backdrop) as painter:
                surface.paint_background_region(painter, QRectF(self.rect()), QRectF(self.geometry()))
            self._background_cache = (key, self._feather_top(backdrop))
        return self._background_cache[1]

    @staticmethod
    def _feather_top(pixmap: QPixmap) -> QPixmap:
        if pixmap.isNull():
            return pixmap
        size = pixmap.deviceIndependentSize()
        fade_height = min(_BOTTOM_GLASS_TOP_FEATHER, size.height())
        if fade_height <= 1:
            return pixmap
        mask = QLinearGradient(0, 0, 0, fade_height)
        mask.setColorAt(0.0, QColor(255, 255, 255, 0))
        mask.setColorAt(0.38, QColor(255, 255, 255, 90))
        mask.setColorAt(1.0, QColor(255, 255, 255, 255))
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.fillRect(QRectF(0, 0, size.width(), fade_height), mask)
        painter.fillRect(
            QRectF(0, fade_height, size.width(), size.height() - fade_height),
            QColor(255, 255, 255, 255),
        )
        painter.end()
        return pixmap


class ChatSurface(QWidget):
    """Paint the quiet gradient and centered conversation panel."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("mainContent")
        self._background = QPixmap(str(_ICON_DIRECTORY / "o.r.s.i_gui_bck.png"))
        self._background_cache = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, not self._background.hasAlphaChannel())

    def refresh_background_opacity(self) -> None:
        controller = controller_for(self)
        background = controller.current.background if controller is not None else {}
        kind = background.get("type")
        if kind == "solid":
            opaque = color(background["color"]).alpha() == 255
        elif kind == "gradient":
            opaque = all(color(value).alpha() == 255 for value in background["colors"])
        elif kind == "image":
            opaque = theme_color(self, "#101214", "surface").alpha() == 255
        else:
            opaque = not self._background.hasAlphaChannel()
        # These surfaces paint their whole background. Prevent Qt from painting
        # the same fullscreen pixels again through every ancestor behind them.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, opaque)

    def middle_panel_rect(self) -> QRect:
        width = min(_MIDDLE_PANEL_WIDTH, max(0, self.width()))
        x = max(0, (self.width() - width) // 2)
        return QRect(x, 0, width, self.height())

    def paint_background_region(
        self,
        painter: QPainter,
        target: QRectF,
        source: QRectF,
    ) -> None:
        parent = self.parentWidget()
        if isinstance(parent, ChatSurface):
            parent.paint_background_region(painter, target, source.translated(self.pos()))
            return
        if paint_theme_background(self, painter, target, source):
            return

        scale = self.devicePixelRatioF()
        key = (self.size(), scale)
        if self._background_cache is None or self._background_cache[0] != key:
            # Draw once at display resolution so moving child panels sample the same pixels.
            rendered = QPixmap(self.size() * scale)
            rendered.setDevicePixelRatio(scale)
            canvas = QPainter(rendered)
            bounds = QRectF(self.rect())
            if self._background.isNull():
                gradient = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
                for position, value in zip((0.0, 0.5, 1.0), ORIGINAL_FALLBACK_COLORS):
                    gradient.setColorAt(position, QColor(value))
                canvas.fillRect(bounds, gradient)
            else:
                source_y = min(_BACKGROUND_TOP_CROP, max(0, self._background.height() - 1))
                full_background = QRectF(0, source_y, self._background.width(), self._background.height() - source_y)
                canvas.drawPixmap(bounds, self._background, full_background)
            canvas.end()
            self._background_cache = (key, rendered)
        pixels = QRectF(source.x() * scale, source.y() * scale,
                        source.width() * scale, source.height() * scale)
        painter.drawPixmap(target, self._background_cache[1], pixels)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API name
        del event
        painter = QPainter(self)
        self.paint_background_region(painter, QRectF(self.rect()), QRectF(self.rect()))


STYLE = """
QPlainTextEdit#approvalPath,
QPlainTextEdit#approvalContent,
QPlainTextEdit#approvalDetails {
    background: #151719;
    color: #f2f2f2;
    border: 1px solid #55595c;
    padding: 8px;
    font-family: Consolas;
    font-size: 14px;
    selection-background-color: #355e7e;
}
QMainWindow#mainWindow,
QWidget#root {
    background: #050506;
    color: #d7d7d9;
    font-family: Saira;
    font-weight: 400;
}
QWidget#chatContent { background: transparent; }
QWidget#appControls { background: transparent; border: none; }
QFrame#appControlsSeparator { background: rgba(203, 208, 218, 42); border: none; }
QPushButton#topBarButton {
    background: transparent;
    border: none;
    border-radius: 5px;
    padding: 0;
}
QPushButton#topBarButton:hover { background: rgba(255,255,255,18); }
QPushButton#topBarButton:pressed { background: rgba(255,255,255,30); }
QPushButton#topBarButton:disabled { background: transparent; }
QLabel#startupGreeting {
    color: #e7e8ed;
    background: transparent;
    border: none;
    font-family: Saira;
    font-size: 34px;
    font-weight: 300;
}
QScrollArea#chatView { background: transparent; border: none; }
QScrollArea#chatView QWidget#qt_scrollarea_viewport { background: transparent; }
QFrame#userMessage {
    background: transparent;
    border: none;
    border-radius: 12px;
}
QFrame#orsiMessage,
QFrame#errorMessage { background: transparent; border: none; }
QFrame#orsiMessage QLabel,
QFrame#orsiMessage QTextEdit#messageText,
QLabel#streamPreview {
    color: #e3e3e4;
    font-family: Saira;
    font-size: 18px;
    font-weight: 400;
}
QFrame#userMessage QLabel {
    color: #dce2ee; font-size: 12.5pt; font-family: Saira; font-weight: 400;
}
QFrame#errorMessage QLabel,
QFrame#errorMessage QTextEdit#messageText {
    color: #ff8d86;
    font-family: Saira;
    font-size: 15px;
    font-weight: 400;
}
QWidget#messageMetaRow,
QWidget#messageActionRow {
    background: transparent;
    border: none;
}
QLabel#responseTiming,
QLabel#userSkill {
    color: #858791;
    background: transparent;
    border: none;
    font-family: Saira;
    font-size: 11px;
    font-weight: 400;
}
QLabel#workingActivity {
    color: #b5b8c2;
    background: transparent;
    border: none;
    padding: 0;
    font-family: Saira;
    font-size: 12px;
    font-weight: 400;
}
QFrame#orsiMessage QLabel#incompleteResponse,
QFrame#errorMessage QLabel#incompleteResponse {
    color: #e9bd78;
    background: transparent;
    border: none;
    font-family: Saira;
    font-size: 14px;
    font-weight: 500;
}
QPushButton#copyMessageButton {
    color: #b7b8bd;
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0;
    font-family: Saira;
    font-size: 11px;
    font-weight: 400;
}
QPushButton#copyMessageButton:hover { color: #ededee; background: #292a30; }
QPushButton#copyMessageButton:pressed { background: #1e1f24; }
QFrame#codeBlock {
    background: #20242d;
    border: 1px solid rgba(153, 165, 184, 36);
    border-radius: 12px;
}
QWidget#codeHeader {
    background: transparent;
    border: none;
}
QLabel#codeLanguage {
    color: #b9bfcc;
    background: transparent;
    border: none;
    font-size: 12px;
    font-family: Saira;
    font-weight: 400;
}
QPushButton#copyCodeButton {
    color: #e3e3e4;
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0;
    font-size: 11px;
    font-family: Saira;
    font-weight: 400;
}
QPushButton#copyCodeButton:hover { background: rgba(255, 255, 255, 8); }
QPushButton#copyCodeButton:pressed { background: rgba(255, 255, 255, 14); }
QPushButton#copyCodeButton:focus { background: rgba(255, 255, 255, 8); }
QPlainTextEdit#codeEditor {
    color: #d9dce3;
    background: transparent;
    font-family: Consolas, "DejaVu Sans Mono", monospace;
    font-size: 14px;
    border: none;
    padding: 12px;
    selection-color: #ffffff;
    selection-background-color: #3e4551;
}
QPlainTextEdit#codeEditor QScrollBar:vertical { width: 11px; margin: 4px 1px; background: transparent; }
QPlainTextEdit#codeEditor QScrollBar:horizontal { height: 11px; margin: 1px 4px; background: transparent; }
QPlainTextEdit#codeEditor QScrollBar::handle:vertical,
QPlainTextEdit#codeEditor QScrollBar::handle:horizontal { background: rgba(153, 161, 177, 90); border-radius: 4px; min-width: 28px; min-height: 28px; }
QPlainTextEdit#codeEditor QScrollBar::handle:hover { background: rgba(153, 161, 177, 140); }
QPlainTextEdit#codeEditor QScrollBar::add-line,
QPlainTextEdit#codeEditor QScrollBar::sub-line { width: 0; height: 0; background: transparent; }
QPlainTextEdit#codeEditor QScrollBar::add-page,
QPlainTextEdit#codeEditor QScrollBar::sub-page { background: transparent; }
QLabel#conversationStatus {
    color: #929292;
    background: transparent;
    min-height: 18px;
    padding: 0;
    font-size: 11px;
    font-family: Saira;
    font-weight: 400;
}
QWidget#messageComposer,
QWidget#composerTools,
QFrame#inlineApproval { background: transparent; border: none; }
QFrame#inlineApproval QLabel { color: #c6c9d2; background: transparent; border: none; font-size: 14px; }
QFrame#inlineApproval QLabel#approvalTitle { color: #eeeeef; font-weight: 500; }
QLabel#approvalHint { color: #c6c9d2; }
QFrame#inlineApproval QPlainTextEdit {
    color: #e4e6eb; background: rgba(17, 19, 24, 100); border: none;
    border-radius: 6px; padding: 4px 6px; font-size: 14px;
    selection-background-color: #666666;
}
QScrollBar:vertical { background: transparent; width: 14px; margin: 0; }
QScrollBar::handle:vertical {
    background: #3f4149;
    border-radius: 6px;
    min-height: 72px;
    margin: 0 6px 0 0;
}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical { background: transparent; }
""" + COMPOSER_STYLE
