"""What Kira sees of the host: short facts, compact results and codes instead of prose.

Taken from the kira-research adapter. The host keeps validating and executing every call.
"""
from copy import deepcopy
from hashlib import file_digest
import json
import os
from pathlib import Path

from app.agent.feedback import edit_recovery_feedback, protocol_feedback
from app.inference.engine import InferenceUnavailable
from app.inference.protocol import ModelProtocolFailureCode, native_chat_messages
from app.orchestration.completion_report import CompletionReport
from app.orchestration.repetition import REPEATED_FAILURE_GUIDANCE
from app.orchestration.runtime import GUIDANCE
from app.security.credential_data import credential_path

READ, STAT, FIND, LIST, SEARCH = READ_TOOLS = (
    "filesystem.read_text", "filesystem.stat", "filesystem.find", "filesystem.list", "filesystem.search")
EDIT, WRITE, MKDIR, COPY, MOVE, TRASH = CHANGES = (
    "filesystem.edit_text", "filesystem.write_text", "filesystem.mkdir", "filesystem.copy",
    "filesystem.move", "filesystem.trash")
# Kira 1 is trained on exactly this set. It does not change within this edition.
TOOLS = (*READ_TOOLS, *CHANGES)
# The output field that states a finished change. An edit reports its replacements instead.
DONE = {WRITE: "written", MKDIR: "created", COPY: "copied", MOVE: "moved", TRASH: "trashed"}
MAX_RESULT = 3072
BUDGET_MARGIN = 192
CONTROL = ("<|", "<tool_call>", "</tool_call>", "<tool_response>", "</tool_response>")
RESULT_FIELDS = {
    READ: ("text", "source_complete", "has_more", "next_read", "offset", "end_offset", "source_retired"),
    STAT: ("type", "size_bytes", "is_symlink", "is_reparse_point"),
    LIST: ("entries", "next_cursor", "has_more", "total_entries"),
    FIND: ("matches", "entries_scanned", "returned_matches"),
    SEARCH: ("matches", "truncated_by_matches", "truncated_files", "skipped_files", "files_scanned"),
    WRITE: ("written", "operation", "bytes_written", "sha256"),
    EDIT: ("replacements", "additions", "deletions", "sha256"),
    MKDIR: ("created", "type"),
    COPY: ("copied", "operation", "bytes_copied", "sha256"),
    MOVE: ("moved", "operation", "bytes_moved", "sha256"),
    TRASH: ("trashed", "placement", "type", "sha256"),
}
STOPS = ("unexpected_preamble", "unmapped_event", "invalid_transcript", "reserved_delimiter",
         "context_budget", "native_calls_required")
# The host's fixed messages for a refused file change. The model sees the short reason.
REASONS = (("The exact search text was not found", "text_not_found"),
           ("The search text has multiple matches", "text_not_unique"),
           ("The search text has overlapping matches", "text_not_unique"),
           ("The requested edit makes no change", "no_change"),
           ("An entry already exists", "target_exists"))
# A person answered no. A block by a rule stays permission_denied.
DECLINED = "declined_by_user"
# Arguments that Kira needs. Optional host fields for longer repair work stay at their defaults.
KEPT = {EDIT: ("path", "old_text", "new_text", "replace_all"), WRITE: ("path", "text")}
_REMINDER = CompletionReport().reminder().split("  ")


