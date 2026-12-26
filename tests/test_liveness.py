"""liveness(): conservative closed-detection — must not false-flag live roles as closed."""
import unittest
from agent import ashby
from run import liveness


class FakeResp:
    def __init__(self, status_code, url, text=""):
        self.status_code, self.url, self.text = status_code, url, text


class FakeClient:
    def __init__(self, resp): self._resp = resp
    def get(self, url, **kw): return self._resp


def check(orig_url, status, final_url, text=""):
    state, _, _ = liveness(FakeClient(FakeResp(status, final_url, text)), orig_url)
    return state


class TestLiveness(unittest.TestCase):
    def test_404_is_closed(self):
        self.assertEqual(check("https://x/jobs/100001", 404, "https://x/jobs/100001"), "closed")

    def test_live_page(self):
        self.assertEqual(check("https://x/jobs/100001", 200, "https://x/jobs/100001",
                               "<h1>Senior Designer</h1> apply now"), "live")

    def test_strong_closed_phrase(self):
        self.assertEqual(check("https://x/jobs/100001", 200, "https://x/jobs/100001",
                               "This role is no longer accepting applications."), "closed")

    def test_redirect_to_listing_is_closed(self):
        # job-id URL redirected to a board listing that dropped the id
        self.assertEqual(check("https://b.greenhouse.io/acme/jobs/100001", 200,
                               "https://b.greenhouse.io/acme/jobs"), "closed")

    def test_id_rewrite_is_not_closed(self):
        # id absent from final URL but it's NOT a listing path -> still live (the conservative fix)
        self.assertEqual(check("https://x/jobs/100001", 200,
                               "https://x/job/senior-designer?gh_src=abc",
                               "Senior Designer — apply"), "live")

    def test_benign_text_not_closed(self):
        # loose words like "position" must NOT trigger closed without a strong phrase
        self.assertEqual(check("https://x/jobs/100001", 200, "https://x/jobs/100001",
                               "We value every position and posting on our team."), "live")

    def test_greenhouse_board_home_is_closed(self):
        # what company links and Greenhouse links to a closed posting redirect to
        for url in ("https://jobs.acme.com/jobs/engineering/san-mateo/designer/6188244?lang=en_us",
                    "https://job-boards.greenhouse.io/acme/jobs/6188244"):
            self.assertEqual(check(url, 200, "https://job-boards.greenhouse.io/acme?error=true"), "closed")

    def test_redirect_to_a_greenhouse_posting_is_live(self):
        self.assertEqual(check("https://jobs.acme.com/x/6188244", 200, "https://job-boards.greenhouse.io/acme/jobs/6188244"), "live")

    def test_link_to_a_job_list_is_not_a_live_posting(self):
        for start, end in (("https://jobs.acme.com/", "https://job-boards.greenhouse.io/acme"),
                           ("https://acme.com/careers", "https://acme.ai/careers/listings"),
                           ("https://acme.com/jobs/results/?q=ux", "https://acme.com/jobs/results/?q=ux")):
            self.assertEqual(check(start, 200, end), "job-list", start)
        self.assertEqual(check("https://acme.com/careers?gh_jid=8143982", 200, "https://acme.com/careers?gh_jid=8143982"), "live")

    def test_messages_inside_scripts_do_not_count(self):
        self.assertEqual(check("https://x/jobs/100001", 200, "https://x/jobs/100001",
                               "<script>msg={gone:'This job is no longer available'}</script><h1>Designer</h1>"), "live")

    def test_reason_is_reported(self):
        page = FakeResp(200, "https://x/jobs/100001", "<p>This role is <b>no longer</b> accepting applications.</p>")
        self.assertEqual(liveness(FakeClient(page), "https://x/jobs/100001")[2], 'the page says "This role is no longer"')


class TestGreenhouseHasTheLastWord(unittest.TestCase):
    URL = "https://boards.greenhouse.io/embed/job_app?for=acme&token=8143982"

    def check(self, page_status, listed, text=""):
        class Client:
            def get(self, url, **kw):
                if "boards-api" not in url: return FakeResp(page_status, url, text)
                r = FakeResp(200 if listed else 404, url); r.json = lambda: {"id": 8143982}
                return r
        return liveness(Client(), self.URL)[0]

    def test_listed_job_is_not_closed(self):
        self.assertEqual(self.check(200, True, "This position is closed on Fridays"), "live")
        self.assertEqual(self.check(404, True), "http-404")

    def test_unlisted_job_follows_the_page(self):
        self.assertEqual(self.check(404, False), "closed")
        self.assertEqual(self.check(200, False), "live")


class TestAshby(unittest.TestCase):
    OPEN, GONE = "8fb1615c-34bf-47c4-a1d1-b7b2f836bbd3", "00000000-0000-4000-8000-000000000000"

    def setUp(self):
        ashby._listed.clear(); self.addCleanup(ashby._listed.clear)
        self.reads = 0

    def check(self, job, status=200, jobs=None, path=""):
        jobs = [{"id": self.OPEN}] if jobs is None else jobs

        class Client:
            def get(_, url, **kw):
                if "api.ashbyhq.com" not in url: return FakeResp(200, url, "<div id=root></div>")
                self.reads += 1
                r = FakeResp(status, url); r.json = lambda: {"jobs": jobs}
                return r
        return liveness(Client(), f"https://jobs.ashbyhq.com/acme/{job}{path}")[0]

    def test_listed_and_unlisted_postings(self):
        self.assertEqual(self.check(self.OPEN), "live")
        self.assertEqual(self.check(self.GONE, path="/application?utm=x"), "closed")
        self.assertEqual(self.reads, 1)      # one read per company

    def test_unreadable_or_empty_list_proves_nothing(self):
        self.assertEqual(self.check(self.GONE, status=404), "live")
        self.assertEqual(self.check(self.GONE, jobs=[]), "live")


if __name__ == "__main__":
    unittest.main()
