"""Greenhouse's published form definition: finding it, reading it, tying it to page fields."""
import unittest
import httpx
from agent import greenhouse as gh
from agent.forms.common import Field, checkbox_group, map_field

YES_NO = [{"label": "Yes", "value": 1}, {"label": "No", "value": 0}]
JOB = {   # same shape as the public API's answer
    "questions": [
        {"label": "First Name", "required": True, "fields": [{"name": "first_name", "type": "input_text"}]},
        {"label": "Resume/CV", "required": True, "fields": [{"name": "resume", "type": "input_file"},
                                                           {"name": "resume_text", "type": "textarea"}]},
        {"label": "Cover Letter", "required": False, "fields": [{"name": "cover_letter", "type": "input_file"},
                                                               {"name": "cover_letter_text", "type": "textarea"}]},
        {"label": "Have you worked here before?", "required": True,
         "fields": [{"name": "question_11", "type": "multi_value_single_select", "values": YES_NO}]},
        {"label": "Which tools do you use?", "required": True,
         "fields": [{"name": "question_12[]", "type": "multi_value_multi_select",
                     "values": [{"label": "Figma", "value": 1}, {"label": "Sketch", "value": 2}]}]}],
    "location_questions": [{"label": "Latitude", "required": True, "fields": [{"name": "latitude", "type": "input_hidden"}]},
                           {"label": "Location", "required": True, "fields": [{"name": "location", "type": "input_text"}]}],
    "compliance": [{"type": "eeoc", "questions": [
        {"label": "VeteranStatus", "required": False, "fields": [{"name": "veteran_status", "type": "multi_value_single_select",
         "values": [{"label": "I am not a protected veteran", "value": "1"}, {"label": "I don't wish to answer", "value": "3"}]}]}]}],
    "demographic_questions": {"questions": [{"id": 77, "label": "Gender identity", "required": False,
        "type": "multi_value_multi_select", "answer_options": [{"id": 1, "label": "Man"}, {"id": 2, "label": "Woman"}]}]},
}


def fld(kind, label="", dom_id="", name="", required=False):
    return Field(None, kind, label, required, name=name, dom_id=dom_id)


class TestPosting(unittest.TestCase):
    def test_addresses(self):
        for urls, html, want in (
            (["https://job-boards.greenhouse.io/acme/jobs/123"], "", ("acme", "123")),
            (["https://boards.greenhouse.io/embed/job_app?for=acme&token=123"], "", ("acme", "123")),
            (["https://boards.greenhouse.io/embed/job_app?for=acme", "https://acme.com/jobs?gh_jid=123"], "", ("acme", "123")),
            (["https://acme.com/jobs?gh_jid=123"], '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme">', ("acme", "123")),
            (["https://acme.com/jobs?gh_jid=123"], "", None),
            (["https://acme.com/jobs/123"], '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme">', None),
            (["https://notgreenhouse.io/acme/jobs/123"], "", None),
        ):
            self.assertEqual(gh.posting(urls, html), want, urls)


class TestParse(unittest.TestCase):
    def test_reads_every_block(self):
        qs = {q.name: q for q in gh.parse(JOB)}
        self.assertNotIn("latitude", qs)
        self.assertEqual((qs["resume"].required, qs["resume_text"].required, qs["cover_letter"].required), (True, False, False))
        self.assertEqual(qs["question_11"].options, ["Yes", "No"])
        self.assertTrue(qs["question_12"].multi)
        self.assertEqual(qs["77"].options, ["Man", "Woman"])

    def test_empty_blocks(self):
        self.assertEqual(gh.parse({"questions": None, "compliance": None, "demographic_questions": None}), [])


class TestFetch(unittest.IsolatedAsyncioTestCase):
    async def ask(self, answer):
        self.asked = []

        def serve(request):
            self.asked.append(str(request.url))
            if isinstance(answer, Exception): raise answer
            return answer
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as c:
            return await gh.fetch_form(["https://boards.greenhouse.io/acme/jobs/123"], client=c)

    async def test_reads_the_posting(self):
        questions, location, text = await self.ask(httpx.Response(200, json={**JOB, "location": {"name": "Berlin, Germany"}, "content": "&lt;p&gt;R&amp;amp;D &lt;b&gt;team&lt;/b&gt;&lt;/p&gt;"}))
        self.assertEqual((len(questions), location, text), (10, "Berlin, Germany", "R&D team"))
        self.assertEqual(self.asked, ["https://boards-api.greenhouse.io/v1/boards/acme/jobs/123?questions=true"])

    async def test_any_failure_means_no_definition(self):
        for answer in (httpx.Response(404), httpx.Response(200, text="<html>"), httpx.Response(200, json=[]), httpx.ConnectError("offline")):
            self.assertEqual(await self.ask(answer), ([], "", ""))


class TestAttach(unittest.TestCase):
    def attach(self, *fields):
        return gh.attach(fields, gh.parse(JOB), checkbox_group)

    def test_by_name_then_by_label(self):
        a, b, c = fld("text", "Select...", dom_id="question_11"), fld("text", "Location *"), fld("text", "x", name="job_application[first_name]")
        self.attach(a, b, c)
        self.assertEqual((a.key, b.key, c.key), ("question_11", "location", "first_name"))
        self.assertEqual((a.ask, a.required, [t for t, _ in a.options]), ("Have you worked here before?", True, ["Yes", "No"]))

    def test_repeated_label_is_not_tied(self):
        a, b = fld("text", "Location"), fld("text", "Location")
        self.attach(a, b)
        self.assertEqual((a.key, b.key), ("", ""))

    def test_optional_upload(self):
        f = fld("file", "Cover Letter", dom_id="cover_letter", required=True)
        self.attach(f)
        self.assertFalse(f.required)

    def test_checkboxes_become_one_question(self):
        fields, missing = self.attach(fld("checkbox", "Figma"), fld("checkbox", "Sketch"), fld("checkbox", "Subscribe"))
        self.assertEqual([(f.kind, f.ask, f.required) for f in fields],
                         [("checkbox-group", "Which tools do you use?", True), ("checkbox", "Subscribe", False)])
        self.assertNotIn("Which tools do you use?", missing)

    def test_unrelated_checkboxes_are_left_alone(self):
        fields, missing = self.attach(fld("checkbox", "Figma"))
        self.assertEqual(fields[0].kind, "checkbox")
        self.assertIn("Which tools do you use?", missing)

    def test_missing_lists_only_required_questions(self):
        _, missing = self.attach(fld("text", "First Name"), fld("text", "Location (City)"))
        self.assertEqual(missing, ["Resume/CV", "Have you worked here before?", "Which tools do you use?"])

    def test_standard_question_does_not_depend_on_its_label(self):
        f = fld("text", "VeteranStatus", dom_id="veteran_status")
        self.attach(f)
        self.assertEqual(map_field(f, {"eeoc": {"veteran_status": "not a veteran"}}), ("not a veteran", "sensitive"))
        self.assertEqual(map_field(f, {}), ("I don't wish to answer", "decline"))


if __name__ == "__main__":
    unittest.main()
