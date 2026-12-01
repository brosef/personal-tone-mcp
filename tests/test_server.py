import io
import json
import tempfile
import unittest
from pathlib import Path

from personal_tone_mcp.server import (
    McpServer,
    ToneMemory,
    _read_message,
    _redact,
    _write_message,
    draft_customer_reply,
    validate_reply,
)


class PersonalToneMcpTest(unittest.TestCase):
    def test_missing_profile_returns_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = ToneMemory(Path(tmp)).read_profile()
            self.assertTrue(profile["profile_missing"])
            self.assertEqual(profile["owner"], "miles")

    def test_reads_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "profile.json").write_text(json.dumps({"owner": "miles", "summary": "direct"}))
            self.assertEqual(ToneMemory(root).read_profile()["summary"], "direct")

    def test_record_feedback_redacts_sensitive_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = ToneMemory(Path(tmp))
            result = memory.record_feedback({"summary": "Email a@example.com and https://example.com"})
            self.assertTrue(result["saved"])
            contents = (Path(tmp) / "feedback.jsonl").read_text()
            self.assertIn("[email]", contents)
            self.assertIn("[url]", contents)

    def test_search_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples"
            samples.mkdir()
            samples.joinpath("slack-2026-04.jsonl").write_text(
                json.dumps({"anonymized_excerpt": "Thanks for flagging this", "style_tags": ["warm"]}) + "\n"
            )
            found = ToneMemory(root).search_examples("flagging", 5)
            self.assertEqual(found[0]["anonymized_excerpt"], "Thanks for flagging this")

    def test_draft_customer_reply_uses_facts(self):
        draft = draft_customer_reply(
            {"preferred_phrases": ["Thanks for flagging this"], "reply_guidelines": ["Be direct"]},
            {"customer_context": "Customer cannot sign in", "known_facts": ["Token expired"], "next_step": "Please sign in again"},
        )
        self.assertIn("Token expired", draft["draft"])
        self.assertIn("Next step: Please sign in again", draft["draft"])
        self.assertNotIn("Customer cannot sign in", draft["draft"])

    def test_draft_skips_internal_greetings(self):
        draft = draft_customer_reply({"preferred_phrases": ["yo team", "hey team", "I'm proposing we"]}, {"customer_context": "x"})
        self.assertTrue(draft["draft"].startswith("Thanks for flagging this"))
        draft = draft_customer_reply({"preferred_phrases": ["hey team", "Hey there"]}, {"customer_context": "x"})
        self.assertTrue(draft["draft"].startswith("Hey there"))

    def test_draft_omits_author_instruction_outcome(self):
        draft = draft_customer_reply({}, {"customer_context": "x", "desired_outcome": "Ask them to retry"})
        self.assertNotIn("Ask them", draft["draft"])
        self.assertEqual(draft["author_notes"], "Ask them to retry")
        draft = draft_customer_reply({}, {"customer_context": "x", "desired_outcome": "Please retry the session"})
        self.assertIn("Next step: Please retry the session", draft["draft"])

    def test_validate_reply_flags_internal_and_author_phrasing(self):
        result = validate_reply({"avoid": []}, "yo team — next, ask them to retry for [customer].")
        self.assertFalse(result["matches_profile"])
        self.assertEqual(len(result["issues"]), 3)

    def test_validate_reply_flags_missing_next_step(self):
        result = validate_reply({"avoid": []}, "Thanks for the note. This is confusing.")
        self.assertFalse(result["matches_profile"])
        self.assertTrue(result["issues"])

    def test_mcp_tools_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = McpServer(ToneMemory(Path(tmp)))
            response = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            self.assertEqual(response["result"]["tools"][0]["name"], "get_tone_profile")

    def test_newline_delimited_round_trip(self):
        stdin = io.BytesIO(b'\n{"jsonrpc": "2.0", "id": 1, "method": "initialize"}\n')
        msg, framed = _read_message(stdin)
        self.assertFalse(framed)
        stdout = io.BytesIO()
        _write_message(stdout, {"jsonrpc": "2.0", "id": msg["id"], "result": {}}, framed)
        out = stdout.getvalue()
        self.assertFalse(out.startswith(b"Content-Length"))
        self.assertTrue(out.endswith(b"\n"))
        self.assertEqual(json.loads(out)["id"], 1)

    def test_content_length_round_trip(self):
        body = b'{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}'
        stdin = io.BytesIO(b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        msg, framed = _read_message(stdin)
        self.assertTrue(framed)
        self.assertEqual(msg["id"], 2)
        stdout = io.BytesIO()
        _write_message(stdout, {"jsonrpc": "2.0", "id": 2, "result": {}}, framed)
        self.assertTrue(stdout.getvalue().startswith(b"Content-Length: "))

    def test_redact(self):
        text = _redact("Contact me@example.com with sk-abc123456789999")
        self.assertNotIn("me@example.com", text)
        self.assertIn("[email]", text)


if __name__ == "__main__":
    unittest.main()