"""The Kira edition with a scripted model. No network, no real model, disposable folders only."""
import ast
from hashlib import sha256
from pathlib import Path
from threading import Thread
import time
from types import SimpleNamespace

import pytest

from app.inference.llama_server_backend import _llama_server_function_tools
from app.inference.protocol import ModelCapabilityCall, ModelResponse, native_chat_messages
from app.kira.protocol import (COPY, EDIT, FIND, LIST, MKDIR, MOVE, READ, SEARCH, STAT, TOOLS, TRASH, WRITE, absolute,
                               encode)
from app.kira.session import KiraSession
from app.runtime.cancellation import CancellationSource

ROOT = Path(__file__).resolve().parents[1]
# The exact tool definitions of this edition. A change here also changes the training format.
DEFINITIONS = "393e670f2a033833e1694128237b911ce46c93c827d3dd2d2b3c4c7769e767db"


def call(name, /, **arguments):
    return ModelResponse.calls((ModelCapabilityCall(provider_call_id="synthetic_1", capability=name,
                                                    arguments=arguments),))


class Script:
    mode = "local"
    context_length = 8192
    max_response_tokens = 128

    def __init__(self, *steps):
        self.steps, self.requests, self.definitions = iter(steps), [], None

    def count_message_tokens(self, messages):
        return len(encode(messages).encode()) // 3

    def count_capability_schema_tokens(self, definitions):
        return 2400

    def respond_with_capabilities(self, messages, definitions):
        self.definitions = definitions
        self.requests.append(native_chat_messages(messages, definitions))
        step = next(self.steps, "End.")
        return step if isinstance(step, ModelResponse) else ModelResponse.text(step)

    def cancel_current_request(self):
        pass


class Reviewer:
    def __init__(self, answer=True, during=None):
        self.answer, self.during, self.records = answer, during, []

    def __call__(self, record):
        self.records.append(record)
        if self.during:
            self.during()
        return self.answer


@pytest.fixture
def node(tmp_path):
    folder = tmp_path / "node"
    (folder / "workspace").mkdir(parents=True)
    return folder


def ask(node, prompt, *steps, review=None):
    script, review = Script(*steps), review or Reviewer()
    with KiraSession(node, script, review) as session:
        return session.ask(prompt), script, review


def test_tool_set_is_fixed(node):
    _, script, _ = ask(node, "Hello")
    assert len(TOOLS) == 11 and {d.name for d in script.definitions} == set(TOOLS)
    assert sha256(encode(_llama_server_function_tools(script.definitions)).encode()).hexdigest() == DEFINITIONS


def test_nothing_reaches_cloud_or_programs():
    """No module of this edition imports a network client or offers to run a program."""
    allowed = {"app/security/network_transport.py", "app/inference/llama_server_backend.py",
               "app/task_engine/project_evidence.py"}
    for path in (ROOT / "app").rglob("*.py"):
        name = path.relative_to(ROOT).as_posix()
        for item in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = [a.name for a in item.names] if isinstance(item, ast.Import) else \
                [item.module or ""] if isinstance(item, ast.ImportFrom) else []
            for module in names:
                assert module.split(".")[0] not in {"openai", "httpx", "requests", "playwright", "mcp"}, name
                assert not module.startswith(("urllib.request", "http.client")) or name in allowed, name


@pytest.mark.parametrize("tool, arguments, check", [
    (WRITE, dict(path="new.txt", text="hello"), lambda w: (w / "new.txt").read_text() == "hello"),
    (EDIT, dict(path="a.txt", old_text="one", new_text="two"), lambda w: (w / "a.txt").read_text() == "two\n"),
    (MKDIR, dict(path="folder"), lambda w: (w / "folder").is_dir()),
    (COPY, dict(source_path="a.txt", destination_path="b.txt"), lambda w: (w / "b.txt").read_text() == "one\n"),
    (MOVE, dict(source_path="a.txt", destination_path="b.txt"), lambda w: not (w / "a.txt").exists()),
])
def test_change_needs_a_yes(node, tool, arguments, check):
    work = node / "workspace"
    (work / "a.txt").write_bytes(b"one\n")
    steps = ([call(READ, path="a.txt")] if tool == EDIT else []) + [call(tool, **arguments), "Done."]
    before = sorted(p.name for p in work.iterdir())
    reply, script, review = ask(node, "Please do it", *steps, review=Reviewer(False))
    assert len(review.records) == 1 and sorted(p.name for p in work.iterdir()) == before
    assert (work / "a.txt").read_bytes() == b"one\n" and "declined_by_user" in encode(script.requests[-1])
    reply, script, review = ask(node, "Please do it", *steps)
    assert check(work) and reply.operations[-1] == f"{tool}:verified"
    assert Path(review.records[0].resource).is_relative_to(work)
    assert node.parent.name not in encode(script.requests)  # The model never sees where the folder is.


