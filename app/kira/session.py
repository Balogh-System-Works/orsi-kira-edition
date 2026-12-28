"""One conversation with the local model. The host executes tools and asks the user before each change."""
from dataclasses import dataclass, replace
import json
import msvcrt
import os
from pathlib import Path
import re
from threading import Lock
from uuid import uuid4

from app.agent.bootstrap import build_agent_runtime
from app.inference.engine import InferenceEngine
from app.kira.protocol import (CHANGES, CONTROL, COPY, DONE, EDIT, FIND, LIST, MOVE, READ, READ_TOOLS, SEARCH, TOOLS,
                               WRITE, ProtocolStop, absolute, budgeted, compact_result, complete_read, content_state,
                               encode, local_definitions, path_fields, project, replacement_notice)
from app.portable.workspace import Workspace
from app.runtime.cancellation import CancellationSource, CancellationToken, LinkedCancellationToken
from app.security.credential_data import credential_path
from app.security.host_access import HostAccessPolicy
from app.settings.agent import AgentFeatureConfig, AgentRuntimeLimits
from app.vault.files import ordinary

MAX_EARLIER = 4
MAX_PROMPT_BYTES = 8192
LIMITS = dict(max_steps=10, max_model_requests=8, max_capability_calls=8, max_protocol_failures=1,
              overall_timeout_seconds=300, max_transcript_bytes=512 * 1024)
STOP_TEXT = {
    "context_budget": "This is too much text for Kira's memory. Start a new chat or ask for a smaller part.",
    "reserved_delimiter": "The text contains control characters of the model, so it was not passed on.",
}


class KiraAdapter(InferenceEngine):
    mode = "local"

    def __init__(self, backend, root):
        self.backend, self.root = backend, root
        self.context_length = backend.context_length
        self.max_response_tokens = backend.max_response_tokens
        self.earlier, self.declined = {}, set()
        self.cancellation, self.last_stop = None, None

    def set_request_cancellation(self, token=None):
        self.cancellation = token

    def cancel_current_request(self):
        self.backend.cancel_current_request()

    def respond(self, messages):
        self.last_stop = "native_calls_required"
        raise ProtocolStop(self.last_stop, "This edition requires native tool calls")

    def respond_with_capabilities(self, messages, capabilities):
        try:
            definitions = local_definitions(capabilities)
            request = budgeted(project(messages, definitions, self.root, earlier=self.earlier,
                                       declined=self.declined), definitions, self.backend)
        except ProtocolStop as error:
            self.last_stop = error.code
            raise
        self.cancellation.raise_if_cancelled()
        response = self.backend.respond_with_capabilities(request, definitions)
        self.cancellation.raise_if_cancelled()
        calls = []
        for call in response.capability_calls:
            paths = {field: absolute(call.arguments[field], self.root)
                     for field in path_fields(call.capability) if field in call.arguments}
            calls.append(call.model_copy(update={"arguments": {**call.arguments, **paths}}) if paths else call)
        return response.model_copy(update={"capability_calls": tuple(calls)}) if calls else response


@dataclass(frozen=True)
class EarlierTurn:
    """What a follow-up may see. Tool output is never kept here."""
    messages: tuple[dict, ...]
    facts: dict


@dataclass(frozen=True)
class Reply:
    text: str
    status: str
    notes: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()


def outcome_unknown(run):
    """The host returns this empty result when it cannot resume a turn. Work may have been done."""
    return run.status.value == "incomplete" and not run.model_requests and not run.settled_calls


def outcomes(run):
    """What the host confirms about each call. It says nothing about the correctness of the answer."""
    def classify(item):
        if not item.result.success:
            return item.result.error.code.value
        name, out = item.call.capability, item.result.output
        if name in DONE and (out.get(DONE[name]) is not True or (name in (WRITE, COPY, MOVE) and not out.get("sha256"))):
            return "unverified"
        if name == EDIT and not (out.get("replacements") and out.get("sha256")):
            return "unverified"
        compact = compact_result({"success": True, "capability": name, "output": out})
        if "output_omitted" in compact:
            return "output_omitted"
        if name in READ_TOOLS and not complete_read({"role": "capability", "capability": name, "result": compact}):
            return "partial"
        return "verified"
    return tuple(f"{item.call.capability}:{classify(item)}" for item in run.settled_calls)


