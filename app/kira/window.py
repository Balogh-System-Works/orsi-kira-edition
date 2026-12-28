"""O.R.S.I.'s own window, reduced to one chat: message box, approvals and the workspace folder."""
import logging
import os
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QHBoxLayout, QMessageBox, QStackedLayout, QVBoxLayout

from app.kira.session import KiraSession
from app.runtime.cancellation import CancellationSource, TaskCancelled
from app.ui.approvals import create_inline_approval
from app.ui.branding import app_icon, configure_application
from app.ui.chat import ChatView
from app.ui.composer import (COMPOSER_CONTROL_SIZE, COMPOSER_WIDTH, INPUT_HEIGHT, MESSAGE_COMPOSER_HEIGHT, ChatInput,
                             ComposerFrame, composer_selector, composer_tools, configure_input, configure_send,
                             configure_stop)
from app.ui.localization import QLabel, QMainWindow, QPushButton, QWidget
from app.ui.motion_runtime import (MotionController, MotionParallelAnimationGroup, MotionPropertyAnimation,
                                   MotionVariantAnimation)
from app.ui.surface import STYLE, BottomGlassPane, ChatSurface
from app.ui.theme_runtime import ThemeController, apply_theme_style, set_theme_icon
from app.ui.window_frame import CAPTION_HEIGHT, DEFAULT_WINDOW_SIZE, DragStrip, WindowControls, WindowsFrame

log = logging.getLogger(__name__)
FONT = Path(__file__).resolve().parents[1] / "ui" / "assets" / "fonts" / "Saira.ttf"
# Desktop's measures.
CHAT_TOP_INSET = 44
COMPOSER_BOTTOM_MARGIN = 42
GREETING = "Lets Roll."
GREETING_HEIGHT = 64
GREETING_GAP = 24
INTRO_MS = 340
APPROVAL_MS = 240
MAX_DRAFT = MESSAGE_COMPOSER_HEIGHT


def load_font(app):
    families = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(FONT)))
    if families:
        font = QFont(families[0])
        font.setWeight(QFont.Weight.Normal)
        app.setFont(font)


class Bridge(QObject):
    """Carries results from the worker thread to the window."""
    question = Signal(object)
    finished = Signal(object)
    failed = Signal(str)


