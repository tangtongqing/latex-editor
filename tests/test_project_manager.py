import shutil
import unittest
import uuid
from pathlib import Path

from src.latex_editor_server import ProjectManager


class ProjectManagerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd() / f".unit_project_{uuid.uuid4().hex}"
        self.pm = ProjectManager(self.root)
        self.pm.ensure_bootstrap()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_bootstrap_creates_main(self):
        self.assertTrue((self.root / "main.tex").exists())
        self.assertTrue((self.root / "sections" / "introduction.tex").exists())

    def test_path_traversal_blocked(self):
        with self.assertRaises(ValueError):
            self.pm.resolve_path("../outside.tex")

    def test_create_and_read_file(self):
        self.pm.create_file("sections/methods.tex")
        self.pm.write_file("sections/methods.tex", "sample")
        content = self.pm.read_file("sections/methods.tex")
        self.assertEqual(content, "sample")

    def test_import_project_files(self):
        payload = [
            {
                "path": "main.tex",
                "content_base64": "XGRvY3VtZW50Y2xhc3N7YXJ0aWNsZX0KXGJlZ2lue2RvY3VtZW50fQpIZWxsbwo=",
            },
            {
                "path": "sections/ch1.tex",
                "content_base64": "Q2hhcHRlciAxCg==",
            },
        ]
        self.pm.import_project_files(payload)
        self.assertTrue((self.root / "main.tex").exists())
        self.assertTrue((self.root / "sections" / "ch1.tex").exists())


if __name__ == "__main__":
    unittest.main()
