"""scripts/install.sh, the one-liner of the README. It runs with a temporary
HOME and clones a temporary repository instead of GitHub."""

import os
import subprocess
from pathlib import Path

from support import ROOT, write

from test_self_update import GitTestCase, describe, git

INSTALL = ROOT / "scripts" / "install.sh"


class InstallTest(GitTestCase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.dir = self.home / ".local" / "share" / "hausmeister"
        self.link = self.home / ".local" / "bin" / "hausmeister"

    def install(self, origin, path=None):
        env = os.environ | {"HOME": str(self.home), "HAUSMEISTER_URL": str(origin)}
        if path is not None:
            env["PATH"] = f"{path}:{env['PATH']}"
        # stdin as with curl | bash: the script must not read it.
        return subprocess.run(
            ["bash", "-s"], input=INSTALL.read_text(), env=env, capture_output=True, text=True, timeout=60
        )

    def test_clones_the_newest_tag_and_links(self):
        origin = self.make_origin(["v0.9.0", "v0.10.0"])
        proc = self.install(origin, path=self.home / ".local" / "bin")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(describe(self.dir), "v0.10.0")
        on_branch = subprocess.run(["git", "-C", str(self.dir), "symbolic-ref", "-q", "HEAD"], timeout=10)
        self.assertNotEqual(on_branch.returncode, 0, "detached, or the self-update skips")
        self.assertEqual(self.link.readlink(), self.dir / "hausmeister.py")
        self.assertEqual(
            proc.stdout,
            f"Installed hausmeister v0.10.0 in {self.dir}.\nLinked {self.link}.\nNow run: hausmeister update\n",
        )

    def test_not_in_path(self):
        proc = self.install(self.make_origin(["v0.1.0"]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        bin_dir = self.link.parent
        self.assertIn(f"{bin_dir} is not in your PATH. Add it, or run: {self.link} update\n", proc.stdout)

    def test_again_keeps_the_clone(self):
        origin = self.make_origin(["v0.1.0"])
        self.install(origin)
        self.link.unlink()
        work = self.tmp / "work"
        write(work / "hausmeister.py", "# v0.2.0\n")
        git(work, "commit", "-q", "-am", "v0.2.0")
        git(work, "tag", "v0.2.0")
        git(work, "push", "-q", "--tags", str(origin))
        proc = self.install(origin)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith(f"Kept the clone in {self.dir}.\n"))
        self.assertEqual(describe(self.dir), "v0.1.0", "the self-update updates, not the install")
        self.assertEqual(self.link.readlink(), self.dir / "hausmeister.py")

    def test_no_tag(self):
        proc = self.install(self.make_origin([]))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("has no v* tag.", proc.stderr)
        self.assertFalse(self.link.exists())

    def test_file_in_place_of_the_link(self):
        write(self.link, "mine\n")
        proc = self.install(self.make_origin(["v0.1.0"]))
        self.assertEqual(proc.returncode, 1)
        self.assertIn(f"{self.link} is there, but it is not a link.", proc.stderr)
        self.assertEqual(self.link.read_text(), "mine\n")

    def test_folder_that_is_not_a_clone(self):
        self.dir.mkdir(parents=True)
        proc = self.install(self.make_origin(["v0.1.0"]))
        self.assertEqual(proc.returncode, 1)
        self.assertIn(f"{self.dir} is there, but it is not a git clone.", proc.stderr)

    def test_readme_shows_the_one_liner(self):
        url = "https://raw.githubusercontent.com/martinus/hausmeister/main/scripts/install.sh"
        line = f"curl -fsSL {url} | bash"
        self.assertIn(line, (ROOT / "README.md").read_text())
        self.assertIn(line, INSTALL.read_text())
        self.assertTrue(Path(INSTALL).stat().st_mode & 0o100, "executable")
