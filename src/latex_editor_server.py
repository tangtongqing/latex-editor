import base64
import json
import mimetypes
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent
STATIC_DIR = PROJECT_ROOT / "static"
PROJECTS_ROOT = PROJECT_ROOT / "projects"
DEFAULT_PROJECT_NAME = "article"


@dataclass
class CompileResult:
    ok: bool
    engine: str
    compile_ms: int
    pdf_base64: str
    log: str
    error: str = ""


@dataclass
class CompileJob:
    id: str
    status: str
    log: str
    result: Optional[CompileResult] = None
    error: str = ""
    artifact_dir: str = ""
    entry: str = ""


class ProjectManager:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def ensure_bootstrap(self) -> None:
        main_tex = self.root / "main.tex"
        if main_tex.exists():
            return

        (self.root / "sections").mkdir(parents=True, exist_ok=True)
        (self.root / "figures").mkdir(parents=True, exist_ok=True)
        (self.root / "bibliography").mkdir(parents=True, exist_ok=True)

        (self.root / "sections" / "introduction.tex").write_text(
            "This is the introduction section.\\n",
            encoding="utf-8",
        )

        main_tex.write_text(
            "\\documentclass{article}\\n"
            "\\title{Project-Level LaTeX Editor}\\n"
            "\\author{Your Name}\\n"
            "\\date{\\today}\\n\\n"
            "\\begin{document}\\n"
            "\\maketitle\\n\\n"
            "\\section{Introduction}\\n"
            "\\input{sections/introduction.tex}\\n\\n"
            "\\end{document}\\n",
            encoding="utf-8",
        )

    def resolve_path(self, rel_path: str) -> Path:
        clean = (rel_path or "").strip().replace("\\", "/")
        if clean in ["", ".", "/"]:
            return self.root

        candidate = (self.root / clean).resolve()
        if not str(candidate).startswith(str(self.root)):
            raise ValueError("Invalid path")
        return candidate

    def build_tree(self) -> list[dict[str, Any]]:
        return self._build_children(self.root)

    def _build_children(self, folder: Path) -> list[dict[str, Any]]:
        dirs: list[Path] = []
        files: list[Path] = []
        for child in folder.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_dir():
                dirs.append(child)
            elif child.is_file():
                files.append(child)

        dirs.sort(key=lambda p: p.name.lower())
        files.sort(key=lambda p: p.name.lower())

        out: list[dict[str, Any]] = []
        for d in dirs:
            rel = d.relative_to(self.root).as_posix()
            out.append(
                {
                    "type": "folder",
                    "name": d.name,
                    "path": rel,
                    "children": self._build_children(d),
                }
            )
        for f in files:
            rel = f.relative_to(self.root).as_posix()
            out.append(
                {
                    "type": "file",
                    "name": f.name,
                    "path": rel,
                }
            )
        return out

    def read_file(self, rel_path: str) -> str:
        target = self.resolve_path(rel_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError("File not found")
        try:
            return target.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Binary file cannot be edited in text editor") from exc

    def write_file(self, rel_path: str, content: str) -> None:
        target = self.resolve_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def create_file(self, rel_path: str) -> None:
        target = self.resolve_path(rel_path)
        if target.exists():
            raise FileExistsError("File already exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")

    def create_folder(self, rel_path: str) -> None:
        target = self.resolve_path(rel_path)
        if target.exists() and target.is_file():
            raise FileExistsError("Path already exists as file")
        target.mkdir(parents=True, exist_ok=True)

    def delete_node(self, rel_path: str) -> None:
        target = self.resolve_path(rel_path)
        if target == self.root:
            raise ValueError("Cannot delete project root")
        if not target.exists():
            raise FileNotFoundError("Path not found")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

    def import_project_files(self, files: list[dict[str, str]]) -> None:
        if not files:
            raise ValueError("No files provided")

        # Replace current project content with uploaded files.
        for child in self.root.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()

        for item in files:
            rel_path = item.get("path", "").strip()
            content_b64 = item.get("content_base64", "")
            if not rel_path:
                continue
            target = self.resolve_path(rel_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(base64.b64decode(content_b64))


class LatexCompileService:
    def __init__(
        self,
        timeout_seconds: int = 20,
        explicit_engine: Optional[str] = None,
        temp_root: Optional[Path] = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.explicit_engine = explicit_engine or os.getenv("LATEX_COMPILER", "").strip()
        configured_temp_root = os.getenv("LATEX_TEMP_ROOT", "").strip()
        self.temp_root = temp_root or Path(configured_temp_root or (PROJECT_ROOT / ".tmp"))
        self.temp_root.mkdir(parents=True, exist_ok=True)

    def _resolve_engine(self) -> Optional[str]:
        explicit_engine = os.getenv("LATEX_COMPILER", "").strip() or self.explicit_engine
        if explicit_engine:
            if shutil.which(explicit_engine) or Path(explicit_engine).exists():
                return explicit_engine
            return None

        for candidate in ["pdflatex", "xelatex", "lualatex", "tectonic"]:
            if shutil.which(candidate):
                return candidate
        if os.name == "nt":
            fallback = self._find_windows_miktex_engine("pdflatex.exe")
            if fallback:
                return str(fallback)
        return None

    @staticmethod
    def _find_windows_miktex_engine(executable: str) -> Optional[Path]:
        roots = [
            Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64",
            Path("C:/Program Files/MiKTeX/miktex/bin/x64"),
            Path("C:/Program Files (x86)/MiKTeX/miktex/bin"),
        ]
        for root in roots:
            if not str(root):
                continue
            candidate = root / executable
            if candidate.exists():
                return candidate
        return None

    def compile_source(self, source: str) -> CompileResult:
        tmp_path = self.temp_root / f"latex_editor_{uuid.uuid4().hex}"
        tmp_path.mkdir(parents=True, exist_ok=True)
        tex_path = tmp_path / "main.tex"
        tex_path.write_text(source or "", encoding="utf-8")
        try:
            return self._compile_tex_file(tex_path=tex_path, project_root=tmp_path)
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)

    def compile_project_entry(self, project_root: Path, entry_rel_path: str) -> CompileResult:
        entry = (project_root / (entry_rel_path or "main.tex")).resolve()
        if not str(entry).startswith(str(project_root.resolve())):
            return CompileResult(False, "", 0, "", "", "Invalid entry path")
        if not entry.exists() or not entry.is_file():
            return CompileResult(False, "", 0, "", "", "Entry file not found")
        return self._compile_tex_file(tex_path=entry, project_root=project_root.resolve())

    def compile_project_entry_stream(
        self,
        project_root: Path,
        entry_rel_path: str,
        on_log: Optional[Callable[[str], None]] = None,
        on_artifact: Optional[Callable[[Path, Path, Path], None]] = None,
    ) -> CompileResult:
        entry = (project_root / (entry_rel_path or "main.tex")).resolve()
        if not str(entry).startswith(str(project_root.resolve())):
            return CompileResult(False, "", 0, "", "", "Invalid entry path")
        if not entry.exists() or not entry.is_file():
            return CompileResult(False, "", 0, "", "", "Entry file not found")
        return self._compile_tex_file_stream(
            tex_path=entry,
            project_root=project_root.resolve(),
            on_log=on_log,
            on_artifact=on_artifact,
        )

    def _compile_tex_file(self, tex_path: Path, project_root: Path) -> CompileResult:
        engine = self._resolve_engine()
        if not engine:
            return CompileResult(
                ok=False,
                engine="",
                compile_ms=0,
                pdf_base64="",
                log="",
                error="No LaTeX compiler found. Please install TeX Live or MiKTeX, or set LATEX_COMPILER.",
            )

        started = time.perf_counter()
        out_dir = self.temp_root / f"latex_out_{uuid.uuid4().hex}"
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            command = self._build_command(
                engine=engine,
                tex_path=tex_path,
                out_dir=out_dir,
                project_root=project_root,
            )
            try:
                proc = subprocess.run(
                    command,
                    capture_output=True,
                    text=False,
                    cwd=tex_path.parent,
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                compile_ms = int((time.perf_counter() - started) * 1000)
                timeout_log = self._decode_output(exc.stdout) + "\n" + self._decode_output(exc.stderr)
                return CompileResult(
                    ok=False,
                    engine=Path(engine).name,
                    compile_ms=compile_ms,
                    pdf_base64="",
                    log=timeout_log.strip(),
                    error=f"Compilation timeout after {self.timeout_seconds}s",
                )
            except OSError as exc:
                compile_ms = int((time.perf_counter() - started) * 1000)
                return CompileResult(
                    ok=False,
                    engine=Path(engine).name,
                    compile_ms=compile_ms,
                    pdf_base64="",
                    log="",
                    error=f"Failed to run compiler: {exc}",
                )

            compile_ms = int((time.perf_counter() - started) * 1000)
            log = (self._decode_output(proc.stdout) + "\n" + self._decode_output(proc.stderr)).strip()
            pdf_path = out_dir / f"{tex_path.stem}.pdf"

            if proc.returncode != 0 or not pdf_path.exists():
                return CompileResult(
                    ok=False,
                    engine=Path(engine).name,
                    compile_ms=compile_ms,
                    pdf_base64="",
                    log=log,
                    error="Compilation failed",
                )

            pdf_base64 = base64.b64encode(pdf_path.read_bytes()).decode("ascii")
            return CompileResult(
                ok=True,
                engine=Path(engine).name,
                compile_ms=compile_ms,
                pdf_base64=pdf_base64,
                log=log,
            )
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)

    @staticmethod
    def _decode_output(raw: Any) -> str:
        if raw is None:
            return ""
        if isinstance(raw, str):
            return raw
        if isinstance(raw, (bytes, bytearray)):
            data = bytes(raw)
            for enc in ("utf-8", "gbk", "cp1252", "latin-1"):
                try:
                    return data.decode(enc)
                except UnicodeDecodeError:
                    continue
            return data.decode("utf-8", errors="replace")
        return str(raw)

    @staticmethod
    def _build_command(engine: str, tex_path: Path, out_dir: Path, project_root: Path) -> list[str]:
        engine_name = Path(engine).name.lower()
        rel_tex = tex_path.name
        if "tectonic" in engine_name:
            return [engine, rel_tex, "--outdir", str(out_dir), "--keep-logs"]
        return [
            engine,
            "-interaction=nonstopmode",
            "-halt-on-error",
            "-file-line-error",
            "-synctex=1",
            "-output-directory",
            str(out_dir),
            rel_tex,
        ]

    def _compile_tex_file_stream(
        self,
        tex_path: Path,
        project_root: Path,
        on_log: Optional[Callable[[str], None]] = None,
        on_artifact: Optional[Callable[[Path, Path, Path], None]] = None,
    ) -> CompileResult:
        engine = self._resolve_engine()
        if not engine:
            return CompileResult(
                ok=False,
                engine="",
                compile_ms=0,
                pdf_base64="",
                log="",
                error="No LaTeX compiler found. Please install TeX Live or MiKTeX, or set LATEX_COMPILER.",
            )

        started = time.perf_counter()
        out_dir = self.temp_root / f"latex_out_{uuid.uuid4().hex}"
        out_dir.mkdir(parents=True, exist_ok=True)
        collected: list[str] = []
        jobname = tex_path.stem

        def emit(chunk: str) -> None:
            if not chunk:
                return
            collected.append(chunk)
            if on_log:
                on_log(chunk)

        def run_step(command: list[str], cwd: Path, step_name: str) -> tuple[bool, bool]:
            emit(f"\n===== {step_name} =====\n")
            try:
                proc = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    cwd=cwd,
                )
            except OSError as exc:
                emit(f"Failed to start {step_name}: {exc}\n")
                return False, False

            step_started = time.perf_counter()
            timed_out = False
            try:
                while True:
                    if proc.stdout is None:
                        break
                    line = proc.stdout.readline()
                    if line:
                        emit(self._decode_output(line))
                    if proc.poll() is not None and not line:
                        break
                    if (time.perf_counter() - step_started) > self.timeout_seconds:
                        timed_out = True
                        proc.kill()
                        emit(f"\n{step_name} timeout after {self.timeout_seconds}s\n")
                        break
            finally:
                if proc.stdout is not None:
                    rest = proc.stdout.read()
                    if rest:
                        emit(self._decode_output(rest))

            code = proc.wait()
            if timed_out:
                return False, True
            if code != 0:
                emit(f"\n{step_name} failed with exit code {code}\n")
                return False, False
            return True, False

        try:
            command = self._build_command(
                engine=engine,
                tex_path=tex_path,
                out_dir=out_dir,
                project_root=project_root,
            )
            ok, timed_out = run_step(command, tex_path.parent, "LaTeX pass 1")
            if not ok:
                compile_ms = int((time.perf_counter() - started) * 1000)
                return CompileResult(
                    ok=False,
                    engine=Path(engine).name,
                    compile_ms=compile_ms,
                    pdf_base64="",
                    log="".join(collected).strip(),
                    error=f"Compilation timeout after {self.timeout_seconds}s" if timed_out else "Compilation failed",
                )

            aux_path = out_dir / f"{jobname}.aux"
            bcf_path = out_dir / f"{jobname}.bcf"
            aux_text = ""
            if aux_path.exists():
                aux_text = self._decode_output(aux_path.read_bytes())

            ran_bib = False
            # biblatex workflow
            if bcf_path.exists():
                biber_cmd = shutil.which("biber")
                if not biber_cmd:
                    compile_ms = int((time.perf_counter() - started) * 1000)
                    emit("\nMissing biber executable for biblatex project.\n")
                    return CompileResult(
                        ok=False,
                        engine=Path(engine).name,
                        compile_ms=compile_ms,
                        pdf_base64="",
                        log="".join(collected).strip(),
                        error="Missing biber executable",
                    )
                ok, timed_out = run_step(
                    [
                        biber_cmd,
                        "--input-directory",
                        str(out_dir),
                        "--output-directory",
                        str(out_dir),
                        jobname,
                    ],
                    tex_path.parent,
                    "Biber",
                )
                if not ok:
                    compile_ms = int((time.perf_counter() - started) * 1000)
                    return CompileResult(
                        ok=False,
                        engine=Path(engine).name,
                        compile_ms=compile_ms,
                        pdf_base64="",
                        log="".join(collected).strip(),
                        error=f"Compilation timeout after {self.timeout_seconds}s" if timed_out else "Compilation failed",
                    )
                ran_bib = True
            # natbib / bibtex workflow
            elif "\\bibdata" in aux_text:
                bibtex_cmd = shutil.which("bibtex")
                if not bibtex_cmd and os.name == "nt":
                    root = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64"
                    maybe = root / "bibtex.exe"
                    if maybe.exists():
                        bibtex_cmd = str(maybe)
                if not bibtex_cmd:
                    compile_ms = int((time.perf_counter() - started) * 1000)
                    emit("\nMissing bibtex executable for bibliography processing.\n")
                    return CompileResult(
                        ok=False,
                        engine=Path(engine).name,
                        compile_ms=compile_ms,
                        pdf_base64="",
                        log="".join(collected).strip(),
                        error="Missing bibtex executable",
                    )
                ok, timed_out = run_step(
                    [bibtex_cmd, str((out_dir / jobname).resolve())],
                    tex_path.parent,
                    "BibTeX",
                )
                if not ok:
                    compile_ms = int((time.perf_counter() - started) * 1000)
                    return CompileResult(
                        ok=False,
                        engine=Path(engine).name,
                        compile_ms=compile_ms,
                        pdf_base64="",
                        log="".join(collected).strip(),
                        error=f"Compilation timeout after {self.timeout_seconds}s" if timed_out else "Compilation failed",
                    )
                ran_bib = True

            ok, timed_out = run_step(command, tex_path.parent, "LaTeX pass 2")
            if not ok:
                compile_ms = int((time.perf_counter() - started) * 1000)
                return CompileResult(
                    ok=False,
                    engine=Path(engine).name,
                    compile_ms=compile_ms,
                    pdf_base64="",
                    log="".join(collected).strip(),
                    error=f"Compilation timeout after {self.timeout_seconds}s" if timed_out else "Compilation failed",
                )

            if ran_bib:
                ok, timed_out = run_step(command, tex_path.parent, "LaTeX pass 3")
                if not ok:
                    compile_ms = int((time.perf_counter() - started) * 1000)
                    return CompileResult(
                        ok=False,
                        engine=Path(engine).name,
                        compile_ms=compile_ms,
                        pdf_base64="",
                        log="".join(collected).strip(),
                        error=f"Compilation timeout after {self.timeout_seconds}s" if timed_out else "Compilation failed",
                    )

            compile_ms = int((time.perf_counter() - started) * 1000)
            log = "".join(collected).strip()
            pdf_path = out_dir / f"{tex_path.stem}.pdf"
            if on_artifact:
                on_artifact(out_dir, tex_path, project_root)

            if not pdf_path.exists():
                return CompileResult(
                    ok=False,
                    engine=Path(engine).name,
                    compile_ms=compile_ms,
                    pdf_base64="",
                    log=log,
                    error="Compilation failed",
                )

            pdf_base64 = base64.b64encode(pdf_path.read_bytes()).decode("ascii")
            return CompileResult(
                ok=True,
                engine=Path(engine).name,
                compile_ms=compile_ms,
                pdf_base64=pdf_base64,
                log=log,
            )
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)


