"""map_field: the safety-critical invariant — sensitive data is NEVER guessed, and a
missing required résumé routes to a human instead of submitting without one."""
import os, tempfile, unittest
from agent.forms.common import Field, map_field, get


def mk(kind, label, required=True, options=None):
    return Field(handle=None, kind=kind, label=label, required=required, options=options or [])


class TestGet(unittest.TestCase):
    def test_dotted_path(self):
        p = {"candidate": {"email": "a@b.com"}}
        self.assertEqual(get(p, "candidate.email"), "a@b.com")
        self.assertIsNone(get(p, "candidate.missing"))
        self.assertIsNone(get(p, "nope.deep.path"))


class TestMapField(unittest.TestCase):
    def setUp(self):
        self.resume = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        self.resume.write(b"%PDF-1.4 fake"); self.resume.close()
        self.profile = {
            "candidate": {"first_name": "Sam", "email": "sam@example.com",
                          "resume_path": self.resume.name},
            "work": {"work_authorization": True, "salary_expectation": None},
            "eeoc": {"gender": "Male", "disability_status": None},
            "answers": {"custom": [{"match": r"why .*join", "answer": "Because mission"}]},
        }

    def tearDown(self):
        os.unlink(self.resume.name)

    def test_profile_field(self):
        self.assertEqual(map_field(mk("text", "First Name"), self.profile), ("Sam", "profile"))

    def test_sensitive_present(self):
        self.assertEqual(map_field(mk("text", "Gender"), self.profile), ("Male", "sensitive"))

    def test_sensitive_bool_becomes_yes(self):
        v, s = map_field(mk("text", "Are you authorized to work?"), self.profile, {"location": "Austin, TX"})
        self.assertEqual((v, s), ("Yes", "sensitive"))

    def test_sensitive_missing_no_option_is_never_guessed(self):
        # salary has no profile value and no decline option -> routes to human, not guessed
        self.assertEqual(map_field(mk("text", "Salary expectation"), self.profile),
                         (None, "sensitive-missing"))

    def test_sensitive_missing_picks_decline_option(self):
        f = mk("select", "Disability status", options=[("Yes", 0), ("No", 1),
                                                        ("I don't wish to answer", 2)])
        v, s = map_field(f, self.profile)
        self.assertEqual(s, "decline")
        self.assertIn("wish", v.lower())

    def test_resume_file_present(self):
        v, s = map_field(mk("file", "Resume/CV"), self.profile)
        self.assertEqual((v, s), (self.resume.name, "profile"))

    def test_resume_file_missing_routes_to_human(self):
        self.profile["candidate"]["resume_path"] = "resume/does_not_exist.pdf"
        self.assertEqual(map_field(mk("file", "Resume"), self.profile), (None, "file-missing"))

    def test_custom_answer(self):
        v, s = map_field(mk("textarea", "Why do you want to join us?"), self.profile)
        self.assertEqual((v, s), ("Because mission", "custom"))

    def test_answer_saved_for_one_company(self):
        self.profile["answers"]["custom"].append({"company": "Figma", "match": "join", "answer": "I use it daily"})
        f = mk("textarea", "Why do you want to join us?")
        self.assertEqual(map_field(f, self.profile, {"company": "figma"})[0], "I use it daily")
        self.assertEqual(map_field(f, self.profile, {"company": "Acme"})[0], "Because mission")

    def test_words_inside_other_words_do_not_match(self):
        self.profile["eeoc"].update(hispanic_latino="No", race_ethnicity="Asian")
        self.profile["candidate"]["location"] = "Austin, TX"
        for label in ("Describe your experience with platinum-tier accounts", "How do you embrace feedback?",
                      "Tell us about your capacity planning experience", "GitHub URL"):
            self.assertEqual(map_field(mk("text", label), self.profile), (None, None), label)

    def test_common_labels_still_map(self):
        self.profile["candidate"].update(phone="555", location="Austin, TX", website="https://s.example")
        self.profile["work"].update(current_title="Designer", how_heard=["Company Website"], notice_period="soon")
        for label, want in (("Phone *", "555"), ("Location (City) *", "Austin, TX"), ("Portfolio URL", "https://s.example"),
                            ("What city do you live in?", "Austin, TX"), ("Current title", "Designer"),
                            ("Where are you currently based?", "Austin, TX"), ("When are you available to start?", "soon"),
                            ("How did you hear about Acme?", ["Company Website"])):
            self.assertEqual(map_field(mk("text", label), self.profile), (want, "profile"), label)

    def test_portfolio_and_password_in_one_box(self):
        self.profile["candidate"].update(website="https://s.example", portfolio_password="pw")
        self.assertEqual(map_field(mk("text", "Portfolio + Password *"), self.profile), ("https://s.example (password: pw)", "profile"))
        self.assertEqual(map_field(mk("text", "Website/Portfolio (Please include password when applicable)"), self.profile),
                         ("https://s.example (password: pw)", "profile"))
        self.assertEqual(map_field(mk("text", "Portfolio password"), {"candidate": {"portfolio_password": "pw"}}), ("pw", "profile"))

    def test_word_terms_does_not_turn_sponsorship_into_consent(self):
        self.profile["work"]["requires_sponsorship"] = False
        f = mk("select", "Do you require visa sponsorship under the terms of this role?", options=[("Yes", 1), ("No", 0)])
        self.assertEqual(map_field(f, self.profile, {"location": "Remote - US"}), ("No", "sensitive"))

    def test_consent_that_mentions_a_sensitive_topic_goes_to_human(self):
        self.profile["work"]["requires_sponsorship"] = False
        f = mk("select", "I acknowledge this role does not offer visa sponsorship", options=[("Yes", 1), ("No", 0)])
        self.assertEqual(map_field(f, self.profile), (None, "sensitive-missing"))

    # --- work authorization is per country ---
    def work(self, label, location="", **work):
        self.profile["work"].update(requires_sponsorship=False, **work)
        return map_field(mk("select", label, options=[("Yes", 1), ("No", 0)]), self.profile, {"location": location})

    def test_us_answers_are_not_used_for_other_countries(self):
        for label, location in (("Do you require visa sponsorship to work at Acme in the UK?", "San Francisco, CA"),
                                ("Do you now require immigration sponsorship to work for Acme in Canada?", "Remote Canada"),
                                ("Are you authorized to work in the country for which you applied?", "Tel Aviv, Israel"),
                                ("Are you authorized to work in the US or Canada?", "Remote US"),
                                ("Will you require visa sponsorship for employment?", "Denver, CO; Toronto, ON"),
                                ("Will you require visa sponsorship for employment?", "Denver, CO; Somewhere"),
                                ("Will you require visa sponsorship for employment?", "")):
            self.assertEqual(self.work(label, location), (None, "sensitive-missing"), label)

    def test_us_answers_are_used_for_us_jobs(self):
        self.assertEqual(self.work("Do you require sponsorship to work in the U.S.?", "Toronto, ON"), ("No", "sensitive"))
        self.assertEqual(self.work("Are you authorized to work in the country of hire?", "San Mateo, CA"), ("Yes", "sensitive"))

    def test_answers_stored_for_another_country(self):
        other = {"UK": {"work_authorization": False, "requires_sponsorship": True}}
        self.assertEqual(self.work("Do you require visa sponsorship?", "London, England", other_countries=other), ("Yes", "sensitive"))
        self.assertEqual(self.work("Do you require visa sponsorship?", "Dublin, Ireland", other_countries=other), (None, "sensitive-missing"))

    def test_custom_answer_must_name_the_other_country(self):
        self.profile["answers"]["custom"] = [{"match": "sponsorship", "answer": "No"}, {"match": "sponsorship.*canada", "answer": "Yes"}]
        self.assertEqual(self.work("Do you require sponsorship in Canada?"), ("Yes", "profile"))
        self.assertEqual(self.work("Do you require sponsorship in the UK?"), (None, "sensitive-missing"))

    def test_citizenship_is_never_guessed(self):
        self.assertEqual(map_field(mk("text", "Are you a citizen of any of these countries?"), self.profile), (None, "sensitive-missing"))

    def test_consent_is_left_to_the_person(self):
        for kind, label in (("checkbox", "I consent to Acme processing my responses to the demographic survey"),
                            ("select", "Please review and acknowledge the Candidate Arbitration Agreement")):
            f = mk(kind, label, options=[("I agree", 1)] if kind == "select" else None)
            self.assertEqual(map_field(f, self.profile), (None, "consent-missing"), label)
        self.assertEqual(map_field(mk("checkbox", "I certify this is accurate"), self.profile), ("Yes", "profile"))

    def test_other_uploads_do_not_get_the_resume(self):
        self.assertEqual(map_field(mk("file", "Transcript"), self.profile), (None, "file-missing"))
        self.assertEqual(map_field(mk("file", "Cover letter"), self.profile), (None, "file-missing"))


if __name__ == "__main__":
    unittest.main()
