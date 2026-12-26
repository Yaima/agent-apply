"""LLM helpers degrade gracefully with no API key, and JSON parsing fails closed."""
import json, os, tempfile, unittest
from types import SimpleNamespace
from unittest import mock
from agent import llm


class TestParseJson(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(llm._parse_json('{"a": 1}', None), {"a": 1})

    def test_fenced(self):
        self.assertEqual(llm._parse_json('```json\n{"a": 1}\n```', None), {"a": 1})

    def test_unparseable_returns_default(self):
        self.assertIsNone(llm._parse_json("not json at all", None))


class TestNoKeyFallback(unittest.TestCase):
    def setUp(self):
        llm._brief = None  # clear module cache
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("ANTHROPIC_API_KEY", None)

    def tearDown(self):
        self.env.stop()
        llm._brief = None

    def test_available_false(self):
        self.assertFalse(llm.available())

    def test_rank_roles_keeps_all_without_key(self):
        # without a key, ranking is a no-op (caller uses the keyword filter instead)
        items = [("UX Designer", "SF"), ("Truck Driver", "TX")]
        self.assertEqual(llm.rank_roles(items, "brief"), [(True, ""), (True, "")])

    def test_candidate_brief_falls_back_to_profile_text(self):
        brief = llm.candidate_brief({"search": {"roles": ["designer"]}, "candidate": {}})
        self.assertIsInstance(brief, str)
        self.assertIn("designer", brief)


class TestLoadEnv(unittest.TestCase):
    def load(self, shell):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, shell):
            if not shell: os.environ.pop("ANTHROPIC_API_KEY", None)
            path = os.path.join(d, ".env")
            with open(path, "w") as f: f.write("ANTHROPIC_API_KEY=from-file\n")
            llm.load_env(path)
            return os.environ.get("ANTHROPIC_API_KEY")

    def test_reads_key_from_file(self):
        self.assertEqual(self.load({}), "from-file")

    def test_shell_value_wins(self):
        self.assertEqual(self.load({"ANTHROPIC_API_KEY": "from-shell"}), "from-shell")


class TestWhatIsSent(unittest.TestCase):
    def test_portfolio_password_is_never_sent(self):
        sent = []

        def create(**kw):
            sent.append(json.dumps(kw, default=str))
            return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"answer": "x", "confidence": 1}')])
        client = SimpleNamespace(messages=SimpleNamespace(create=create))
        profile = {"candidate": {"first_name": "Sam", "portfolio_password": "hunter2", "resume_path": "resume/sam.pdf"}}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}), mock.patch.object(llm, "_client", client), \
                mock.patch.object(llm, "_brief", None):
            llm.answer_question("Why us?", "textarea", [], profile, {})
            llm.candidate_brief(profile)
        self.assertEqual(len(sent), 2)
        for body in sent:
            self.assertIn("Sam", body)
            self.assertNotIn("hunter2", body)
            self.assertNotIn("sam.pdf", body)


if __name__ == "__main__":
    unittest.main()
