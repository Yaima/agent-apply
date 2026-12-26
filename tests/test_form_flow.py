"""The real fill/submit flow, run in Chromium against local test pages. No network."""
import copy, os, tempfile, unittest
from unittest import mock
from playwright.async_api import async_playwright
from agent.forms import apply as flow
from agent.greenhouse import Question

SUBMIT = "<button type=submit>Submit application</button>"
DONE = "document.body.innerHTML = '<h1>Application submitted</h1>'"


def select(label, *options, required=True):
    opts = "".join(f"<option>{o}</option>" for o in options)
    return (f"<div><label for=q>{label}</label><select id=q {'required' if required else ''}>"
            f"<option value=''>Select...</option>{opts}</select></div>")


def combobox(label, *options):
    opts = "".join(f"<li role=option onclick=\"q.value=this.innerText;lb.style.display='none'\">{o}</li>" for o in options)
    return (f"<div><label for=q>{label}</label><input id=q role=combobox aria-controls=lb required autocomplete=off "
            f"onclick=\"lb.style.display='block'\"><ul id=lb role=listbox style='display:none'>{opts}</ul></div>")


class TestFormFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        env = mock.patch.dict(os.environ); env.start(); self.addCleanup(env.stop)
        os.environ.pop("ANTHROPIC_API_KEY", None)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        resume = os.path.join(self.dir.name, "resume.pdf")
        with open(resume, "wb") as f: f.write(b"%PDF-1.4 fake")
        self.profile = {
            "candidate": {"email": "sam@example.com", "resume_path": resume, "cover_letter_path": None,
                          "website": "https://sam.example"},
            "work": {}, "eeoc": {}, "answers": {"custom": []}, "policy": {"min_confidence": 0.9}}
        pw = await async_playwright().start()
        self.addAsyncCleanup(pw.stop)
        try:
            browser = await pw.chromium.launch()
        except Exception as e:
            if "Executable doesn't exist" in str(e): self.skipTest("Chromium not installed")
            raise
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page()
        self.page.set_default_timeout(4000)
        # the flow waits seconds for real sites to render; these pages are static
        wait = self.page.wait_for_timeout
        self.page.wait_for_timeout = lambda ms: wait(min(ms, 50))

    async def fill(self, extra="", *, live=False, review=None, on_submit=DONE, after="", profile=None, ats="greenhouse", pause=None, questions=None, location="Austin, TX", answers=None):
        prof = copy.deepcopy(self.profile)
        for path, v in (profile or {}).items():
            section, key = path.split("."); prof[section][key] = v
        html = (f"<html><head><title>Job</title></head><body><form onsubmit=\"event.preventDefault();window.sent=1;{on_submit}\">"
                "<div><label for=e>Email *</label><input id=e type=email required></div>"
                f"<div><label for=r>Resume *</label><input type=file id=r></div>{extra}{SUBMIT}</form>{after}</body></html>")

        async def serve(route): await route.fulfill(body=html, content_type="text/html")
        await self.page.route("**/*", serve)
        self.todo = []

        async def reviewer(page, todo):
            self.todo.append(list(todo))
            return await review(page, todo) if review else "submit"
        async def get_form(urls, html): return questions, location, ""
        return await flow.run(self.page, "https://jobs.test/1", ats, prof, {"company": "T", "role": "R", "location": location},
                              os.path.join(self.dir.name, "s.png"), live=live, confirm_timeout=1500,
                              review_pause=reviewer if live else None, pause_for_human=pause,
                              get_form=get_form if questions else None, answers=answers)

    async def value(self, css="#q"):
        return await self.page.locator(css).input_value()

    # --- answers match exactly, or stop ---
    async def test_selects_male_not_female(self):
        r = await self.fill(select("Gender *", "Female", "Male"), profile={"eeoc.gender": "Male"})
        self.assertEqual((r["status"], await self.value()), ("dry-run-ok", "Male"))

    async def test_selects_no_not_not_sure(self):
        r = await self.fill(select("Will you need sponsorship? *", "Not sure / unknown", "Yes", "No"),
                            profile={"work.requires_sponsorship": False})
        self.assertEqual((r["status"], await self.value()), ("dry-run-ok", "No"))

    async def test_combobox_picks_the_stored_answer(self):
        r = await self.fill(combobox("Race / ethnicity *", "White", "Asian"), profile={"eeoc.race_ethnicity": "Asian"})
        self.assertEqual((r["status"], await self.value()), ("dry-run-ok", "Asian"))

    async def test_combobox_without_the_answer_is_left_blank(self):
        r = await self.fill(combobox("Race / ethnicity *", "Black or African American", "White"),
                            profile={"eeoc.race_ethnicity": "Asian"})
        self.assertEqual((r["reason"], await self.value()), ("required-fields-unresolved", ""))

    async def test_combobox_declines_when_no_answer_is_stored(self):
        r = await self.fill(combobox("Disability status *", "No, I don't have a disability", "I do not want to answer"))
        self.assertEqual((r["status"], await self.value()), ("dry-run-ok", "I do not want to answer"))

    async def test_repeated_required_label_is_reported(self):
        two = "".join(f"<fieldset><label for={i}>Company website *</label><input id={i} required></fieldset>" for i in ("d1", "d2"))
        r = await self.fill(two)
        self.assertEqual(r["reason"], "required-fields-unresolved")
        self.assertEqual([label for label, _ in r["unmapped"]], ["Company website *"])

    async def test_hidden_validation_input_is_not_a_field(self):
        shadow = "<input required aria-hidden=true tabindex=-1 style='opacity:0'>"
        r = await self.fill(combobox("Gender *", "Male", "Female").replace("</div>", shadow + "</div>"),
                            profile={"eeoc.gender": "Male"})
        self.assertEqual(r["status"], "dry-run-ok")

    # --- with the form definition Greenhouse publishes ---
    async def test_definition_names_an_unlabelled_combobox(self):
        q = Question("question_1", "Do you need visa sponsorship?", "multi_value_single_select", True, ["Yes", "No"])
        html = combobox("Select...", "Yes", "No").replace("id=q ", "id=q name=question_1 ")
        r = await self.fill(html, questions=[q], profile={"work.requires_sponsorship": False})
        self.assertEqual((r["status"], r["form_definition"], await self.value()), ("dry-run-ok", True, "No"))

    async def test_definition_rules_out_a_missing_option_before_typing(self):
        q = Question("race", "Race", "multi_value_single_select", True, ["White", "Two or More Races"])
        html = combobox("Race", "White", "Two or More Races").replace("id=q ", "id=q name=race ")
        r = await self.fill(html, questions=[q], profile={"eeoc.race_ethnicity": "Asian"})
        self.assertEqual((r["reason"], await self.value()), ("required-fields-unresolved", ""))

    async def test_question_revealed_by_an_answer_is_filled(self):
        hispanic = select("Are you Hispanic/Latino? *", "Yes", "No").replace("<select id=q", "<select id=q onchange='show()'")
        reveal = ("<div id=more></div><script>function show() { more.innerHTML = '<label for=race>Race *</label>"
                  "<select id=race required><option value=>Select</option><option>White</option><option>Asian</option></select>' }</script>")
        q = Question("race", "Race", "multi_value_single_select", True, ["White", "Asian"])
        r = await self.fill(hispanic + reveal, questions=[q], profile={"eeoc.hispanic_latino": "No", "eeoc.race_ethnicity": "Asian"})
        self.assertEqual((r["status"], r["not_found_on_page"], await self.value("#race")), ("dry-run-ok", [], "Asian"))

    async def test_required_checkbox_question_is_no_longer_skipped(self):
        boxes = "".join(f"<label><input type=checkbox name='question_2[]' value={i}>{t}</label>" for i, t in enumerate(("Website", "Friend")))
        q = Question("question_2", "How did you hear about us?", "multi_value_multi_select", True, ["Website", "Friend"])
        r = await self.fill(boxes, questions=[q])
        self.assertEqual([label for label, _ in r["unmapped"]], ["How did you hear about us?"])
        r = await self.fill(boxes, questions=[q], profile={"work.how_heard": ["Friend"]})
        self.assertEqual(r["status"], "dry-run-ok")
        self.assertEqual(await self.page.evaluate("[...document.querySelectorAll('[type=checkbox]')].map(b => b.checked)"), [False, True])

    async def test_required_question_missing_from_the_page_is_shown_to_the_person(self):
        q = Question("question_3", "Best color?", "input_text", True)
        r = await self.fill(live=True, questions=[q])
        self.assertEqual(self.todo, [["Best color? (required, but not found on the page)"]])
        self.assertEqual(r["status"], "submitted")

    # --- finding the form from a company career page ---
    async def visit(self, landing, form_at, role="R"):
        form = f"<form><label for=e>Email *</label><input id=e type=email><label for=r>Resume *</label><input type=file id=r>{SUBMIT}</form>"

        async def serve(route):
            url = route.request.url
            await route.fulfill(body=form if form_at in url else landing if "careers.test" in url else "", content_type="text/html")
        await self.page.context.route("**/*", serve)
        return await flow.run(self.page, "https://careers.test/x?gh_jid=123456", "greenhouse", self.profile,
                              {"company": "T", "role": role, "url": "https://careers.test/x"},
                              os.path.join(self.dir.name, "s.png"), form_timeout=1000)

    async def test_apply_link_that_opens_a_new_tab(self):
        r = await self.visit("<a href='https://forms.test/apply' target=_blank>Apply now</a>", "forms.test")
        self.assertEqual(r["status"], "dry-run-ok")

    async def test_page_for_another_job_is_left_alone(self):
        page = "<h1>2027 Co-op Program</h1><a href='https://forms.test/apply'>Apply now</a>"
        r = await self.visit(page, "forms.test", role="Sr. UX Designer, Design Systems")
        self.assertEqual(r["reason"], "different-page")
        self.assertEqual(self.page.url, "https://careers.test/x?gh_jid=123456")

    async def test_list_with_several_apply_links_is_not_followed(self):
        page = ("<h1>UX Designer</h1><a href='https://forms.test/1'>Apply now</a><br><a href='https://forms.test/2'>Apply now</a>")
        r = await self.visit(page, "forms.test", role="UX Designer")
        self.assertEqual(r["reason"], "no-application-form")
        self.assertEqual(self.page.url, "https://careers.test/x?gh_jid=123456")

    async def test_matching_posting_is_followed(self):
        page = "<h1>Senior UX Designer, Design Systems</h1><a href='/supply'>Supply chain</a><a href='https://forms.test/apply'>Apply now</a>"
        r = await self.visit(page, "forms.test", role="Sr. UX Designer, Design Systems (contract)")
        self.assertEqual(r["status"], "dry-run-ok")

    async def test_form_frame_that_loads_late(self):
        late = ("<div id=box></div><script>setTimeout(() => { box.innerHTML = "
                "'<iframe id=grnhse_iframe src=\"https://boards.greenhouse.io/embed/job_app?token=123456\"></iframe>' }, 400)</script>")
        self.assertEqual((await self.visit(late, "embed/job_app"))["status"], "dry-run-ok")

    async def test_page_that_only_names_the_greenhouse_board(self):
        page = "<script src='https://boards.greenhouse.io/embed/job_board/js?for=acme'></script><h1>Designer</h1>"
        self.assertEqual((await self.visit(page, "job_app?for=acme&token=123456"))["status"], "dry-run-ok")

    async def test_no_form_reports_where_it_looked(self):
        r = await self.visit("<h1>There are no current openings</h1>", "nowhere.test")
        self.assertEqual((r["reason"], r["detail"]), ("no-application-form", "0 fields found at https://careers.test/x?gh_jid=123456"))

    # --- uploads ---
    async def test_optional_cover_letter_does_not_block(self):
        r = await self.fill("<div><label for=c>Cover letter</label><input type=file id=c></div>")
        self.assertEqual(r["status"], "dry-run-ok")
        self.assertEqual(await self.page.evaluate("c.files.length"), 0)

    async def test_required_cover_letter_still_stops(self):
        r = await self.fill("<div><label for=c>Cover letter *</label><input type=file id=c required></div>")
        self.assertEqual(r["reason"], "required-fields-unresolved")

    async def test_upload_known_only_by_its_id(self):
        r = await self.fill("<div><label for=cover_letter>Attach</label><input type=file id=cover_letter></div>")
        self.assertEqual(r["status"], "dry-run-ok")
        self.assertEqual(await self.page.evaluate("cover_letter.files.length"), 0)

    async def test_attach_button_label_uses_its_section(self):
        seen = []
        async def review(page, todo): seen.append(await page.evaluate("[r.files.length, c.files.length]")); return "skip"
        await self.fill("<div><p>Cover Letter</p><div><label for=c>Attach</label><input type=file id=c></div></div>", live=True, review=review)
        self.assertEqual(seen, [[1, 0]])

    async def test_dry_run_attaches_no_file(self):
        r = await self.fill()
        self.assertEqual(r["status"], "dry-run-ok")
        self.assertEqual(await self.page.evaluate("r.files.length"), 0)
        self.assertIn("not attached in this run: resume.pdf", [how for _, how in r["filled"]])

    # --- the review sheet ---
    async def test_every_answer_is_recorded_with_its_source(self):
        extra = ("<div><label for=w>Portfolio + Password</label><input id=w></div><div><label for=n>Nickname</label><input id=n></div>"
                 "<div><label for=t>Team size? *</label><input id=t></div>" + select("Best color? *", "Red", "Blue"))
        said = {"Team size? *": {"answer": "8", "quotes": ["led 8 people"], "confidence": 1}}
        answers = []
        with mock.patch.object(flow.llm, "answer_question", lambda q, *a: said.get(q, {"answer": None, "reason": "not known"})):
            await self.fill(extra, profile={"candidate.portfolio_password": "hunter2"}, answers=answers)
        got = {a["question"].rstrip(" *"): (a["answer"], a["source"]) for a in answers}
        self.assertEqual(got, {
            "Email": ("sam@example.com", "profile"), "Resume": ("resume.pdf (not attached in this run)", "file"),
            "Portfolio + Password": ("https://sam.example (password: (your portfolio password))", "profile"),
            "Nickname": ("", "blank"), "Team size?": ("8", "llm"), "Best color?": ("not known", "you")})
        self.assertEqual([a["quotes"] for a in answers if a["source"] == "llm"], [["led 8 people"]])

    # --- drafts for essay questions ---
    async def test_draft_is_shown_but_never_entered_or_submitted_as_is(self):
        asked, seen = [], []

        def draft(question, profile, job, posting):
            asked.append((question, "posting" in job, "Email" in posting))
            return {"draft": "I design  billing tools.", "quotes": ["billing tools"]}

        async def review(page, todo):
            seen.append((await page.input_value("#q"), list(todo)))
            await page.fill("#q", ["I design billing tools.", "Billing is my thing."][len(seen) - 1])
            return "submit"
        answers = []
        with mock.patch.object(flow.llm, "draft_answer", draft):
            r = await self.fill("<div><label for=q>Why do you want to join us? *</label><textarea id=q required></textarea></div>",
                                live=True, review=review, answers=answers)
        why = "Why do you want to join us? *"
        self.assertEqual(asked, [(why, False, True)])
        self.assertEqual(seen, [("", [why]), ("I design billing tools.", [f"rewrite the draft in your own words: {why}"])])
        self.assertEqual(r["status"], "submitted")
        self.assertEqual([a["draft"] for a in answers if a["source"] == "you"], ["I design  billing tools."])

    # --- left for the person ---
    async def test_single_choice_race_with_two_stored_values_is_left_blank(self):
        for html in (combobox("Race *", "Hispanic or Latino", "White"), select("Race *", "Hispanic or Latino", "White")):
            r = await self.fill(html, profile={"eeoc.race_ethnicity": ["Hispanic or Latino", "White"]})
            self.assertEqual((r["reason"], await self.value()), ("required-fields-unresolved", ""))

    async def test_demographic_consent_box_is_not_ticked(self):
        r = await self.fill("<div><input type=checkbox id=q><label for=q>I consent to the processing of my demographic survey answers</label></div>")
        self.assertEqual(r["reason"], "required-fields-unresolved")
        self.assertFalse(await self.page.locator("#q").is_checked())

    # --- a saved sentence on a Yes/No question ---
    async def test_saved_sentence_picks_yes(self):
        q = select("Are you willing to relocate to the Bay Area? *", "Yes", "No")
        r = await self.fill(q, profile={"answers.custom": [{"match": "relocate", "answer": "Yes. I live nearby and can commute."}]})
        self.assertEqual((r["status"], await self.value()), ("dry-run-ok", "Yes"))

    async def test_saved_sentence_without_yes_or_no_asks_claude_which_option_it_means(self):
        q = select("Are you willing to relocate to the Bay Area? *", "Yes", "No")
        saved = {"answers.custom": [{"match": "relocate", "answer": "I live nearby and can commute."}]}
        for confidence, want in ((0.95, ("dry-run-ok", "Yes")), (0.5, ("exception", ""))):
            with mock.patch.object(flow.llm, "answer_question", return_value={"answer": "Yes", "confidence": confidence}):
                r = await self.fill(q, profile=saved)
            self.assertEqual((r["status"], await self.value()), want)

    # --- live runs ---
    async def test_person_completes_an_unresolved_field_then_submits(self):
        async def review(page, todo):
            await page.fill("#q", "blue"); return "submit"
        r = await self.fill("<div><label for=q>Best color? *</label><input id=q required></div>", live=True, review=review)
        self.assertEqual((r["status"], self.todo), ("submitted", [["Best color? *"]]))

    async def test_submitting_with_a_blank_required_field_asks_again(self):
        async def review(page, todo):
            return "submit" if len(self.todo) == 1 else "skip"
        r = await self.fill("<div><label for=q>Best color? *</label><input id=q required></div>", live=True, review=review)
        self.assertEqual((r["reason"], len(self.todo)), ("human-skipped", 2))
        self.assertIsNone(await self.page.evaluate("window.sent ?? null"))

    async def test_ashby_is_never_submitted(self):
        r = await self.fill("<div><label for=q>Best color? *</label><input id=q required></div>", live=True, ats="ashby")
        self.assertEqual((r["status"], self.todo), ("exception", []))

    async def test_captcha_comes_after_review(self):
        order = []
        async def review(page, todo): order.append("review"); return "submit"
        async def pause(page): order.append("captcha")
        r = await self.fill("<div class=g-recaptcha style='width:300px;height:70px'></div>", live=True, review=review, pause=pause)
        self.assertEqual((r["status"], order), ("submitted", ["review", "captcha"]))

    # --- proof of submission ---
    async def test_old_thank_you_text_is_not_confirmation(self):
        r = await self.fill(live=True, on_submit="", after="<p>Thank you for your interest.</p>")
        self.assertEqual(r["reason"], "no-confirmation-after-submit")

    async def test_confirmation_counts_when_the_form_is_replaced(self):
        r = await self.fill(live=True, on_submit="document.body.innerHTML='<p>Thank you!</p>'", after="<p>Thank you for your interest.</p>")
        self.assertEqual(r["status"], "submitted")

    async def test_person_pressing_the_pages_own_button_is_recorded(self):
        async def review(page, todo):
            await page.click("button"); return "submit"
        r = await self.fill(live=True, review=review)
        self.assertEqual(r["status"], "submitted")


class TestNamesRole(unittest.TestCase):
    def test_similar_titles_are_different_jobs(self):
        role = "Principal Product Designer, Visual Systems"
        self.assertTrue(flow.names_role(role, ["Careers", "Principal Product Designer, Visual Systems | Acme"]))
        self.assertFalse(flow.names_role(role, ["Principal Product Designer, Social"]))
        self.assertIsNone(flow.names_role("(added by URL — title on posting)", ["Anything"]))


if __name__ == "__main__":
    unittest.main()
