"""Dedup id extraction — uses the LAST long number so board/segment ids don't collapse roles."""
import unittest
import httpx
from datetime import date, timedelta
from discover import (Job, SiteRefused, board_from_url, fetch_from_url, fetch_workday, fresh, jobid, resolve_workday,
                      _days_ago, _greenhouse_pay, _lever_pay, _wd_sites)


class TestJobId(unittest.TestCase):
    def test_greenhouse_job_id(self):
        self.assertEqual(jobid("https://job-boards.greenhouse.io/acme/jobs/4567890"), "4567890")

    def test_uses_last_number_not_board_segment(self):
        # a board/segment number must not become the key (that would collapse every role on it)
        self.assertEqual(jobid("https://x/boards/123456/jobs/789012"), "789012")

    def test_no_long_number(self):
        self.assertIsNone(jobid("https://jobs.lever.co/acme/some-uuid-slug"))

    def test_apple_style(self):
        self.assertEqual(jobid("https://jobs.apple.com/en-us/details/200667495-3543/x"), "200667495")


class TestWorkdaySiteTemplates(unittest.TestCase):
    def test_includes_common_patterns(self):
        sites = _wd_sites("nvidia")
        self.assertIn("NVIDIAExternalCareerSite", sites)
        self.assertIn("Nvidia_Careers", sites)
        self.assertIn("External", sites)


class TestBoardFromUrl(unittest.TestCase):
    def test_board_and_posting_links(self):
        for url, want in (
            ("https://job-boards.greenhouse.io/figma", ("greenhouse", "figma")),
            ("https://boards.greenhouse.io/figma/jobs/123?gh_jid=123", ("greenhouse", "figma")),
            ("boards.greenhouse.io/figma/", ("greenhouse", "figma")),
            ("https://boards.greenhouse.io/embed/job_board?for=figma", ("greenhouse", "figma")),
            ("https://boards.greenhouse.io/embed/job_app?token=9&for=figma", ("greenhouse", "figma")),
            ("https://jobs.lever.co/acme-corp/1234-abcd", ("lever", "acme-corp")),
            ("https://jobs.ashbyhq.com/Acme%20Labs", ("ashby", "Acme Labs")),
            ("https://boards.greenhouse.io/", (None, None)),
            ("https://example.com/careers", (None, None)),
        ):
            self.assertEqual(board_from_url(url), want, url)


class TestFetchFromUrl(unittest.IsolatedAsyncioTestCase):
    async def test_asks_only_the_board_in_the_link(self):
        asked = []

        def serve(request):
            asked.append(str(request.url))
            return httpx.Response(200, json=[{"text": "Designer", "hostedUrl": "https://jobs.lever.co/acme-corp/1",
                                             "createdAt": 1767225600000, "salaryRange": {"currency": "USD", "interval": "per-year-salary", "min": 100000, "max": 120000}}])
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            ats, jobs = await fetch_from_url(client, "https://jobs.lever.co/acme-corp", "", "", 1)
        self.assertEqual((ats, jobs), ("lever", [Job("Designer", "", "https://jobs.lever.co/acme-corp/1", "USD 100,000 – 120,000")]))
        self.assertEqual(asked, ["https://api.lever.co/v0/postings/acme-corp?mode=json"])

    async def workday(self, *replies):
        replies = list(replies)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: replies.pop(0))) as client:
            return await fetch_workday(client, "acme.wd5.myworkdayjobs.com", "Careers", "acme", "", "", 5)

    async def test_workday_refusal_is_not_an_empty_list(self):
        for reply in (httpx.Response(403), httpx.Response(200, html="<h1>Checking your browser</h1>")):
            with self.assertRaises(SiteRefused): await self.workday(reply)

    async def test_workday_keeps_what_it_read_before_a_refusal(self):
        first = httpx.Response(200, json={"total": 40, "jobPostings": [{"title": "Designer", "externalPath": "/job/1"}]})
        self.assertEqual([j.title for j in (await self.workday(first, httpx.Response(429)))[1]], ["Designer"])

    async def test_resolving_a_workday_site_reports_a_refusal(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(403))) as client:
            with self.assertRaises(SiteRefused): await resolve_workday(client, "acme")
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404, json={}))) as client:
            self.assertIsNone(await resolve_workday(client, "acme"))

    async def test_unreachable_board_is_reported_as_no_roles(self):
        def fail(request): raise httpx.ConnectError("offline")
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
            self.assertEqual(await fetch_from_url(client, "https://job-boards.greenhouse.io/figma", "", "", 1), (None, []))


class TestAgeAndPay(unittest.TestCase):
    def test_age_limit_keeps_postings_without_a_date(self):
        def job(days): return Job("D", "", "u", posted=(date.today() - timedelta(days=days)).isoformat())
        self.assertEqual([fresh(j, 30) for j in (job(30), job(31), Job("D", "", "u"))], [True, False, True])
        self.assertTrue(fresh(job(400), 0))

    def test_workday_dates(self):
        ago = lambda n: (date.today() - timedelta(days=n)).isoformat()
        self.assertEqual([_days_ago(t) for t in ("Posted Today", "Posted Yesterday", "Posted 3 Days Ago", "Posted 30+ Days Ago", None)],
                         [ago(0), ago(1), ago(3), ago(31), ""])

    def test_lever_pay_from_the_posting_text(self):
        job = {"description": "<p>Build things</p>", "lists": [{"text": "Pay", "content": "<li>$135,000&nbsp;- $200,000/year</li>"}]}
        self.assertEqual(_lever_pay(job), "$135,000 - $200,000")
        self.assertEqual(_lever_pay({"description": "Join us"}), "")

    def test_greenhouse_pay(self):
        def pay(title, low, high): return {"title": title, "min_cents": low, "max_cents": high, "currency_type": "USD"}
        for job, want in (({"pay_input_ranges": [pay("Annual Salary Range", 17000000, 20000000)]}, "$170,000 – $200,000"),
                          ({"pay_input_ranges": [pay("Hourly Pay Range", 6200, 6200)]}, "$62 an hour"),
                          ({"pay_input_ranges": [], "content": "&lt;p&gt;Pay: $115,000&amp;nbsp;- $165,000 a year&lt;/p&gt;"}, "$115,000 - $165,000"),
                          ({"content": "We raised $50 million"}, "")):
            self.assertEqual(_greenhouse_pay(job), want)


if __name__ == "__main__":
    unittest.main()
