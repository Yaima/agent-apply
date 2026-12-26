"""Dedup id extraction — uses the LAST long number so board/segment ids don't collapse roles."""
import unittest
import httpx
from discover import board_from_url, fetch_from_url, jobid, _wd_sites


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
            return httpx.Response(200, json=[{"text": "Designer", "hostedUrl": "https://jobs.lever.co/acme-corp/1"}])
        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            ats, jobs = await fetch_from_url(client, "https://jobs.lever.co/acme-corp", "", "", 1)
        self.assertEqual((ats, jobs), ("lever", [("Designer", "", "https://jobs.lever.co/acme-corp/1", "")]))
        self.assertEqual(asked, ["https://api.lever.co/v0/postings/acme-corp?mode=json"])

    async def test_unreachable_board_is_reported_as_no_roles(self):
        def fail(request): raise httpx.ConnectError("offline")
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
            self.assertEqual(await fetch_from_url(client, "https://job-boards.greenhouse.io/figma", "", "", 1), (None, []))


if __name__ == "__main__":
    unittest.main()
