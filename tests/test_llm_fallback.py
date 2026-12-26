"""LLM helpers degrade gracefully with no API key, and unusable replies are never answers."""
import json, os, tempfile, unittest
from types import SimpleNamespace
from unittest import mock
from agent import llm


def client(text, stop="end_turn", sent=None):
    """Stands in for the Anthropic client; `sent` collects the requests."""
    def create(**kw):
        if sent is not None: sent.append(kw)
        usage = SimpleNamespace(input_tokens=1000, output_tokens=100)
        return SimpleNamespace(content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)], stop_reason=stop, usage=usage)
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))


class WithClaude(unittest.TestCase):
    def use(self, *a, **kw):
        for p in (mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}), mock.patch.object(llm, "_client", client(*a, **kw)),
                  mock.patch.object(llm, "_brief", None), mock.patch.dict(llm.spent, {"calls": 0, "usd": 0.0})):
            p.start(); self.addCleanup(p.stop)


class TestReplies(WithClaude):
    def test_answer(self):
        self.use('{"answer": "Yes", "quotes": ["prior_employers: - Acme  Corp"], "confidence": 0.95, "reason": "r"}')
        self.assertEqual(llm.answer_question("Worked at Acme?", "select", [("Yes", 1)], {"work": {"prior_employers": ["Acme Corp"]}}, {})["answer"], "Yes")
        self.assertEqual(llm.cost_note(), "Claude: 1 request, about $0.01")

    def test_answer_without_a_real_quote_is_dropped(self):
        profile = {"work": {"background_summary": "Designs billing tools"}}
        for quotes in ([], ["ten years at NASA"], ["billing"]):
            self.use(json.dumps({"answer": "Yes", "quotes": quotes, "confidence": 1, "reason": "r"}))
            self.assertIsNone(llm.answer_question("Q?", "text", [], profile, {})["answer"], quotes)

    def test_resume_text_can_back_an_answer(self):
        self.use(json.dumps({"answer": "Yes", "quotes": ["Led the “Atlas” redesign", "made up words"], "confidence": 1, "reason": "r"}))
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f, mock.patch.object(llm, "_pdf_text", return_value='Work\nLed the "Atlas"\nredesign'):
            r = llm.answer_question("Q?", "text", [], {"candidate": {"resume_path": f.name}}, {})
        self.assertEqual((r["answer"], r["quotes"]), ("Yes", ["Led the “Atlas” redesign"]))

    def test_draft_needs_something_about_the_candidate(self):
        profile = {"work": {"background_summary": "Designs billing tools"}}
        job = {"company": "Acme"}
        self.use(json.dumps({"draft": "I design billing tools.", "about_you": ["Designs billing tools"], "about_job": ["our billing team", "not there"]}))
        self.assertEqual(llm.draft_answer("Why us?", profile, job, "Join our billing team"),
                         {"draft": "I design billing tools.", "quotes": ["Designs billing tools", "our billing team"]})
        self.use(json.dumps({"draft": "I love billing.", "about_you": [], "about_job": ["our billing team"]}))
        self.assertIsNone(llm.draft_answer("Why us?", profile, job, "Join our billing team")["draft"])

    def test_refused_cut_off_or_mismatched_reply_is_not_an_answer(self):
        for stop in ("refusal", "max_tokens", "schema_enforcement_failed"):
            self.use('{"answer": "Yes", "confidence": 0.95, "reason": "r"}', stop)
            self.assertEqual(llm.answer_question("Q?", "text", [], {}, {}), {"answer": None, "confidence": 0.0, "reason": f"no usable reply from Claude ({stop})"})

    def test_ranking(self):
        self.use('{"keep": [{"index": 1, "reason": "fits"}]}')
        self.assertEqual(llm.rank_roles([("A", ""), ("B", "")], "brief"), [(False, ""), (True, "fits")])

    def test_ranking_keeps_none_when_the_reply_is_unusable(self):
        self.use("", "refusal")
        self.assertEqual(llm.rank_roles([("A", "")], "brief"), [(False, "")])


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


class TestWhatIsSent(WithClaude):
    def test_portfolio_password_is_never_sent(self):
        sent = []
        self.use('{"answer": "x", "quotes": [], "confidence": 1, "reason": ""}', sent=sent)
        profile = {"candidate": {"first_name": "Sam", "portfolio_password": "hunter2", "resume_path": "resume/sam.pdf"}}
        llm.answer_question("Why us?", "textarea", [], profile, {})
        llm.candidate_brief(profile)
        self.assertEqual(len(sent), 2)
        for body in map(json.dumps, sent):
            self.assertIn("Sam", body)
            self.assertNotIn("hunter2", body)
            self.assertNotIn("sam.pdf", body)


if __name__ == "__main__":
    unittest.main()
