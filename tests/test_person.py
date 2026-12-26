"""--person works inside that person's folder, and never creates or guesses one."""
import os, tempfile, unittest
from pathlib import Path
from agent import person


class TestPerson(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.chdir, os.getcwd())
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve() / "people"

    def test_enters_the_folder(self):
        (self.root / "Sam").mkdir(parents=True)
        person.enter("sam", self.root)
        self.assertEqual(Path.cwd(), self.root / "Sam")

    def test_unknown_name_stops(self):
        for name in ("alex", "..", ""):
            with self.assertRaises(SystemExit): person.enter(name, self.root)
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
