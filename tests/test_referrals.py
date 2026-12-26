"""Who you know at a company, and setting a row aside while you ask them."""
import os, tempfile, unittest
from datetime import date, timedelta
from openpyxl import Workbook
from agent import referrals
from agent.tracker import Tracker

EXPORT = """Notes:
"When exporting your connection data, you may notice that some emails are missing."

First Name,Last Name,URL,Email Address,Company,Position,Connected On
Ana,Ruiz,https://x,,"Figma, Inc.",Designer,01 Jan 2026
Bo,Li,https://x,,Sony Interactive Entertainment,"Lead, UX",01 Jan 2026
Cy,No,https://x,,,,01 Jan 2026
"""


class TestReferrals(unittest.TestCase):
    def test_linkedin_export_and_profile_list(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "Connections.csv")
            with open(path, "w") as f: f.write(EXPORT)
            people = referrals.load({"referrals": {"connections_csv": path, "people": [{"name": "Di Fu", "company": "figma"}]}})
        self.assertEqual(referrals.describe(referrals.at(people, "Figma")), "Di Fu (figma); Ana Ruiz (Designer, Figma, Inc.)")
        self.assertEqual([p[0] for p in referrals.at(people, "Sony")], ["Bo Li"])
        for company in ("Fig", "Figma Labs", "", None):
            self.assertEqual(referrals.at(people, company), [], company)

    def test_nothing_set_up(self):
        self.assertEqual(referrals.load({}), [])

    def test_row_comes_back_after_a_week(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.xlsx")
            wb = Workbook(); wb.active.title = "Job Tracker"; wb.active.append(["h"] * 17); wb.save(path)
            tr = Tracker(path, path)
            self.assertEqual(tr.referral_wait(2), 0)
            tr.ask_referral(2)
            self.assertEqual(tr.referral_wait(2), 7)
            tr.sh.cell(2, 13).value = f"Asking for a referral {date.today() - timedelta(days=7)}"
            self.assertEqual(tr.referral_wait(2), 0)


if __name__ == "__main__":
    unittest.main()