class CompileJobManager:
    def __init__(self, compile_service: LatexCompileService, project_root: Path) -> None:
        self.compile_service = compile_service
        self.project_root = project_root
        self.jobs: dict[str, CompileJob] = {}
        self.lock = Lock()
        self.artifacts_root = PROJECT_ROOT / ".build" / "jobs"
        self.artifacts_root.mkdir(parents=True, exist_ok=True)

    def start(self, entry: str) -> str:
        job_id = uuid.uuid4().hex
        job = CompileJob(id=job_id, status="running", log="", entry=entry)
        with self.lock:
            self.jobs[job_id] = job

        def runner() -> None:
            artifact_dir = (self.artifacts_root / job_id).resolve()
            if artifact_dir.exists():
                shutil.rmtree(artifact_dir, ignore_errors=True)
            artifact_dir.mkdir(parents=True, exist_ok=True)

            def append_log(chunk: str) -> None:
                with self.lock:
                    current = self.jobs.get(job_id)
                    if current:
                        current.log += chunk

            def save_artifact(out_dir: Path, tex_path: Path, project_root: Path) -> None:
                _ = tex_path
                _ = project_root
                for child in out_dir.iterdir():
                    target = artifact_dir / child.name
                    if child.is_file():
                        shutil.copy2(child, target)

            result = self.compile_service.compile_project_entry_stream(
                self.project_root,
                entry,
                on_log=append_log,
                on_artifact=save_artifact,
            )
            with self.lock:
                current = self.jobs.get(job_id)
                if not current:
                    return
                current.result = result
                current.status = "done" if result.ok else "failed"
                current.error = result.error
                current.artifact_dir = str(artifact_dir)

        Thread(target=runner, daemon=True).start()
        return job_id

    def get(self, job_id: str) -> Optional[CompileJob]:
        with self.lock:
            return self.jobs.get(job_id)

    def get_pdf_path(self, job_id: str) -> Optional[Path]:
        job = self.get(job_id)
        if not job or not job.artifact_dir:
            return None
        candidate = Path(job.artifact_dir) / f"{Path(job.entry).stem}.pdf"
        if candidate.exists():
            return candidate
        return None

    def reverse_lookup(self, job_id: str, page: int, x: float, y: float) -> dict[str, Any]:
        job = self.get(job_id)
        if not job or not job.artifact_dir:
            raise ValueError("Job artifact not found")
        artifact_dir = Path(job.artifact_dir)
        pdf_path = artifact_dir / f"{Path(job.entry).stem}.pdf"
        synctex = artifact_dir / f"{Path(job.entry).stem}.synctex.gz"
        if not pdf_path.exists() or not synctex.exists():
            raise ValueError("SyncTeX artifact not found")

        synctex_cmd = shutil.which("synctex")
        if not synctex_cmd and os.name == "nt":
            root = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64"
            p = root / "synctex.exe"
            if p.exists():
                synctex_cmd = str(p)
        if not synctex_cmd:
            raise ValueError("synctex executable not found")

        query = f"{page}:{x:.2f}:{y:.2f}:{pdf_path}"
        proc = subprocess.run(
            [synctex_cmd, "edit", "-o", query],
            capture_output=True,
            text=False,
            cwd=self.project_root,
            timeout=10,
            check=False,
        )
        output = LatexCompileService._decode_output(proc.stdout) + "\n" + LatexCompileService._decode_output(proc.stderr)
        source = ""
        line_no = 1
        for raw_line in output.splitlines():
            if raw_line.startswith("Input:"):
                source = raw_line.split(":", 1)[1].strip()
            elif raw_line.startswith("Line:"):
                try:
                    line_no = int(raw_line.split(":", 1)[1].strip())
                except ValueError:
                    pass
        if not source:
            raise ValueError("No source mapping found")
        src_path = Path(source)
        if src_path.is_absolute():
            try:
                rel = src_path.resolve().relative_to(self.project_root.resolve()).as_posix()
            except ValueError:
                rel = src_path.name
        else:
            rel = src_path.as_posix()
        return {"path": rel, "line": line_no}