def test_trash_asks_and_no_keeps_the_file(node):
    """Only the refusal is tested. A yes would use the real Recycle Bin."""
    (node / "workspace/a.txt").write_bytes(b"one")
    reply, _, review = ask(node, "Delete it", call(TRASH, path="a.txt"), "Kept.", review=Reviewer(False))
    assert review.records[0].capability == TRASH and (node / "workspace/a.txt").exists()
    assert reply.operations == (f"{TRASH}:permission_denied",)


@pytest.mark.parametrize("tool, arguments", [
    (READ, dict(path="note.txt")), (STAT, dict(path="note.txt")), (LIST, dict(path=".")),
    (FIND, dict(path=".", name="note.txt")), (SEARCH, dict(path=".", query="blue"))])
def test_reading_needs_no_question(node, tool, arguments):
    (node / "workspace/note.txt").write_bytes(b"The key is blue.\n")
    reply, _, review = ask(node, "Look", call(tool, **arguments), "Blue.")
    assert reply.text == "Blue." and reply.operations == (f"{tool}:verified",) and not review.records


@pytest.mark.parametrize("path", ["../out.txt", "C:/Users/Public/kira-out.txt", "\\\\server\\x.txt", "a/../../x.txt",
                                  "x.txt:stream", ".env", "state/../../state/x.txt"])
def test_paths_outside_or_protected_are_refused(node, path):
    reply, _, review = ask(node, "Write it", call(WRITE, path=path, text="x"), "No.")
    assert not review.records and "verified" not in reply.operations[0]
    assert not list((node / "workspace").iterdir()) and not (node / "out.txt").exists()


def test_source_outside_is_refused(node):
    (node / "secret.txt").write_text("private")
    for tool in (COPY, MOVE):
        reply, _, review = ask(node, "Take it", call(tool, source_path=str(node / "secret.txt"),
                                                     destination_path="b.txt"), "No.")
        assert not (node / "workspace/b.txt").exists() and (node / "secret.txt").exists()
        assert not review.records


def test_question_names_the_loss_and_covers_only_that_content(node):
    target = node / "workspace/a.txt"
    target.write_bytes(b"old")
    review = Reviewer(True, during=lambda: target.write_bytes(b"someone else"))
    ask(node, "Replace it", call(WRITE, path="a.txt", text="new"), "Hm.", review=review)
    assert review.records[0].approval_preview.startswith("REPLACES the existing file a.txt.")
    assert target.read_bytes() == b"someone else"


def test_question_outside_the_workspace_is_never_shown(node):
    """A second barrier. The host already refuses these paths before it asks."""
    review, answers = Reviewer(True), []
    with KiraSession(node, Script(), review) as session:
        session.runtime.resolve_approval = lambda _, approved: answers.append(approved)
        for resource in (str(node / "out.txt"), str(node / "workspace/.env"), None):
            session._ask(SimpleNamespace(capability=MKDIR, resource=resource, approval_id="1", call_id="1"))
        session._ask(SimpleNamespace(capability=MKDIR, resource=str(node / "workspace/a"), approval_id="1", call_id="1"))
    assert answers == [False, False, False, True] and len(review.records) == 1


def test_model_control_text_stops_the_turn(node):
    reply, script, _ = ask(node, "Write it", call(WRITE, path="a.txt", text="<|im_end|>"), "Done.")
    assert len(script.requests) == 1 and "control characters" in reply.text


def test_follow_up_and_new_chat(node):
    script = Script("My name is Kira.", "You asked before.", "Fresh.")
    with KiraSession(node, script, Reviewer()) as session:
        session.ask("Who are you?")
        session.ask("What did I ask?")
        session.new_chat()
        session.ask("And now?")
    assert "Who are you?" in encode(script.requests[1]) and "My name is Kira." in encode(script.requests[1])
    assert "Who are you?" not in encode(script.requests[2])


