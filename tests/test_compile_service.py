import base64
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import src.latex_editor_server as server


class CompileServiceTests(unittest.TestCase):
    def test_no_compiler(self):
        service = server.LatexCompileService(timeout_seconds=1)
        with patch.object(service, "_resolve_engine", return_value=None):
            result = service.compile_source("\\documentclass{article}\\begin{document}x\\end{document}")

        self.assertFalse(result.ok)
        self.assertIn("No LaTeX compiler", result.error)

    def test_compile_success(self):
        service = server.LatexCompileService(timeout_seconds=1)

        def fake_run(command, capture_output, text, cwd, timeout, check):  # noqa: ARG001
            out_dir = Path(command[command.index("-output-directory") + 1])
            pdf = out_dir / "main.pdf"
            pdf.write_bytes(b"%PDF-test")
            return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

        with patch.object(service, "_resolve_engine", return_value="pdflatex"):
            with patch("src.latex_editor_server.subprocess.run", side_effect=fake_run):
                result = service.compile_source("\\documentclass{article}\\begin{document}x\\end{document}")

        self.assertTrue(result.ok)
        self.assertEqual(result.engine, "pdflatex")
        self.assertEqual(base64.b64decode(result.pdf_base64), b"%PDF-test")

    def test_compile_failed(self):
        service = server.LatexCompileService(timeout_seconds=1)
        failed = subprocess.CompletedProcess(["pdflatex"], 1, stdout="bad", stderr="error")

        with patch.object(service, "_resolve_engine", return_value="pdflatex"):
            with patch("src.latex_editor_server.subprocess.run", return_value=failed):
                result = service.compile_source("broken")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "Compilation failed")

    def test_compile_timeout(self):
        service = server.LatexCompileService(timeout_seconds=1)

        def raise_timeout(*args, **kwargs):  # noqa: ARG001
            raise subprocess.TimeoutExpired(cmd="pdflatex", timeout=1, output="", stderr="late")

        with patch.object(service, "_resolve_engine", return_value="pdflatex"):
            with patch("src.latex_editor_server.subprocess.run", side_effect=raise_timeout):
                result = service.compile_source("slow")

        self.assertFalse(result.ok)
        self.assertIn("timeout", result.error.lower())


if __name__ == "__main__":
    unittest.main()
