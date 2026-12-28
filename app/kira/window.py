"""The whole user interface: a chat, a question before each change, and the workspace folder."""
import os
from threading import Event, Thread

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPlainTextEdit,
                               QPushButton, QTextEdit, QVBoxLayout, QWidget)

from app.kira.session import KiraSession
from app.runtime.cancellation import CancellationSource, TaskCancelled

QUESTIONS = {
    "filesystem.edit_text": "Apply this edit?", "filesystem.write_text": "Write this file?",
    "filesystem.mkdir": "Create this folder?", "filesystem.copy": "Copy this file?",
    "filesystem.move": "Move this file?", "filesystem.trash": "Send this to the Recycle Bin?",
}
STYLE = """
QWidget { background: #10141b; color: #e6ebf2; font-family: 'Segoe UI'; font-size: 14px; }
QTextEdit, QPlainTextEdit { background: #171d27; border: 1px solid #273142; border-radius: 8px; padding: 8px; }
QPushButton { background: #243047; border: 0; border-radius: 8px; padding: 9px 16px; }
QPushButton:hover { background: #30405e; }
QPushButton:focus { border: 1px solid #7fb0ff; }
QPushButton:disabled { color: #6b7789; }
#question { border: 1px solid #d8a24a; border-radius: 8px; }
#question QLabel { background: transparent; }
"""


class Prompt(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.submitted.emit()
        else:
            super().keyPressEvent(event)


class Bridge(QObject):
    """Carries results from the worker thread to the window."""
    question = Signal(object)
    finished = Signal(object)
    failed = Signal(str)


class KiraWindow(QMainWindow):
    def __init__(self, node, backend):
        super().__init__()
        self.setWindowTitle("O.R.S.I. Kira edition")
        self.resize(820, 720)
        self.bridge = Bridge()
        self.bridge.question.connect(self._show_question)
        self.bridge.finished.connect(self._show_reply)
        self.bridge.failed.connect(self._show_failure)
        self.worker = self.cancellation = None
        self._answer, self._answered, self._closing = False, Event(), False
        self.session = KiraSession(node, backend, self._review)

        self.chat = QTextEdit(readOnly=True)
        self.chat.setAccessibleName("Conversation")
        self.status = QLabel("Ready. Kira only sees files in the workspace folder.")
        self.input = Prompt(placeholderText="Ask Kira about your files")
        self.input.setAccessibleName("Message")
        self.input.setFixedHeight(80)
        self.input.submitted.connect(self.send)
        self.send_button = QPushButton("Send", clicked=self.send)
        self.stop_button = QPushButton("Stop", clicked=self.stop, enabled=False)
        self.new_button = QPushButton("New chat", clicked=self.new_chat)
        folder = QPushButton("Open workspace", clicked=lambda: os.startfile(self.session.workspace.root))

        self.question = QFrame(objectName="question", visible=False)
        box = QVBoxLayout(self.question)
        self.question_title = QLabel()
        self.question_title.setTextFormat(Qt.TextFormat.PlainText)
        self.question_title.setWordWrap(True)
        self.question_preview = QPlainTextEdit(readOnly=True)
        self.question_preview.setFont(QFont("Consolas", 10))
        self.question_preview.setMaximumHeight(240)
        self.yes = QPushButton("Yes, do it", clicked=lambda: self._decide(True))
        self.no = QPushButton("No", clicked=lambda: self._decide(False))
        answers = QHBoxLayout()
        answers.addStretch()
        answers.addWidget(self.no)
        answers.addWidget(self.yes)
        box.addWidget(self.question_title)
        box.addWidget(self.question_preview)
        box.addLayout(answers)

        top, bottom = QHBoxLayout(), QHBoxLayout()
        top.addWidget(self.status, 1)
        top.addWidget(folder)
        top.addWidget(self.new_button)
        bottom.addWidget(self.input, 1)
        bottom.addWidget(self.stop_button)
        bottom.addWidget(self.send_button)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addLayout(top)
        layout.addWidget(self.chat, 1)
        layout.addWidget(self.question)
        layout.addLayout(bottom)
        self.setCentralWidget(page)
        self.setStyleSheet(STYLE)
        self.input.setFocus()

    def _line(self, speaker, text):
        """Plain text only. Nothing from the model or a file is ever read as formatting or a link."""
        cursor = self.chat.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(f"{speaker}\n{text}\n\n")
        self.chat.setTextCursor(cursor)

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
        self._line("You", text)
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
            self.bridge.failed.emit(str(error) or type(error).__name__)

    def _busy(self, busy):
        self.send_button.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        self.stop_button.setEnabled(busy)
        self.status.setText("Kira is working..." if busy else "Ready.")

    def _done(self):
        self.worker = self.cancellation = None
        self.question.hide()
        self._busy(False)
        self.input.setFocus()

    def _show_reply(self, reply):
        text = reply.text or ("Stopped." if reply.status == "cancelled" else f"No reply ({reply.status}).")
        self._line("Kira", "\n".join([text, *(f"Note: {note}" for note in reply.notes)]))
        self._done()

    def _show_failure(self, text):
        self._line("O.R.S.I.", text)
        self._done()

    def _review(self, record):
        """Runs on the worker thread and waits for the click."""
        self._answer = False
        self._answered.clear()
        token = self.cancellation.token
        self.bridge.question.emit(record)
        while not self._answered.wait(0.1):
            if token.is_cancelled or self._closing:
                return False
        return self._answer

    def _show_question(self, record):
        self.question_title.setText(f"{QUESTIONS[record.capability]}\n{record.resource}")
        self.question_preview.setPlainText(record.approval_preview or "")
        self.question.show()
        self.status.setText("Kira needs your answer.")
        self.no.setFocus()  # Enter must never approve by accident.

    def _decide(self, answer):
        self._answer = answer
        self.question.hide()
        self.status.setText("Kira is working...")
        self._answered.set()

    def stop(self):
        if self.cancellation is not None:
            self.cancellation.cancel()

    def new_chat(self):
        if self.worker is None:
            self.session.new_chat()
            self.chat.clear()

    def closeEvent(self, event):
        self._closing = True
        self.stop()
        if self.worker is not None:
            self.worker.join(10)
        self.session.close()
        event.accept()


def run(node, open_backend):
    app = QApplication([])
    try:
        backend = open_backend()
        try:
            window = KiraWindow(node, backend)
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
