"""Dependency-free MCP server for a file-backed personal tone profile."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SERVER_VERSION = "0.1.0"

CUSTOMER_OPENER_FALLBACK = "Thanks for flagging this"
GREETING_RE = re.compile(r"^(thanks|thank you|hey|hi|hello)\b", re.I)
# Profile phrases may be team-addressed; those greetings must not reach customers.
INTERNAL_AUDIENCE_RE = re.compile(r"\b(team|y'?all|folks|guys|everyone)\b", re.I)
AUTHOR_INSTRUCTION_RE = re.compile(
    r"\b(ask|tell|have|get) (them|the customer|the user)\b|\bthe customer\b|\bcustomer (says|said|reports|reported)\b",
    re.I,
)
PLACEHOLDER_RE = re.compile(r"\[[^\]]+\]")
DEFAULT_PROFILE = {
    "version": 1,
    "owner": "miles",
    "summary": "Concise, warm, direct, and ownership-oriented.",
    "traits": {
        "warmth": "high",
        "directness": "medium_high",
        "brevity": "medium_high",
        "empathy": "high",
        "ownership": "high",
    },
    "reply_guidelines": [
        "Acknowledge the issue or goal first.",
        "Use plain language before technical detail.",
        "Prefer concrete next steps over vague reassurance.",
    ],
    "preferred_phrases": ["Thanks for flagging this", "That makes sense", "The short version is"],
    "avoid": ["Overly formal corporate phrasing", "Long caveats before the answer"],
    "examples": [],
}


class ToneMemory:
    def __init__(self, root: Path):
        self.root = root.expanduser().resolve()

    @property
    def profile_path(self) -> Path:
        return self.root / "profile.json"

    @property
    def feedback_path(self) -> Path:
        return self.root / "feedback.jsonl"

    @property
    def samples_dir(self) -> Path:
        return self.root / "samples"

    def read_profile(self) -> dict[str, Any]:
        if not self.profile_path.exists():
            return {**DEFAULT_PROFILE, "profile_missing": True, "profile_path": str(self.profile_path)}
        with self.profile_path.open("r", encoding="utf-8") as f:
            profile = json.load(f)
        if not isinstance(profile, dict):
            raise ValueError("profile.json must contain a JSON object")
        return profile

    def record_feedback(self, feedback: dict[str, Any]) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        record = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "feedback_type": str(feedback.get("feedback_type", "general")),
            "summary": _redact(str(feedback.get("summary", "")))[:1000],
        }
        if feedback.get("safe_example"):
            record["safe_example"] = _redact(str(feedback["safe_example"]))[:1000]
        with self.feedback_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return {"saved": True, "path": str(self.feedback_path), "record": record}

    def search_examples(self, query: str, limit: int) -> list[dict[str, Any]]:
        query_l = query.lower().strip()
        examples: list[dict[str, Any]] = []
        for sample_file in sorted(self.samples_dir.glob("*.jsonl"), reverse=True):
            for line in sample_file.read_text(encoding="utf-8").splitlines():
                try:
                    sample = json.loads(line)
                except json.JSONDecodeError:
                    continue
                haystack = json.dumps(sample, ensure_ascii=False).lower()
                if not query_l or query_l in haystack:
                    examples.append({k: sample.get(k) for k in ("anonymized_excerpt", "style_tags", "traits", "context")})
                    if len(examples) >= limit:
                        return examples
        return examples


def _redact(text: str) -> str:
    text = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", "[email]", text, flags=re.I)
    text = re.sub(r"https?://\S+", "[url]", text)
    text = re.sub(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", "[id]", text, flags=re.I)
    text = re.sub(r"\b(?:sk|xox[baprs])-[-A-Za-z0-9_]{12,}\b", "[secret]", text)
    text = re.sub(r"\b\+?[0-9][0-9 .()\-]{8,}[0-9]\b", "[phone]", text)
    return text.strip()


def _clip_words(text: str, max_words: int) -> str:
    words = text.split()
    return text if len(words) <= max_words else " ".join(words[:max_words]).rstrip(".,") + "…"


def _customer_opener(profile: dict[str, Any]) -> str:
    for phrase in profile.get("preferred_phrases", []):
        if not isinstance(phrase, str):
            continue
        if GREETING_RE.match(phrase) and not INTERNAL_AUDIENCE_RE.search(phrase) and not PLACEHOLDER_RE.search(phrase):
            return phrase
    return CUSTOMER_OPENER_FALLBACK


def draft_customer_reply(profile: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    facts = [_redact(str(f)).strip() for f in args.get("known_facts", []) if str(f).strip()]
    next_step = _redact(str(args.get("next_step", ""))).strip()
    desired = _redact(str(args.get("desired_outcome", ""))).strip()
    max_words = int(args.get("max_words", 180))
    assumptions = ["customer_context is used as background only and is not quoted in the draft."]
    if not next_step and desired:
        if AUTHOR_INSTRUCTION_RE.search(desired):
            assumptions.append("desired_outcome reads as an instruction to the author, so it was left out; pass next_step for customer-facing wording.")
        else:
            next_step = desired
    blocks = [f"{_customer_opener(profile)} — I can see how this would be confusing."]
    if facts:
        blocks.append("Here’s what I know so far:\n" + "\n".join(f"- {fact}" for fact in facts[:5]))
    blocks.append(f"Next step: {next_step}" if next_step else "I’ll take a closer look and follow up with what I find.")
    draft = _clip_words("\n\n".join(blocks), max_words)
    return {
        "draft": draft,
        "assumptions": assumptions,
        "author_notes": desired or None,
        "tone_notes": profile.get("reply_guidelines", [])[:5],
    }


def validate_reply(profile: dict[str, Any], draft: str) -> dict[str, Any]:
    issues: list[str] = []
    low = draft.lower()
    if len(draft.split()) > 220:
        issues.append("Longer than the usual concise tone.")
    if low.count("sorry") + low.count("apolog") > 1:
        issues.append("May over-apologize.")
    if "next" not in low and "follow up" not in low and "i'll" not in low:
        issues.append("Could use a clearer next step or ownership statement.")
    first_line = draft.strip().splitlines()[0] if draft.strip() else ""
    if INTERNAL_AUDIENCE_RE.search(first_line):
        issues.append("Opens with an internal, team-addressed greeting.")
    if AUTHOR_INSTRUCTION_RE.search(draft):
        issues.append("Contains author-facing instructions or refers to the customer in the third person.")
    if PLACEHOLDER_RE.search(draft):
        issues.append("Contains unfilled placeholders or redaction markers.")
    for phrase in profile.get("avoid", []):
        if isinstance(phrase, str) and phrase.lower() in low:
            issues.append(f"Contains avoided phrasing: {phrase}")
    return {"matches_profile": not issues, "issues": issues, "suggested_revision": None if not issues else draft}


TOOLS = [
    {"name": "get_tone_profile", "description": "Return the current personal tone profile.", "inputSchema": {"type": "object", "properties": {"include_examples": {"type": "boolean"}}, "additionalProperties": False}},
    {"name": "search_tone_examples", "description": "Search anonymized stored tone examples.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, "additionalProperties": False}},
    {"name": "draft_customer_reply", "description": "Create a customer reply draft using the tone profile and supplied facts.", "inputSchema": {"type": "object", "properties": {"customer_context": {"type": "string"}, "known_facts": {"type": "array", "items": {"type": "string"}}, "desired_outcome": {"type": "string"}, "next_step": {"type": "string"}, "max_words": {"type": "integer"}}, "required": ["customer_context"], "additionalProperties": False}},
    {"name": "validate_reply_against_tone", "description": "Check a draft against the tone profile.", "inputSchema": {"type": "object", "properties": {"draft": {"type": "string"}}, "required": ["draft"], "additionalProperties": False}},
    {"name": "record_tone_feedback", "description": "Append safe, redacted tone feedback for future profile updates.", "inputSchema": {"type": "object", "properties": {"feedback_type": {"type": "string"}, "summary": {"type": "string"}, "safe_example": {"type": "string"}}, "required": ["summary"], "additionalProperties": False}},
]


class McpServer:
    def __init__(self, memory: ToneMemory):
        self.memory = memory

    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        if method == "notifications/initialized":
            return None
        try:
            result = self._dispatch(method, msg.get("params") or {})
            return {"jsonrpc": "2.0", "id": msg.get("id"), "result": result}
        except Exception as exc:  # noqa: BLE001 - JSON-RPC should report errors.
            return {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": str(exc)}}

    def _dispatch(self, method: str, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}}, "serverInfo": {"name": "personal-tone-mcp", "version": SERVER_VERSION}}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            payload = self.call_tool(name, args)
            return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]}
        raise ValueError(f"Unsupported method: {method}")

    def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        profile = self.memory.read_profile()
        if name == "get_tone_profile":
            if not args.get("include_examples", True):
                profile = {k: v for k, v in profile.items() if k != "examples"}
            return profile
        if name == "search_tone_examples":
            return {"examples": self.memory.search_examples(str(args.get("query", "")), int(args.get("limit", 5)))}
        if name == "draft_customer_reply":
            return draft_customer_reply(profile, args)
        if name == "validate_reply_against_tone":
            return validate_reply(profile, str(args["draft"]))
        if name == "record_tone_feedback":
            return self.memory.record_feedback(args)
        raise ValueError(f"Unknown tool: {name}")


def _read_message(stdin: Any) -> tuple[dict[str, Any], bool] | None:
    """Return (message, framed); framed is True for Content-Length input."""
    while True:
        header = stdin.readline()
        if not header:
            return None
        if header.strip():
            break
    if header.lstrip().startswith(b"{"):
        return json.loads(header), False
    if not header.lower().startswith(b"content-length:"):
        raise ValueError(f"Unexpected MCP header: {header!r}")
    length = int(header.split(b":", 1)[1].strip())
    while stdin.readline().strip():
        pass
    return json.loads(stdin.read(length)), True


def _write_message(stdout: Any, msg: dict[str, Any], framed: bool = False) -> None:
    # MCP stdio is newline-delimited JSON; Content-Length is kept for legacy clients.
    body = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    if framed:
        stdout.write(b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body)
    else:
        stdout.write(body + b"\n")
    stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Personal Tone MCP server")
    parser.add_argument("--tone-memory-dir", default=os.environ.get("PERSONAL_TONE_MEMORY_DIR", "~/tone-memory"))
    args = parser.parse_args(argv)
    server = McpServer(ToneMemory(Path(args.tone_memory_dir)))
    while True:
        incoming = _read_message(sys.stdin.buffer)
        if incoming is None:
            return 0
        msg, framed = incoming
        response = server.handle(msg)
        if response is not None and msg.get("id") is not None:
            _write_message(sys.stdout.buffer, response, framed)


if __name__ == "__main__":
    raise SystemExit(main())