class ProtocolStop(InferenceUnavailable, ValueError):
    """A refusal by this edition. The code tells it apart from a server failure."""
    def __init__(self, code, message):
        if code not in STOPS:
            raise ValueError("Unknown stop code")
        self.code = code
        super().__init__(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def path_fields(name):
    if name in (COPY, MOVE):
        return "source_path", "destination_path"
    return ("path",) if name in CHANGES else ()


def absolute(value, root):
    """The host takes full paths for changes, Kira only knows her workspace.
    Anything that is not an ordinary name below it stays as it is, and the host refuses it."""
    if type(value) is not str or not value.strip() or ":" in value or value.startswith(("/", "\\")):
        return value
    parts = value.replace("\\", "/").split("/")
    if ".." in parts or credential_path(value) or any(marker in value for marker in CONTROL):
        return value
    return str(Path(root, *parts))


def relative(value, root):
    try:
        return Path(value).relative_to(root).as_posix()
    except (TypeError, ValueError):
        return value


def same_file(first, second):
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def local_definitions(definitions):
    """Shorter descriptions and workspace paths. The host still validates its own full schema."""
    adapted = []
    for definition in definitions:
        schema = deepcopy(definition.input_schema)
        update = {"input_schema": schema}
        properties = schema["properties"]
        if definition.name == READ:
            update["description"] = (
                "Read one UTF text page. The projected result limit is 3072 UTF-8 bytes. "
                "Small pages can use max_bytes=1024. next_read carries the offset and expected_revision. "
                "source_complete applies to the whole file. A changed revision invalidates earlier pages.")
        if definition.name in KEPT:
            schema.pop("$defs", None)
            properties = schema["properties"] = {key: properties[key] for key in KEPT[definition.name]}
            schema["required"] = [key for key in schema.get("required", ()) if key in properties]
        if definition.name == EDIT:
            update["description"] = "Replace an exact excerpt of a UTF-8 file. The user approves the complete diff."
            properties["old_text"] = {"type": "string", "description":
                "One unique exact excerpt from a read of this file, including its line endings."}
            properties["new_text"] = {"type": "string", "description": "Replacement for the whole excerpt."}
        for field in ("path", "source_path", "destination_path"):
            if field in properties:
                properties[field]["description"] = "Path relative to the workspace." + (
                    " Use . for the workspace folder itself." if definition.name in READ_TOOLS else "")
        adapted.append(definition.model_copy(update=update))
    return tuple(adapted)


def compact_result(raw):
    """Project a validated host result. Preserve failures and explicit incompleteness."""
    if raw["success"] is False:
        failure = {"success": False, "error": raw["error"]["code"]}
        message = raw["error"].get("message") or ""
        reason = next((code for text, code in REASONS if message.startswith(text)), None)
        if raw.get("capability") in CHANGES and reason is not None:
            failure["reason"] = reason
        return failure
    if raw["success"] is not True or not isinstance(raw["output"], dict):
        raise ValueError("Invalid host receipt")
    out = raw["output"]
    data = {key: out[key] for key in RESULT_FIELDS[raw["capability"]] if out.get(key) is not None}
    if data.get("source_retired"):
        # A later change made this read obsolete. It may have been complete at the time.
        data.pop("source_complete", None)
    for key in ("entries", "matches"):
        if key in data:
            data[key] = [{k: v for k, v in entry.items() if k != "path"} for entry in data[key]]
    body = {"success": True, "untrusted": True, "output": data}
    payload = encode(body)
    blocked = any(marker in payload for marker in CONTROL)
    if not blocked and len(payload.encode()) <= MAX_RESULT:
        return body
    omitted = {"success": True, "output_omitted": "control_sequence" if blocked else "size_limit", "complete": False}
    if raw["capability"] == READ and not blocked:
        omitted["suggested_max_bytes"] = 1024
    return omitted


def content_state(path):
    """The host binds the identity of a file that would be replaced, not its content."""
    try:
        with path.open("rb") as file:
            return file_digest(file, "sha256").digest()
    except FileNotFoundError:
        return None


def replacement_notice(record, exists):
    """Say first whether a file would be replaced. Text from the model comes after this and cannot pass for it."""
    name = Path(record.resource).name
    notice = (f"REPLACES the existing file {name}. Its current content will be lost." if exists
              else f"Creates the new file {name}.")
    label = "New content:\n" if record.capability == WRITE else ""
    return record.model_copy(update={"approval_preview": f"{notice}\n\n{label}{record.approval_preview}"})


def host_event(content, definitions):
    """Reduce one fixed host message to a code. Stop on any other text."""
    names = tuple(d.name for d in definitions if d.name in content)
    for code in ModelProtocolFailureCode:
        for reads in (False, True):
            if content == protocol_feedback(code.value, capabilities=names, processed_reads=reads)["content"]:
                return {"event": "call_rejected", "code": code.value,
                        **({"tools": list(names)} if names else {}),
                        **({"valid_reads_returned": True} if reads else {})}
    if content == REPEATED_FAILURE_GUIDANCE:
        return {"event": "repeated_failure"}
    if content == edit_recovery_feedback():
        return {"event": "fresh_read_required"}
    if content == edit_recovery_feedback(already_present=True):
        return {"event": "edit_text_present"}
    if content.startswith(_REMINDER[0]) and content.endswith(_REMINDER[-1]):
        return {"event": "requested_check_missing", "tools": list(names)}
    raise ProtocolStop("unmapped_event", "Unmapped host event")


def project(messages, definitions, root, *, earlier=None, declined=frozenset()):
    """Replace host text with facts and codes. Never silently discard a system event."""
    if not messages or messages[0].get("role") != "system":
        raise ProtocolStop("unexpected_preamble", "Missing runtime preamble")
    preamble, _, locations = messages[0]["content"].partition("\nHost locations: ")
    try:
        known = preamble == GUIDANCE and isinstance(json.loads(locations), dict)
    except ValueError:
        known = False
    if not known:
        raise ProtocolStop("unexpected_preamble", "Unexpected host preamble")
    if len(messages) < 2 or messages[1]["role"] != "user":
        raise ProtocolStop("invalid_transcript", "Expected the original user request")
    # Validate the complete graph before dropping any old evidence for the context window.
    try:
        native_chat_messages(messages, definitions)
    except (TypeError, ValueError):
        raise ProtocolStop("invalid_transcript", "The host transcript is not a valid tool exchange") from None
    request = max(i for i, m in enumerate(messages) if m["role"] == "user")
    projected, events = [], {}
    results, fresh, edited = 0, False, None
    for index, message in enumerate(messages[1:], 1):
        if message["role"] == "system":
            if index < request:
                raise ProtocolStop("unmapped_event", "Host event before the current request")
            event = host_event(message["content"], definitions)
            if fresh and event["event"] in ("fresh_read_required", "edit_text_present"):
                # The read has arrived. The host repeats its text here until the next edit.
                events.pop(encode({"event": "fresh_read_required"}), None)
                if event["event"] == "fresh_read_required":
                    continue
            draft = projected[-1]["role"] == "assistant" and "capability_calls" not in projected[-1]
            if event["event"] == "requested_check_missing" and draft:
                # The host keeps this reply. As the last message a server could continue it as a prefix.
                projected.pop()
            key = encode(event)
            # The count makes a repeated mistake produce a different request.
            count = events.pop(key, {"count": 0})["count"] + 1
            events[key] = {**event, "after_calls": results, "count": count}
            continue
        if message["role"] == "capability":
            results += 1
            name, result = message["capability"], message["result"]
            if name in (EDIT, WRITE):
                # After a write the model knows the whole content of the target.
                fresh = name == WRITE and result["success"]
                if result["success"]:
                    events = {key: event for key, event in events.items()
                              if event["event"] not in ("fresh_read_required", "edit_text_present")}
            elif name == READ and edited is not None and result["success"]:
                fresh = fresh or same_file(result["output"]["path"], edited)
            compact = compact_result(result)
            if result.get("call_id") in declined and compact.get("error") == "permission_denied":
                compact = {"success": False, "error": DECLINED}
            message = {**message, "result": compact}
        if message.get("capability_calls"):
            message = deepcopy(message)
            for call in message["capability_calls"]:
                if call["capability"] in (EDIT, WRITE):
                    edited = call["arguments"].get("path") or edited
                for field in path_fields(call["capability"]):
                    if field in call["arguments"]:
                        call["arguments"][field] = relative(call["arguments"][field], root)
        if any(marker in encode(message) for marker in CONTROL):
            raise ProtocolStop("reserved_delimiter", "Reserved delimiter in untrusted content")
        projected.append(message)
    facts = {"scope": "workspace", "write": "approval", **(earlier or {})}
    if events:
        facts["events"] = list(events.values())
    return [{"role": "system", "content": encode(facts)}, *projected]


def complete_read(message):
    """Whether a result is a read that arrived in full, so that it can be left out later."""
    if message["role"] != "capability" or message["capability"] not in READ_TOOLS:
        return False
    result = message["result"]
    output = result.get("output")
    if result.get("success") is not True or not output or "output_omitted" in result:
        return False
    if message["capability"] == READ:
        return output.get("source_complete") is True and output.get("has_more") is False
    if message["capability"] == LIST:
        return output.get("has_more") is False and output.get("total_entries") == len(output.get("entries", ()))
    if message["capability"] == SEARCH:
        return (output.get("truncated_by_matches") is False and output.get("truncated_files") == 0
                and output.get("skipped_files") == 0)
    return True


def budgeted(messages, definitions, backend):
    """Drop earlier turns, then whole settled reads. Never split the current exchange."""
    reserve = backend.max_response_tokens + BUDGET_MARGIN
    schemas = backend.count_capability_schema_tokens(definitions)
    facts = json.loads(messages[0]["content"])
    request = max(i for i, m in enumerate(messages) if m["role"] == "user")
    earlier, current = messages[1:request], messages[request:]
    dropped, omitted = 0, []
    while True:
        state = dict(facts)
        if dropped:
            state["earlier_text_omitted"] = facts.get("earlier_text_omitted", 0) + dropped
        if omitted:
            state["earlier_read_receipts_omitted"] = omitted
        candidate = [{"role": "system", "content": encode(state)}, *earlier, *current]
        counting = [{"role": "user", "content": encode(m)} for m in native_chat_messages(candidate, definitions)]
        if backend.count_message_tokens(counting) + schemas + reserve <= backend.context_length:
            return candidate
        if earlier:
            # The oldest turn is one user message, with a reply if it finished.
            end = next((i for i, m in enumerate(earlier) if i and m["role"] == "user"), len(earlier))
            earlier = earlier[end:]
            dropped += 1
            continue
        if len(current) < 4 or not current[1].get("capability_calls"):
            raise ProtocolStop("context_budget", "The current exchange exceeds the context budget")
        end = 2 + len(current[1]["capability_calls"])
        if end >= len(current) or current[end]["role"] != "assistant":
            raise ProtocolStop("context_budget", "The newest receipt cannot be dropped")
        if not all(complete_read(m) for m in current[2:end]):
            raise ProtocolStop("context_budget", "Cannot drop incomplete or protected evidence")
        omitted.extend(m["capability"] for m in current[2:end])
        current = [current[0], *current[end:]]