class LatexEditorHandler(BaseHTTPRequestHandler):
    compile_service = LatexCompileService(timeout_seconds=int(os.getenv("LATEX_COMPILE_TIMEOUT", "120")))
    project_manager = ProjectManager(PROJECTS_ROOT / DEFAULT_PROJECT_NAME)
    project_manager.ensure_bootstrap()
    compile_jobs = CompileJobManager(compile_service, project_manager.root)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)

        if parsed.path in ["/", "/index.html"]:
            self._serve_static("index.html")
            return
        if parsed.path == "/api/health":
            self._send_json({"ok": True, "message": "healthy"}, HTTPStatus.OK)
            return
        if parsed.path == "/api/project/tree":
            tree = self.project_manager.build_tree()
            self._send_json(
                {
                    "ok": True,
                    "project": DEFAULT_PROJECT_NAME,
                    "entry": "main.tex",
                    "tree": tree,
                },
                HTTPStatus.OK,
            )
            return
        if parsed.path == "/api/project/file":
            query = parse_qs(parsed.query)
            rel_path = query.get("path", [""])[0]
            try:
                content = self.project_manager.read_file(rel_path)
            except FileNotFoundError:
                self._send_json({"ok": False, "error": "File not found"}, HTTPStatus.NOT_FOUND)
                return
            except ValueError as exc:
                err = str(exc)
                if "Binary file" in err:
                    self._send_json({"ok": False, "error": err}, HTTPStatus.BAD_REQUEST)
                else:
                    self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "path": rel_path, "content": content}, HTTPStatus.OK)
            return
        if parsed.path == "/api/project/compile-status":
            query = parse_qs(parsed.query)
            job_id = query.get("job_id", [""])[0]
            if not job_id:
                self._send_json({"ok": False, "error": "Missing job_id"}, HTTPStatus.BAD_REQUEST)
                return
            job = self.compile_jobs.get(job_id)
            if not job:
                self._send_json({"ok": False, "error": "Job not found"}, HTTPStatus.NOT_FOUND)
                return
            result_payload = None
            if job.result:
                result_payload = {
                    "ok": job.result.ok,
                    "engine": job.result.engine,
                    "compile_ms": job.result.compile_ms,
                    "pdf_base64": job.result.pdf_base64,
                    "log": job.result.log,
                    "error": job.result.error,
                }
            self._send_json(
                {
                    "ok": True,
                    "job_id": job.id,
                    "status": job.status,
                    "log": job.log,
                    "error": job.error,
                    "entry": job.entry,
                    "result": result_payload,
                },
                HTTPStatus.OK,
            )
            return
        if parsed.path == "/api/project/compiled-pdf":
            query = parse_qs(parsed.query)
            job_id = query.get("job_id", [""])[0]
            if not job_id:
                self.send_error(HTTPStatus.BAD_REQUEST, "Missing job_id")
                return
            pdf_path = self.compile_jobs.get_pdf_path(job_id)
            if not pdf_path:
                self.send_error(HTTPStatus.NOT_FOUND, "PDF not found")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(pdf_path.read_bytes())
            return

        static_path = parsed.path.lstrip("/")
        self._serve_static(static_path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        payload = self._read_json_body()
        if payload is None:
            self._send_json({"ok": False, "error": "Invalid JSON body"}, HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/compile":
            source = payload.get("source", "")
            if not isinstance(source, str):
                self._send_json({"ok": False, "error": "Field 'source' must be a string"}, HTTPStatus.BAD_REQUEST)
                return
            result = self.compile_service.compile_source(source)
            self._send_compile_result(result)
            return

        if parsed.path == "/api/project/file":
            rel_path = payload.get("path", "")
            content = payload.get("content", "")
            if not isinstance(rel_path, str) or not isinstance(content, str):
                self._send_json({"ok": False, "error": "Invalid payload"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                self.project_manager.write_file(rel_path, content)
            except ValueError:
                self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True}, HTTPStatus.OK)
            return

        if parsed.path == "/api/project/create-file":
            rel_path = payload.get("path", "")
            if not isinstance(rel_path, str) or not rel_path.strip():
                self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                self.project_manager.create_file(rel_path)
            except ValueError:
                self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            except FileExistsError:
                self._send_json({"ok": False, "error": "Path already exists"}, HTTPStatus.CONFLICT)
                return
            self._send_json({"ok": True}, HTTPStatus.OK)
            return

        if parsed.path == "/api/project/create-folder":
            rel_path = payload.get("path", "")
            if not isinstance(rel_path, str) or not rel_path.strip():
                self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                self.project_manager.create_folder(rel_path)
            except ValueError:
                self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            except FileExistsError:
                self._send_json({"ok": False, "error": "Path already exists"}, HTTPStatus.CONFLICT)
                return
            self._send_json({"ok": True}, HTTPStatus.OK)
            return

        if parsed.path == "/api/project/delete":
            rel_path = payload.get("path", "")
            if not isinstance(rel_path, str) or not rel_path.strip():
                self._send_json({"ok": False, "error": "Invalid path"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                self.project_manager.delete_node(rel_path)
            except ValueError:
                self._send_json({"ok": False, "error": "Invalid delete target"}, HTTPStatus.BAD_REQUEST)
                return
            except FileNotFoundError:
                self._send_json({"ok": False, "error": "Path not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True}, HTTPStatus.OK)
            return

        if parsed.path == "/api/project/compile":
            entry = payload.get("entry", "main.tex")
            if not isinstance(entry, str):
                self._send_json({"ok": False, "error": "Field 'entry' must be a string"}, HTTPStatus.BAD_REQUEST)
                return
            result = self.compile_service.compile_project_entry(self.project_manager.root, entry)
            self._send_compile_result(result)
            return

        if parsed.path == "/api/project/compile-start":
            entry = payload.get("entry", "main.tex")
            if not isinstance(entry, str):
                self._send_json({"ok": False, "error": "Field 'entry' must be a string"}, HTTPStatus.BAD_REQUEST)
                return
            job_id = self.compile_jobs.start(entry)
            self._send_json({"ok": True, "job_id": job_id, "status": "running"}, HTTPStatus.OK)
            return

        if parsed.path == "/api/project/import":
            files = payload.get("files", [])
            if not isinstance(files, list):
                self._send_json({"ok": False, "error": "Field 'files' must be a list"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                normalized: list[dict[str, str]] = []
                for item in files:
                    if not isinstance(item, dict):
                        continue
                    rel_path = item.get("path", "")
                    content_base64 = item.get("content_base64", "")
                    if not isinstance(rel_path, str) or not isinstance(content_base64, str):
                        continue
                    normalized.append({"path": rel_path, "content_base64": content_base64})
                self.project_manager.import_project_files(normalized)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"Import failed: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            self._send_json({"ok": True}, HTTPStatus.OK)
            return

        if parsed.path == "/api/project/reverse-search":
            job_id = payload.get("job_id", "")
            page = payload.get("page", 1)
            x = payload.get("x", 0)
            y = payload.get("y", 0)
            if not isinstance(job_id, str) or not job_id:
                self._send_json({"ok": False, "error": "Missing job_id"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                page_i = int(page)
                x_f = float(x)
                y_f = float(y)
                mapped = self.compile_jobs.reverse_lookup(job_id, page_i, x_f, y_f)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "path": mapped["path"], "line": mapped["line"]}, HTTPStatus.OK)
            return

        self._send_json({"ok": False, "error": "Not Found"}, HTTPStatus.NOT_FOUND)

    def _read_json_body(self) -> Optional[dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8"))
            if isinstance(payload, dict):
                return payload
        except (ValueError, json.JSONDecodeError):
            return None
        return None

    def _send_compile_result(self, result: CompileResult) -> None:
        status = HTTPStatus.OK if result.ok else HTTPStatus.UNPROCESSABLE_ENTITY
        self._send_json(
            {
                "ok": result.ok,
                "engine": result.engine,
                "compile_ms": result.compile_ms,
                "pdf_base64": result.pdf_base64,
                "log": result.log,
                "error": result.error,
            },
            status,
        )

    def _serve_static(self, filename: str) -> None:
        safe_path = (STATIC_DIR / filename).resolve()
        if not str(safe_path).startswith(str(STATIC_DIR.resolve())) or not safe_path.exists() or not safe_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return

        content_type, _ = mimetypes.guess_type(str(safe_path))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(safe_path.read_bytes())

    def _send_json(self, data: dict[str, Any], status: HTTPStatus) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string: str, *args: Any) -> None:
        return


def run_server() -> None:
    host = os.getenv("LATEX_EDITOR_HOST", "127.0.0.1")
    port = int(os.getenv("LATEX_EDITOR_PORT", "8000"))
    server = ThreadingHTTPServer((host, port), LatexEditorHandler)
    print(f"LaTeX editor server running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped by user.")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()