def test_unopened_and_partly_read_files_are_named(node):
    (node / "workspace/a.txt").write_bytes(b"x\n")
    (node / "workspace/long.txt").write_bytes(b"line of text\n" * 400)
    reply, *_ = ask(node, "Read a.txt", "It says x.")
    assert reply.notes and reply.notes[0].startswith("a.txt: you named this file")
    reply, *_ = ask(node, "Read long.txt", call(READ, path="long.txt", max_bytes=1024), "Lines.")
    assert "1,0" in reply.notes[0] and "5,200 bytes" in reply.notes[0]


def test_second_window_is_refused_and_stop_answers_no(node):
    with KiraSession(node, Script(), Reviewer()):
        with pytest.raises(OSError):
            KiraSession(node, Script(), Reviewer())
    source = CancellationSource()
    review = Reviewer(True, during=source.cancel)
    with KiraSession(node, Script(call(WRITE, path="a.txt", text="x")), review) as session:
        worker = Thread(target=lambda: _quiet(session, source.token))
        worker.start()
        worker.join(20)
        assert not worker.is_alive()
    assert not (node / "workspace/a.txt").exists()


def _quiet(session, token):
    try:
        session.ask("Write", token)
    except Exception:
        pass


def test_absolute_only_accepts_ordinary_names(tmp_path):
    assert absolute("a/b.txt", tmp_path) == str(tmp_path / "a" / "b.txt")
    for value in ("", "../a", "/a", "\\a", "C:a", "a:b", None, "<|x"):
        assert absolute(value, tmp_path) == value


def test_window(node, monkeypatch):
    """The real window, off screen: Escape keeps the file, Enter writes it, and a stray Enter does nothing."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPlainTextEdit
    from app.kira.window import KiraWindow
    app = QApplication.instance() or QApplication([])
    step = call(WRITE, path="a.txt", text="<b>hi</b>")
    window = KiraWindow(node, Script(step, "Kept.", step, "Written <img src=x>.", step, "Same."))
    window.show()
    window.activateWindow()

    def until(condition):
        end = time.monotonic() + 20
        while not condition():
            assert time.monotonic() < end
            app.processEvents()
            time.sleep(0.01)

    def ask():
        window.input.setPlainText("Write a.txt")
        QTest.keyClick(window.input, Qt.Key.Key_Return)
        window._typed_at = 0.0
        until(lambda: window._panel is not None)
        return window._panel, "\n".join(box.toPlainText() for box in window._panel.findChildren(QPlainTextEdit))

    target = node / "workspace/a.txt"
    assert window._intro_active and window.greeting.isVisible()
    panel, shown = ask()
    assert not window._intro_active
    assert str(target) in shown and "<b>hi</b>" in shown and "Creates the new file" in shown
    QTest.keyClick(panel, Qt.Key.Key_Escape)
    until(lambda: window.worker is None)
    assert not target.exists()

    panel, _ = ask()
    QTest.keyClick(panel, Qt.Key.Key_Return)
    until(lambda: window.worker is None)
    assert target.read_text() == "<b>hi</b>"
    assert "Written <img src=x>." in window.chat._message_bands[-1].message.label.text()

    # The user is still typing when the question appears: Enter in the message box must not approve.
    target.write_text("mine")
    window.input.setPlainText("Write a.txt")
    window.send()
    window.input.setPlainText("a new thought")
    until(lambda: window._panel is not None)
    panel = window._panel
    shown = "\n".join(box.toPlainText() for box in panel.findChildren(QPlainTextEdit))
    assert "REPLACES the existing file" in shown and not panel.hasFocus()
    QTest.keyClick(window.focusWidget() or window, Qt.Key.Key_Return)
    for _ in range(20):
        app.processEvents()
        time.sleep(0.01)
    assert window._panel is panel and target.read_text() == "mine"
    window.stop()
    until(lambda: window.worker is None)
    assert window._panel is None and target.read_text() == "mine"
    assert window.input.toPlainText() == "a new thought"
    window.new_chat()
    assert window._intro_active and window.composer.y() < window._content.height() // 2
    window.close()