def partly_read(run):
    """Files whose last-read revision never reached the model in full: name, bytes read, all bytes."""
    files = {}
    for item in run.settled_calls:
        if item.call.capability != READ or not item.result.success:
            continue
        out = item.result.output
        pages = files.pop(out["path"], None)
        if pages is None or pages[0] != out["revision"]:
            pages = out["revision"], out["total_size_bytes"], []
        if "output_omitted" not in compact_result({"success": True, "capability": READ, "output": out}):
            pages[2].append((out["offset"], out["end_offset"]))
        files[out["path"]] = pages
    found = []
    for path, (_, total, spans) in files.items():
        count = end = 0
        for start, stop in sorted(spans):
            count += max(0, stop - max(start, end))
            end = max(end, stop)
        if count < total:
            found.append((Path(path).name, count, total))
    return found


def unopened(prompt, run, folder):
    """Files in the workspace folder that the request names, although no tool call of this turn used them."""
    used = set()
    for item in run.settled_calls:
        name, arguments = item.call.capability, item.call.arguments
        if name in READ_TOOLS and not item.result.success:
            continue  # A failed read opened nothing. A declined change still concerned its file.
        if name == SEARCH:
            return []  # A search reads the files itself.
        paths = [value for key, value in arguments.items() if key.endswith("path") and type(value) is str]
        if name == FIND:
            paths = [Path(arguments.get("path") or "", arguments["name"])]
        used.update(os.path.normcase(os.path.abspath(folder / path)) for path in paths)
    missed = []
    # The longest name first, so that a.txt is not found inside a.txt-old.
    for path in sorted(folder.iterdir(), key=lambda path: -len(path.name)):
        prompt, count = re.subn(rf"(?<![\w./\\-]){re.escape(path.name)}(?!\w|\.\w)", " ", prompt, flags=re.IGNORECASE)
        if count and path.is_file() and os.path.normcase(os.path.abspath(path)) not in used:
            missed.append(path.name)
    return sorted(missed)


