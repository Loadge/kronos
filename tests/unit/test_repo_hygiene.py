"""Repository rules that are cheap to enforce and expensive to forget.

* The code never mentions phase numbers — managerial detail lives in ``docs/``.
* The ORM models and the Alembic migrations describe the same schema: running every
  migration on an empty database must leave nothing for autogenerate to add.
* No file mixes line endings (the repo is CRLF, a few scripts are deliberately LF).
* Every third-party package the code imports is declared: the server's in ``requirements.txt``
  (the only file the runtime image installs), the tests' and tools' in ``requirements-dev.txt``.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from app.database import Base
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from alembic import command

REPO = Path(__file__).resolve().parents[2]
CODE_DIRS = ("backend", "alembic", "tests", "bin")
CODE_SUFFIXES = {".py", ".js", ".css", ".html", ".sh", ".toml", ".ini", ".mako"}


def _code_files():
    for d in CODE_DIRS:
        for p in (REPO / d).rglob("*"):
            if (
                p.suffix in CODE_SUFFIXES
                and "vendor" not in p.parts
                and "__pycache__" not in p.parts
            ):
                yield p


class TestPhaseNumbersStayInDocs:
    def test_no_phase_numbers_in_code(self):
        pattern = re.compile(r"\bPhase \d+")
        offenders = []
        for p in _code_files():
            if p == Path(__file__):
                continue
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{p.relative_to(REPO)}:{i}: {line.strip()}")
        assert not offenders, "phase numbers belong in docs/, not in code:\n" + "\n".join(offenders)


class TestLineEndings:
    def test_no_file_mixes_line_endings(self):
        mixed = []
        for p in _code_files():
            raw = p.read_bytes()
            crlf = raw.count(b"\r\n")
            lf = raw.count(b"\n") - crlf
            if crlf and lf:
                mixed.append(f"{p.relative_to(REPO)} ({crlf} CRLF, {lf} LF)")
        assert not mixed, "mixed line endings:\n" + "\n".join(mixed)


class TestMigrationsMatchModels:
    def test_upgrade_head_matches_metadata(self):
        """Apply every migration to a fresh in-memory database and diff against the models.

        Alembic runs in-process on a connection the test owns (``config.attributes``,
        the documented hand-over), so no interpreter is spawned and no file is written.
        """
        engine = create_engine("sqlite://", poolclass=StaticPool)
        try:
            with engine.connect() as conn:
                cfg = Config(str(REPO / "alembic.ini"))
                cfg.set_main_option("script_location", str(REPO / "alembic"))
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                ctx = MigrationContext.configure(conn)
                diff = compare_metadata(ctx, Base.metadata)
        finally:
            engine.dispose()
        assert diff == [], "models and migrations differ — write a migration:\n" + "\n".join(
            str(d) for d in diff
        )


class TestDependenciesAreDeclared:
    """An import that works only because something else happened to install it breaks the day
    that something goes (``PIL`` came in through a Playwright plugin, never declared)."""

    LOCAL = {"app", "tests", "seed"}
    # import name -> the distribution that provides it, where the two differ
    ALIASES = {"PIL": "pillow", "yaml": "pyyaml"}
    # imported directly but pinned by the framework that depends on them
    VIA = {"starlette": "fastapi", "pydantic": "fastapi"}
    # imported where no running Kronos can reach any more, so never installed: the file that
    # imports it, and why
    UNREACHABLE = {
        "cryptography": (
            "alembic/versions/0022_sealed_secret_and_token_scope.py",
            "its downgrade opens a secret sealed by the sign-in, which was withdrawn (0026): "
            "nothing seals one any more",
        ),
    }

    @staticmethod
    def _declared(*files: str) -> set[str]:
        names: set[str] = set()
        for name in files:
            for line in (REPO / name).read_text(encoding="utf-8").splitlines():
                line = line.split("#", 1)[0].strip()
                if not line or line.startswith("-"):
                    continue
                names.add(re.split(r"[\[<>=!~ ;]", line, maxsplit=1)[0].lower().replace("_", "-"))
        return names

    def _imports(self, *dirs: str) -> dict[str, str]:
        """Top-level third-party module -> the first file importing it (inside functions too)."""
        found: dict[str, str] = {}
        for d in dirs:
            for p in sorted((REPO / d).rglob("*.py")):
                if "__pycache__" in p.parts:
                    continue
                for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        mods = [a.name for a in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                        mods = [node.module]
                    else:
                        continue
                    for mod in mods:
                        top = mod.split(".")[0]
                        if (
                            top in sys.stdlib_module_names
                            or top in self.LOCAL
                            or top == "__future__"
                        ):
                            continue
                        found.setdefault(top, str(p.relative_to(REPO)))
        return found

    def _missing(self, imports: dict[str, str], declared: set[str]) -> list[str]:
        missing = []
        for mod, where in sorted(imports.items()):
            if self.UNREACHABLE.get(mod, (None,))[0] == where.replace("\\", "/"):
                continue
            dist = self.VIA.get(mod, self.ALIASES.get(mod, mod)).lower().replace("_", "-")
            if dist not in declared:
                missing.append(f"{mod} (as {dist!r}, first imported in {where})")
        return missing

    def test_the_server_needs_only_requirements_txt(self):
        missing = self._missing(
            self._imports("backend", "alembic"), self._declared("requirements.txt")
        )
        assert not missing, "add to requirements.txt:\n" + "\n".join(missing)

    def test_tests_and_tools_are_covered_by_the_dev_requirements(self):
        declared = self._declared("requirements.txt", "requirements-dev.txt")
        missing = self._missing(self._imports("tests", "bin"), declared)
        assert not missing, "add to requirements-dev.txt:\n" + "\n".join(missing)
