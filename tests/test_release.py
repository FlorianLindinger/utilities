"""Run release.bat in a throwaway repository with a fake GitHub CLI and profile export."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = '{\n  // editor\n  "editor.fontSize": 14\n}\n'
EXPORTER = """import json, sys
from pathlib import Path
source = Path(__file__).parents[1] / "output" / "user_settings.json"
payload = json.dumps({"settings": source.read_text(encoding="utf-8")})
Path(sys.argv[2]).write_text(json.dumps({"name": "Default", "settings": payload}), encoding="utf-8")
"""
# A function named gh.exe replaces the program, so nothing can reach GitHub.
RUN_PAYLOAD = r"""
function gh.exe {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'repo') { return 'owner/repo' }
    if ($args[1] -eq 'create') {
        foreach ($item in $args) {
            if (Test-Path -LiteralPath $item -PathType Leaf) { Copy-Item -LiteralPath $item $env:FAKE_GH }
        }
    }
    ($args -join ' ') | Add-Content -LiteralPath (Join-Path $env:FAKE_GH 'calls.txt')
}
$text = [IO.File]::ReadAllText($env:UTILITIES_RELEASE_SCRIPT)
& ([scriptblock]::Create(($text -split '(?m)^# POWERSHELL_PAYLOAD\r?$', 2)[1]))
"""


@unittest.skipUnless(sys.platform == "win32", "requires Windows PowerShell")
class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="release test ", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name).resolve()
        self.repo, self.remote = folder / "repo", folder / "remote.git"
        self.gh, self.temp = folder / "gh", folder / "temp"
        self.gh.mkdir()
        self.temp.mkdir()
        helper = self.repo / "vscode_related" / "helper"
        helper.mkdir(parents=True)
        shutil.copy(ROOT / "vscode_related" / "helper" / "check_local_paths.py", helper)
        shutil.copy(ROOT / "release.bat", self.repo)
        self.write("vscode_related/helper/export_synced_vscode_profile.py", EXPORTER)
        self.write("vscode_related/output/user_settings.json", SETTINGS)
        for name in ("python_related/good_pyrefly_settings.toml", "python_related/good_Ruff_settings.toml",
                     "vscode_related/.vscode/extensions.json", "python_related/create_python_env.bat"):
            self.write(name, "content\n")
        self.write("run_tests.bat", "@exit /b 0\n")
        self.write("CHANGELOG.md", "# Changelog\n\n## unreleased\n\n- New thing.\n\n## v1.0 - 2020-01-01\n\n- Old thing.\n")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.remote], check=True)
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("core.autocrlf", "false"),
                           ("commit.gpgsign", "false"), ("core.hooksPath", str(folder / "no hooks"))):
            self.git("config", key, value)
        self.git("remote", "add", "origin", str(self.remote))
        self.commit()
        self.git("tag", "v1.0")
        self.git("push", "-q", "-u", "origin", "main", "v1.0")

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def release(self, version="minor", option=""):
        env = {**os.environ, "FAKE_GH": str(self.gh), "TEMP": str(self.temp), "TMP": str(self.temp),
               "UTILITIES_RELEASE_SCRIPT": str(self.repo / "release.bat"), "UTILITIES_RELEASE_ROOT": f"{self.repo}\\",
               "UTILITIES_RELEASE_TAG": version, "UTILITIES_RELEASE_DRY_RUN": option, "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", RUN_PAYLOAD],
            env=env, capture_output=True, text=True, encoding="oem", timeout=120, check=False,
        )
        self.assertEqual(list(self.temp.glob("utilities-release-*")), [], "temporary files were left behind")
        return result

    def calls(self):
        path = self.gh / "calls.txt"
        return path.read_text(encoding="utf-8-sig") if path.exists() else ""

    def assert_nothing_published(self, result, message):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, " ".join(result.stderr.split()))
        self.assertNotIn("release create", self.calls())
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0],
                         self.git("rev-parse", "origin/main"))

    def test_publishes_files_and_changelog_notes(self):
        result = self.release()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        head = self.git("rev-parse", "HEAD")
        self.assertIn(f"## v1.1 - {date.today().isoformat()}\n\n- New thing.",
                      (self.repo / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0], head)
        self.assertEqual(self.git("show", "--format=%s", "--name-only", "HEAD").split("\n\n"),
                         ["Release utilities v1.1", "CHANGELOG.md"])
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIn(f"--target {head}", self.calls())
        self.assertIn("release edit v1.1 --repo owner/repo --draft=false", self.calls())
        self.assertEqual((self.gh / "notes.md").read_text(encoding="utf-8"), "- New thing.")
        settings = (self.gh / "user_settings.json").read_text(encoding="utf-8")
        self.assertEqual(settings, SETTINGS)
        profile = json.loads((self.gh / "vscode_profile.code-profile").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(profile["settings"])["settings"], settings)
        self.assertEqual(len(list(self.gh.iterdir())), 8)  # six files, notes and calls

    def test_dry_run_changes_nothing(self):
        before = self.git("rev-parse", "HEAD")
        result = self.release(option="--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("- New thing.", result.stdout)
        self.assertEqual((self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.calls()),
                         (before, "", ""))

    def test_a_dated_section_needs_no_commit(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## v1.1 - 2020-02-02\n\n- Dated thing.\n")
        self.commit()
        self.git("push", "-q")
        before = self.git("rev-parse", "HEAD")
        result = self.release("v1.1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual((self.gh / "notes.md").read_text(encoding="utf-8"), "- Dated thing.")

    def test_problems_stop_the_release(self):
        with self.subTest("existing version"):
            self.assert_nothing_published(self.release("v1.0"), "v1.0 already exists")
        with self.subTest("failed tests"):
            self.write("run_tests.bat", "@exit /b 1\n")
            self.assert_nothing_published(self.release(), "Tests failed")
            self.write("run_tests.bat", "@exit /b 0\n")
        for path, shown in (("D:\\Users\\someone\\tool", "D:/Users/someone"), (str(self.repo), self.repo.as_posix())):
            with self.subTest("local path", path=path):
                self.write("vscode_related/output/user_settings.json", json.dumps({"tool": path}))
                self.assert_nothing_published(self.release(), "user_settings.json contains a path of this computer")
                self.assertIn(shown, self.release().stderr)
        self.git("checkout", "-q", ".")
        with self.subTest("uncommitted changelog"):
            self.write("CHANGELOG.md", "## unreleased\n\n- Draft.\n")
            self.assert_nothing_published(self.release(), "uncommitted changes")
        with self.subTest("unpushed commit"):
            self.commit()
            self.assert_nothing_published(self.release(), "differs from GitHub")


if __name__ == "__main__":
    unittest.main()
