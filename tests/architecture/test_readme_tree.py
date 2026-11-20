"""The README's project tree names every module and package of the service and the evals, and
nothing that no longer exists: a change that adds, moves or removes a module updates it."""

import re
from pathlib import Path

from tests.architecture.source_tree import REPOSITORY_ROOT, evals_modules, python_modules

_TREE = re.compile(r"## Project structure\n+```text\n(.*?)\n```", re.DOTALL)
_NAME = re.compile(r"[\w.-]+/|\.?[\w-]+\.(?:py|toml|json)\b")


def _tree() -> str:
    found = _TREE.search((REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8"))
    assert found is not None, "README.md has no '## Project structure' tree"
    return found.group(1)


def _documented(path: Path) -> list[str]:
    """The names the tree must show for a module: its file and every folder it sits in."""
    parts = path.relative_to(REPOSITORY_ROOT).parts
    folders = [f"{part}/" for part in parts[1:-1] if part != "voice_call_agent"]
    return [*folders, *([] if path.name == "__init__.py" else [path.name])]


def test_the_tree_names_every_module_and_package() -> None:
    named = set(_NAME.findall(_tree()))
    missing = {
        name for path in [*python_modules(), *evals_modules()] for name in _documented(path)
    } - named
    assert missing == set()


def test_every_file_the_tree_names_exists() -> None:
    files = {path.name for path in REPOSITORY_ROOT.rglob("*") if path.is_file()}
    files |= {path.name for path in REPOSITORY_ROOT.glob(".*") if path.is_file()}
    named_files = {name for name in _NAME.findall(_tree()) if not name.endswith("/")}
    assert named_files - files == set()
