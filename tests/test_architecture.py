"""The shape of the code, checked on each test run so that it stays this way.

CLAUDE.md explains each rule. When a test here fails, fix the code. Change a
rule only on purpose, here and in CLAUDE.md together.
"""

import ast
import functools
import re
import subprocess
import sys
import unittest
from pathlib import Path

from support import ROOT

from hausmeister import LAYERS

SRC = ROOT / "src" / "hausmeister"
MAX_LINES = 400  # a module that grows past this wants to be split
NO_TIMEOUT = "# no timeout:"


def modules() -> dict[str, Path]:
    return {p.stem: p for p in sorted(SRC.glob("*.py")) if p.stem != "__init__"}


@functools.cache
def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(), str(path))


def imports(module: ast.Module) -> list[tuple[ast.stmt, str]]:
    """(statement, imported module) for each import."""
    found: list[tuple[ast.stmt, str]] = []
    for node in ast.walk(module):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.append((node, node.module))
        elif isinstance(node, ast.Import):
            found += [(node, alias.name) for alias in node.names]
    return found


def imported_modules(module: ast.Module) -> list[str]:
    return [name for _, name in imports(module)]


def hausmeister_imports(module: ast.Module) -> list[tuple[ast.stmt, str]]:
    """(statement, module of hausmeister) for each import of the package."""
    return [(node, name.partition(".")[2]) for node, name in imports(module) if name.split(".")[0] == "hausmeister"]


class LayersTest(unittest.TestCase):
    def test_every_module_is_in_layers(self):
        self.assertEqual(
            sorted(modules()), sorted(LAYERS), "add the new module to LAYERS in src/hausmeister/__init__.py"
        )

    def test_imports_go_down(self):
        """A module imports only modules above it in LAYERS, so that the
        dependencies have no cycles and each layer can be read on its own."""
        for name, path in modules().items():
            for node, target in hausmeister_imports(tree(path)):
                with self.subTest(module=name, imports=target):
                    self.assertIn(target, LAYERS, f"{path.name}:{node.lineno}: import a module, not the package")
                    self.assertLess(
                        LAYERS.index(target),
                        LAYERS.index(name),
                        f"{path.name}:{node.lineno} imports {target}, which comes after {name} in LAYERS. "
                        "Move the shared code down into a lower module, or pass it in as a parameter.",
                    )

    def test_no_relative_imports(self):
        for name, path in modules().items():
            for node in ast.walk(tree(path)):
                if isinstance(node, ast.ImportFrom):
                    with self.subTest(module=name, line=node.lineno):
                        self.assertEqual(node.level, 0, "write from hausmeister.x import y")


class SelfUpdateSafetyTest(unittest.TestCase):
    def test_no_imports_inside_functions(self):
        """The self-update checks out new files under the running process.
        Everything must be imported at the start, or an old process could load
        a module of the new release."""
        for name, path in modules().items():
            for function in ast.walk(tree(path)):
                if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                imports = [n.lineno for n in ast.walk(function) if isinstance(n, ast.Import | ast.ImportFrom)]
                with self.subTest(module=name, function=function.name):
                    self.assertEqual(imports, [], "import at the top of the module")

    def test_launcher(self):
        """hausmeister.py is started by its path from the symlink, tmux and old
        versions. It stays small and only calls cli.main."""
        text = (ROOT / "hausmeister.py").read_text()
        self.assertLessEqual(len(text.splitlines()), 25)
        self.assertIn("from hausmeister.cli import main", text)
        self.assertIn("sys.dont_write_bytecode = True", text)


class StandardLibraryOnlyTest(unittest.TestCase):
    def test_imports(self):
        """No dependencies: the core runs with the Python of the distribution."""
        for name, path in [*modules().items(), ("hausmeister.py", ROOT / "hausmeister.py")]:
            for imported in imported_modules(tree(path)):
                with self.subTest(module=name, imports=imported):
                    self.assertTrue(imported.split(".")[0] in {"hausmeister", *sys.stdlib_module_names})


class NeverHangTest(unittest.TestCase):
    def test_subprocess_run_has_a_timeout(self):
        """docs/design.md: never hang. Each subprocess.run has a timeout, or a comment
        `# no timeout: why` on its line, e.g. for the sudo password prompt."""
        for name, path in modules().items():
            lines = path.read_text().splitlines()
            for node in ast.walk(tree(path)):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "run"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "subprocess"
                ):
                    continue
                with self.subTest(module=name, line=node.lineno):
                    has_timeout = any(k.arg == "timeout" for k in node.keywords)
                    marked = any(NO_TIMEOUT in line for line in lines[node.lineno - 1 : node.end_lineno])
                    self.assertTrue(has_timeout or marked, f"{path.name}:{node.lineno}: add timeout=")


class ReadableTest(unittest.TestCase):
    def test_docstrings(self):
        """Each module says what it is for, and where new code of its kind goes."""
        for name, path in modules().items():
            module = tree(path)
            with self.subTest(module=name):
                self.assertTrue(ast.get_docstring(module), "add a module docstring")
            for node in module.body:
                if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                    with self.subTest(module=name, cls=node.name):
                        self.assertTrue(ast.get_docstring(node), "add a class docstring")

    def test_size(self):
        for name, path in modules().items():
            with self.subTest(module=name):
                self.assertLessEqual(len(path.read_text().splitlines()), MAX_LINES, "split the module")

    def test_agent_files(self):
        """The report of the wrap-up skill: no agent file is too long, names a
        file or a function that does not exist, or shouts."""
        report = ROOT / ".claude" / "skills" / "wrap-up" / "scripts" / "agent_files_report.py"
        proc = subprocess.run([sys.executable, str(report)], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_claude_md_lists_the_modules_in_layer_order(self):
        """The map in CLAUDE.md is the first thing an agent reads. It must not
        drift from the code."""
        text = (ROOT / "CLAUDE.md").read_text()
        listed = re.findall(r"^\| `(\w+)\.py` \|", text, re.MULTILINE)
        self.assertEqual(listed, list(LAYERS), "update the module table in CLAUDE.md")

    def test_tests_import_support_first(self):
        """support puts src/ on sys.path. ruff keeps it above hausmeister."""
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            module = tree(path)
            support = [
                n.lineno
                for n in module.body
                if (isinstance(n, ast.ImportFrom) and n.module == "support")
                or (isinstance(n, ast.Import) and any(a.name == "support" for a in n.names))
            ]
            ours = [node.lineno for node, _ in hausmeister_imports(module)]
            if ours:
                with self.subTest(test=path.name):
                    self.assertTrue(support and support[0] < min(ours), "import support before hausmeister")


if __name__ == "__main__":
    unittest.main()
