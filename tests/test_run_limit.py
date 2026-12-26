"""--limit counts the forms opened, not only those that could be completed."""
import os, sys, tempfile, unittest
from unittest import mock
from openpyxl import Workbook
import run


class TestLimit(unittest.IsolatedAsyncioTestCase):
    async def test_limit_counts_every_form_opened_and_closed_rows_are_skipped(self):
        home = os.getcwd()
        with open(os.path.join(os.path.dirname(run.__file__), "profile.example.yaml")) as f: profile = f.read()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d); self.addCleanup(os.chdir, home)
            with open("profile.yaml", "w") as f: f.write(profile)
            wb = Workbook(); wb.active.title = "Job Tracker"; wb.active.append(["h"] * 16)
            for i in range(5):
                row = [None] * 16
                row[1], row[2], row[4], row[10] = f"Co{i}", "Designer", "Austin, TX", f"https://boards.greenhouse.io/acme/jobs/{i + 1}"
                wb.active.append(row)
            wb.active.cell(2, 13).value = "Posting closed"
            wb.save("t.xlsx")
            opened = []

            async def fill(page, url, ats, profile, job, shot, **kw):
                opened.append((job["company"], job["location"]))
                return {"status": "exception", "reason": "required-fields-unresolved", "filled": []}
            pw = mock.MagicMock()
            browser = pw.return_value.__aenter__.return_value.chromium.launch = mock.AsyncMock()
            browser.return_value.new_context.return_value.set_default_timeout = mock.Mock()
            live = lambda client, url: ("live", mock.Mock(text="", url=url), "")
            with mock.patch.object(run, "async_playwright", pw), mock.patch.object(run, "liveness", live), \
                    mock.patch.object(run.flow, "run", fill), mock.patch.object(sys, "argv", ["run.py", "--tracker", "t.xlsx", "--limit", "2"]):
                await run.main()
            os.chdir(home)
        self.assertEqual(opened, [("Co1", "Austin, TX"), ("Co2", "Austin, TX")])


if __name__ == "__main__":
    unittest.main()