class KiraSession:
    """Owns the state and workspace folders below one application folder. `review` answers True or False."""
    def __init__(self, node: Path, backend, review):
        if getattr(backend, "mode", "local") != "local" or not callable(review):
            raise PermissionError("Kira needs a local model and someone who can approve changes")
        ordinary(node)
        self.node = node.resolve(strict=True)
        state = self.node / "state"
        ordinary(state)
        state.mkdir(exist_ok=True)
        lease = state / "runtime.lock"
        ordinary(lease)
        # A second runtime would mark the running calls of the first as interrupted.
        self._lease = lease.open("a+b")
        try:
            self._lease.seek(0)
            msvcrt.locking(self._lease.fileno(), msvcrt.LK_NBLCK, 1)
            self._closed, self._turn, self._review = CancellationSource(), Lock(), review
            self._earlier = []
            self._omitted = 0
            self.workspace = Workspace(self.node)
            root = self.workspace.root
            self.policy = replace(HostAccessPolicy.portable_root(self.node),
                                  protected_roots=(state,), workspace_root=root)
            self.adapter = KiraAdapter(backend, root)
            self.runtime = build_agent_runtime(
                self.adapter, portable_root=self.node, state_directory=state, host_access_policy=self.policy,
                workspace=self.workspace, task_scope_roots=(root,),
                config=AgentFeatureConfig(
                    **{name.replace(".", "_") + "_enabled": True for name in TOOLS}, full_local_write_enabled=False,
                    general_execution_enabled=False, deployment_enabled=False,
                    runtime_limits=AgentRuntimeLimits(**LIMITS)))
            if {d.name for d in self.runtime.registry.model_definitions()} != set(TOOLS):
                raise RuntimeError("The tool set of this edition changed")
            self.runtime.set_approval_requester(self._ask)
            if not self.runtime.tool_approval_required:
                raise RuntimeError("This edition requires approvals")
        except BaseException:
            self._lease.close()
            raise

    def _ask(self, record):
        """The question shows the exact file. A yes covers only the content that existed when it was asked."""
        approved, before, replaced = False, None, None
        path = Path(record.resource) if record.resource else None
        if (record.capability in CHANGES and path is not None and path.is_relative_to(self.workspace.root)
                and not credential_path(record.resource)):
            try:
                if record.capability in (WRITE, COPY, MOVE):
                    replaced, before = path, content_state(path)
                    record = replacement_notice(record, before is not None)
                answer = self._review(record)
                if answer is not True:
                    self.adapter.declined.add(record.call_id)
                else:
                    self._closed.token.raise_if_cancelled()
                    approved = replaced is None or content_state(replaced) == before
            except (OSError, RuntimeError, ValueError):
                approved = False  # Nobody can say what would be lost.
        self.runtime.resolve_approval(record.approval_id, approved)

    @property
    def interrupted(self):
        """Changes that were running when the program stopped. Their outcome is unknown."""
        return self.runtime.executor.journal.review_required

    def acknowledge(self, snapshot):
        if not snapshot or snapshot != self.interrupted:
            raise ValueError("The list of interrupted changes is out of date")
        self.runtime.executor.journal.acknowledge_unknown_outcomes(tuple(item.call_id for item in snapshot))

    def new_chat(self):
        with self._turn:
            self._earlier, self._omitted = [], 0

    def ask(self, prompt, cancellation=None):
        if type(prompt) is not str or not prompt.strip() or len(prompt.encode()) > MAX_PROMPT_BYTES:
            raise ValueError("Write a message of at most 8 KB")
        if any(marker in prompt for marker in CONTROL):
            raise ValueError("The message contains control characters of the model")
        if not self._turn.acquire(blocking=False):
            raise RuntimeError("Kira is still answering")
        try:
            self._closed.token.raise_if_cancelled()
            self.adapter.last_stop = None
            facts = {"earlier_turns": [turn.facts for turn in self._earlier]} if self._earlier else {}
            if self._omitted:
                facts["earlier_turns_omitted"] = self._omitted
            self.adapter.earlier = facts
            root = self.workspace.root
            history = [message for turn in self._earlier for message in turn.messages]
            run = self.runtime.run(
                [*history, {"role": "user", "content": prompt}], session_id="local", turn_id=uuid4().hex,
                portable_root=root, host_access_policy=self.policy, allowed_read_roots=(root,), capability_names=TOOLS,
                cancellation=LinkedCancellationToken(self._closed.token, cancellation or CancellationToken()),
                retain_settled_evidence=True)
            done = outcomes(run)
            self._remember(prompt, run, done)
            return self._reply(prompt, run, done)
        finally:
            self._turn.release()

    def _remember(self, prompt, run, done):
        facts = {"status": run.status.value, "operations": list(done)}
        if outcome_unknown(run):
            facts["outcome_unknown"] = True
        if run.run_receipt_unavailable:
            facts["receipt_saved"] = False
        messages = [{"role": "user", "content": prompt}]
        if run.status.value == "completed" and run.assistant_text:
            messages.append({"role": "assistant", "content": run.assistant_text})
        if any(marker in encode(messages) for marker in CONTROL):
            messages = []  # The facts still count this turn. Its text would stop every follow-up.
        self._earlier.append(EarlierTurn(tuple(messages), facts))
        if len(self._earlier) > MAX_EARLIER:
            self._earlier.pop(0)
            self._omitted += 1

    def _reply(self, prompt, run, done):
        notes = [f"{name}: only {count:,} of {total:,} bytes were read. The reply may miss the rest."
                 for name, count, total in partly_read(run)]
        notes += [f"{name}: you named this file, but it was not opened for this reply."
                  for name in unopened(prompt, run, self.workspace.root)]
        text = run.assistant_text or STOP_TEXT.get(self.adapter.last_stop, "")
        return Reply(text, run.status.value, tuple(notes), done)

    def close(self):
        self._closed.cancel()
        try:
            self.runtime.shutdown()
        finally:
            self._lease.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