class KiraWindow(QMainWindow):
    def __init__(self, node, backend, model_name="Local"):
        super().__init__()
        self.bridge = Bridge()
        self.bridge.question.connect(self._show_approval)
        self.bridge.finished.connect(self._show_reply)
        self.bridge.failed.connect(self._show_failure)
        self.worker = self.cancellation = None
        self._answer, self._answered, self._closing = False, Event(), False
        self._panel = self._intro = self._resize = None
        self._intro_active, self._typed_at = True, 0.0
        self.session = KiraSession(node, backend, self._review)
        self.motion_controller = MotionController(self)
        self.theme_controller = ThemeController(self, None)
        self._build(model_name)
        self.theme_controller.apply_tree(self)
        self.chat.refresh_theme()
        for surface in (self._workspace, self._content):
            surface.refresh_background_opacity()
        self._position()
        self.input.setFocus()

    def _build(self, model_name):
        self.setObjectName("mainWindow")
        apply_theme_style(self, STYLE)
        self.setWindowTitle("O.R.S.I")
        self.setWindowIcon(app_icon())
        self._window_frame = WindowsFrame(self)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint)
        self.resize(*DEFAULT_WINDOW_SIZE)
        self.setMinimumSize(760, 600)
        self._root = root = QWidget()
        root.setObjectName("root")
        page = QVBoxLayout(root)
        page.setContentsMargins(0, 0, 0, 0)
        self.drag_strip = DragStrip(root)
        self.window_controls = WindowControls(self, root)
        self.new_button = QPushButton(root)
        self.new_button.setObjectName("topBarButton")
        self.new_button.setFixedSize(32, 28)
        set_theme_icon(self.new_button, "new_message")
        self.new_button.setIconSize(QSize(22, 22))
        self.new_button.setToolTip("New conversation. The current one is not kept.")
        self.new_button.setAccessibleName("New conversation")
        self.new_button.clicked.connect(self.new_chat)

        self._workspace = ChatSurface()
        self._workspace.setObjectName("conversationWorkspace")
        row = QHBoxLayout(self._workspace)
        row.setContentsMargins(0, 0, 0, 0)
        self._content = content = ChatSurface()
        row.addWidget(content, 1)
        page.addWidget(self._workspace, 1)
        column = QVBoxLayout(content)
        column.setContentsMargins(0, CHAT_TOP_INSET, 0, 0)
        self.chat = ChatView()
        column.addWidget(self.chat, 1)
        self.bottom_glass = BottomGlassPane(content)
        self.greeting = QLabel(GREETING, content)
        self.greeting.setObjectName("startupGreeting")
        self.greeting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.greeting.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.greeting_opacity = QGraphicsOpacityEffect(self.greeting)
        self.greeting_opacity.setOpacity(1.0)
        self.greeting.setGraphicsEffect(self.greeting_opacity)

        self.composer = content.composer = ComposerFrame(content)
        self.composer.setObjectName("composer")
        self.composer.setFixedHeight(MESSAGE_COMPOSER_HEIGHT)
        self._stack = QStackedLayout(self.composer)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._message = QWidget(self.composer)
        self._message.setObjectName("messageComposer")
        self._stack.addWidget(self._message)
        box = QVBoxLayout(self._message)
        box.setContentsMargins(18, 10, 16, 10)
        box.setSpacing(6)
        self.input = ChatInput()
        configure_input(self.input)
        self.input.submit_requested.connect(self.send)
        self.input.textChanged.connect(self._typed)
        self.input.document().documentLayout().documentSizeChanged.connect(self._fit_draft)
        box.addWidget(self.input, 1)
        tools, self.folder_button = composer_tools(self._message)
        self.folder_button.clicked.connect(lambda: os.startfile(self.session.workspace.root))
        slot = QWidget()
        slot.setFixedSize(COMPOSER_CONTROL_SIZE, COMPOSER_CONTROL_SIZE)
        self.send_button, self.stop_button = QPushButton(slot), QPushButton(slot)
        configure_send(self.send_button)
        self.send_button.clicked.connect(self.send)
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setFixedSize(COMPOSER_CONTROL_SIZE, COMPOSER_CONTROL_SIZE)
        configure_stop(self.stop_button, "Stop")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.hide()
        self.model = composer_selector(self._message, "Model", 130)
        self.model.addItem(model_name)
        self.model.setToolTip("This edition runs one fixed local model")
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        toolbar.addWidget(tools)
        toolbar.addStretch(1)
        toolbar.addWidget(self.model)
        toolbar.addWidget(slot)
        box.addLayout(toolbar)
        self.setCentralWidget(root)

    # Placement follows Desktop: the message box starts in the middle and moves down with the first message.
    def _target(self):
        content, height = self._content, self.composer.height()
        width = min(COMPOSER_WIDTH, max(320, content.width() - 32))
        y = (max(24, (content.height() - height) // 2) if self._intro_active
             else max(16, content.height() - COMPOSER_BOTTOM_MARGIN - height))
        return QRect(max(16, (content.width() - width) // 2), y, width, height)

    def _position(self):
        if not hasattr(self, "model"):
            return
        target = self._target()
        self.chat.set_composer_clearance(target.height() + COMPOSER_BOTTOM_MARGIN + 18)
        self.bottom_glass.setGeometry(0, target.y(), self._content.width(), self._content.height() - target.y())
        if self._intro is None:
            self.composer.setGeometry(target)
        width = min(760, max(320, self._content.width() - 64))
        self.greeting.setGeometry(max(16, (self._content.width() - width) // 2),
                                  max(24, target.y() - GREETING_GAP - GREETING_HEIGHT), width, GREETING_HEIGHT)
        self.greeting.setVisible(self._intro_active)
        for item in (self.bottom_glass, self.greeting, self.composer):
            item.raise_()
        self.drag_strip.setGeometry(7, 7, max(0, self._root.width() - self.window_controls.width() - 16),
                                    CAPTION_HEIGHT - 7)
        self.new_button.move(8, 8)
        self.window_controls.move(self._root.width() - self.window_controls.width() - 8, 8)
        for item in (self.drag_strip, self.new_button, self.window_controls):
            item.raise_()

    def _end_intro_animation(self):
        if self._intro is not None:
            self._intro.stop()
            self._intro.deleteLater()
            self._intro = None

    def _leave_intro(self):
        if not self._intro_active:
            return
        start = self.composer.geometry()
        self._intro_active = False
        if not self.isVisible():
            self._position()
            return
        self._intro = group = MotionParallelAnimationGroup(self)
        self._position()
        self.greeting.show()
        for target, name, first, last in ((self.composer, b"geometry", start, self._target()),
                                          (self.greeting_opacity, b"opacity", 1.0, 0.0)):
            animation = MotionPropertyAnimation(target, name, group)
            animation.setDuration(INTRO_MS)
            animation.setStartValue(first)
            animation.setEndValue(last)
            animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
            group.addAnimation(animation)
        group.finished.connect(self._intro_finished)
        group.start()

    def _intro_finished(self):
        self._end_intro_animation()
        self._position()

    def _composer_height(self, height, *, animated=True):
        if self._resize is not None:
            self._resize.stop()
            self._resize.deleteLater()
            self._resize = None

        def resize(value):
            self.composer.setFixedHeight(int(value))
            self._position()
        if not animated or not self.isVisible() or self.composer.height() == height:
            resize(height)
            return
        self._resize = animation = MotionVariantAnimation(self)
        animation.setDuration(APPROVAL_MS)
        animation.setStartValue(self.composer.height())
        animation.setEndValue(height)
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        animation.valueChanged.connect(resize)
        animation.start()

    def _fit_draft(self, *_):
        document = self.input.document()
        padding = self.input.height() - self.input.viewport().height()
        one_line = document.blockCount() == 1 and document.firstBlock().layout().lineCount() <= 1
        extra = 0 if one_line else min(MAX_DRAFT, max(0, round(document.size().height()) + padding - INPUT_HEIGHT))
        self.input.setFixedHeight(INPUT_HEIGHT + extra)
        self.input.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if extra == MAX_DRAFT
                                              else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if self._panel is None:
            self._composer_height(self._message_height(), animated=False)

    def _message_height(self):
        return MESSAGE_COMPOSER_HEIGHT + self.input.height() - INPUT_HEIGHT

    def _typed(self):
        self._typed_at = monotonic()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._position()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._window_frame.configure()
        QTimer.singleShot(0, self, self._position)

    def nativeEvent(self, event_type, message):  # noqa: N802
        frame = getattr(self, "_window_frame", None)
        if frame is not None:
            handled, result = frame.handle(message)
            if handled:
                return True, result
        return super().nativeEvent(event_type, message)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "window_controls"):
            self.window_controls.refresh()

    def review_interrupted(self):
        pending = self.session.interrupted
        if not pending:
            return
        names = "\n".join(f"- {item.capability}" for item in pending)
        QMessageBox.warning(self, "Please check your files", "O.R.S.I. closed while these changes were running. "
                            "They may or may not be done:\n\n" + names + "\n\nCheck the workspace folder, then press OK.")
        self.session.acknowledge(pending)

    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self.worker is not None:
            return
        self.input.clear()
        self._leave_intro()
        self.chat.add_message("User", text)
        self.chat.set_thinking(True)
        self._busy(True)
        self.cancellation = CancellationSource()
        self.worker = Thread(target=self._work, args=(text, self.cancellation.token), daemon=True)
        self.worker.start()

    def _work(self, text, token):
        try:
            self.bridge.finished.emit(self.session.ask(text, token))
        except TaskCancelled:
            self.bridge.failed.emit("Stopped.")
        except Exception as error:
            log.exception("The turn failed")
            self.bridge.failed.emit(str(error) or type(error).__name__)

    def _busy(self, busy):
        self.new_button.setEnabled(not busy)
        self.send_button.setVisible(not busy)
        self.stop_button.setVisible(busy)

    def _done(self):
        if self._panel is not None:
            self._panel.finish(False)  # The turn is over, so its question is too.
        self.worker = self.cancellation = None
        self._busy(False)
        self.input.setFocus()

    def _show_reply(self, reply):
        seconds = self.chat.set_thinking(False)
        text = reply.text or ("Stopped." if reply.status == "cancelled" else f"No reply ({reply.status}).")
        self.chat.add_message("Agent", text, reply.status != "completed", duration_seconds=seconds)
        if reply.notes:
            self.chat.add_message("Agent", "Please note\n" + "\n".join(reply.notes), True)
        self._done()

    def _show_failure(self, text):
        self.chat.set_thinking(False)
        self.chat.add_message("Agent", text, True)
        self._done()

    def _review(self, record):
        """Runs on the worker thread and waits for the user's decision."""
        self._answer = False
        self._answered.clear()
        token = self.cancellation.token
        self.bridge.question.emit(record)
        while not self._answered.wait(0.1):
            if token.is_cancelled or self._closing:
                return False
        return self._answer

    # The approval panel asks these two. The session still checks the file and the time limit after a yes.
    def approval_status(self, approval_id):
        return self.session.runtime.approval_status(approval_id)

    def resolve_approval(self, approval_id, approved):
        self._answer = approved is True
        self._answered.set()

    def _show_approval(self, record):
        if self.worker is None or self.cancellation.token.is_cancelled:
            return
        panel = create_inline_approval(self.composer, self, record, self._approval_finished)
        if panel is None:
            self.resolve_approval(record.approval_id, False)
            return
        self._panel = panel
        self._end_intro_animation()
        # Enter approves. Never let one that was meant for the message box do that.
        typing = self.input.hasFocus() and (bool(self.input.toPlainText().strip()) or monotonic() - self._typed_at < 2)
        height = 154 if record.capability == "filesystem.mkdir" else 280
        panel.setMinimumHeight(height)
        self.theme_controller.apply_tree(panel)
        self._stack.addWidget(panel)
        self._stack.setCurrentWidget(panel)
        self._composer_height(height)
        if typing:
            self.chat.setFocus()
            panel.wait_for_click()
        else:
            panel.setFocus()
        self.chat.set_activity("Waiting for your approval…")

    def _approval_finished(self):
        panel, self._panel = self._panel, None
        if panel is not None:
            self._stack.removeWidget(panel)
            panel.hide()
        self._stack.setCurrentWidget(self._message)
        self._composer_height(self._message_height())
        self.chat.set_activity("Working…")
        self.input.setFocus()

    def stop(self):
        if self.cancellation is not None:
            self.cancellation.cancel()

    def new_chat(self):
        if self.worker is None:
            self.session.new_chat()
            self.chat.clear_messages()
            self._end_intro_animation()
            self._intro_active = True
            self.greeting_opacity.setOpacity(1.0)
            self._position()
            self.input.setFocus()

    def closeEvent(self, event):  # noqa: N802
        self._closing = True
        self.stop()
        if self.worker is not None:
            self.worker.join(10)
        self.session.close()
        event.accept()


def run(node, open_backend, model_name):
    app = QApplication([])
    configure_application(app)
    load_font(app)
    try:
        backend = open_backend()
        try:
            window = KiraWindow(node, backend, model_name)
            window.show()
            window.review_interrupted()
            return app.exec()
        finally:
            backend.close()
    except OSError:
        QMessageBox.critical(None, "O.R.S.I.", "O.R.S.I. is already open, or its folder cannot be written.")
    except Exception as error:
        QMessageBox.critical(None, "O.R.S.I.", str(error) or type(error).__name__)
    return 1
