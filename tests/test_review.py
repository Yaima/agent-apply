"""The review sheet lists what needs the person first, then every answer with its source."""
import unittest
from agent.review import page


class TestReviewSheet(unittest.TestCase):
    def test_sheet(self):
        html = page([{"company": "A & B", "role": "Designer", "url": "javascript:alert(1)", "status": "dry run", "answers": [
            {"question": "Email", "answer": "sam@example.com", "source": "profile"},
            {"question": "Team size?", "answer": "<b>8</b>", "source": "llm", "quotes": ["led 8 people"]},
            {"question": "Why us?", "answer": "needs human: rewrite", "source": "you",
             "draft": "I design tools", "quotes": ["designs tools"]}]}])
        self.assertIn("A &amp; B", html)
        self.assertIn("&lt;b&gt;8&lt;/b&gt;", html)
        self.assertNotIn("javascript:", html)
        order = [html.index(t) for t in ("Why us?", "I design tools", "company: A &amp; B", "Team size?", "led 8 people", "sam@example.com")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
