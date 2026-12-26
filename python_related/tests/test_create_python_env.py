"""Check version selection, shortcuts, CUDA selection, and package terminal input."""
import ast
import contextlib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import unittest
import uuid
import venv
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import Mock, patch

if sys.platform == "win32":
    import winreg

SOURCE = Path(__file__).resolve().parents[1] / "create_python_env.bat"


@unittest.skipUnless(sys.platform == "win32", "requires Windows cmd.exe")
class PythonVersionSelectionTests(unittest.TestCase):
    def test_selects_existing_python_or_creation_default(self):
        source = SOURCE.read_text(encoding="ascii")
        setup = source.split("\n:: A reused environment", 1)[0]
        routines = source[source.index("\n:process_args\n"):source.index("\n# BEGIN ENV SETTINGS\n")]
        stubs = {
            "read_python_version": 'set "%~2=3.12.9"',
            "ensure_uv_tool": "echo(UV_READY",
            "find_installed_python": (
                'echo(PYTHON_LOOKUP\n'
                'set "version=!python_install_request!.0"\n'
                'set "python_exe=unused"'
            ),
            "create_venv": "echo(CREATE=!version!",
        }
        for label, body in stubs.items():
            routines = re.sub(
                rf"\n:{label}\n.*?(?=\n:[^:\n])",
                lambda _: f"\n:{label}\n{body}\nexit /b 0\n",
                routines,
                flags=re.S,
            )
        with TemporaryDirectory() as temp:
            root = Path(temp)
            existing = root / "existing"
            scripts = existing / "Scripts"
            scripts.mkdir(parents=True)
            (scripts / "python.exe").touch()
            ordinary = root / "ordinary"
            ordinary.mkdir()
            marker = ordinary / "keep.txt"
            marker.write_text("keep this file", encoding="ascii")
            probe = root / "probe.cmd"
            probe.write_text(
                setup + "\nexit /b 0\n" + routines + "\n:fail\nexit /b 2\n",
                encoding="ascii",
            )
            lock = root / "requirements.lock.txt"
            lock.write_text("# Python 3.12.9\nnumpy==2.0\n", encoding="ascii")
            plain = root / "requirements.txt"
            plain.write_text("numpy\n# Python 3.12.9\n", encoding="ascii")
            for path, version_flag, expected, status in (
                (root / "copy", f' --copy-from "{lock}"', "CREATE=3.12.0", 0),
                (root / "copy", f' --copy-from "{lock}" --version 3.13', "CREATE=3.13.0", 0),
                (root / "copy", f' --copy-from "{plain}"', "CREATE=3.14.0", 0),
                (root / "copy", f' --copy-from "{root / "missing"}"', "does not exist", 2),
                (existing, "", "already exists with Python 3.12.9", 0),
                (existing, ' --version ""', "already exists with Python 3.12.9", 0),
                (existing, " --version 3.12", "already exists with Python 3.12.9", 0),
                (existing, " --version 3.12.9", "already exists with Python 3.12.9", 0),
                (existing, " --version 3.14", "Existing version:  3.12.9", 1),
                (existing, " --version 3.12.8", "Required version:  3.12.8", 1),
                (ordinary, ' --version ""', "does not contain Scripts\\python.exe", 1),
                (root / "new", ' --version ""', "CREATE=3.14.0", 0),
            ):
                with self.subTest(path=path.name, version_flag=version_flag):
                    result = subprocess.run(
                        f'cmd.exe /d /c .\\{probe.name} --path "{path}"{version_flag}',
                        cwd=root,
                        capture_output=True,
                        text=True,
                        stdin=subprocess.DEVNULL,
                        timeout=15,
                    )
                    output = result.stdout + result.stderr
                    self.assertIn(expected, output)
                    self.assertEqual(result.returncode, status, output)
                    if status:
                        self.assertNotIn("UV_READY", output)
                        self.assertNotIn("PYTHON_LOOKUP", output)
                        self.assertNotIn("Delete or empty", output)
            self.assertEqual(marker.read_text(encoding="ascii"), "keep this file")


@unittest.skipUnless(sys.platform == "win32", "requires Windows PowerShell")
class EnvironmentStatusTests(unittest.TestCase):
    def run_block(self, folder, calls):
        """Run calls after the window's helper functions and return the output lines."""
        source = SOURCE.read_text(encoding="ascii")
        block = source.split("# BEGIN ENV STATUS\n", 1)[1].split("# END ENV STATUS", 1)[0]
        script = folder / "status.ps1"
        script.write_text(f"{block}\n{calls}", encoding="utf-8-sig")
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()

    def test_describes_the_source_to_install_from(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "env" / "Lib" / "site-packages" / "tqdm-4.dist-info").mkdir(parents=True)
            files = {
                "env/pyvenv.cfg": "home = x\nversion_info = 3.12.9\n",
                "lock.txt": "# Python 3.14.1\nnumpy==2\n-e file:///C:/tool\n",
                "plain.txt": "# Tools\n# Python 3.9.1\nnumpy>=2  # fast\n\n--index-url https://example.com\n-r more.txt\n",
                "pyproject.toml": '[project]\nversion = "1.2.3"\nrequires-python = ">=3.11"\ndependencies = ["numpy"]\n',
                "poetry.toml": '[tool.poetry]\nname = "x"\n',
            }
            for name, text in files.items():
                (root / name).write_text(text, encoding="ascii")
            expected = {
                "env": "environment|3.12|Environment: Python 3.12, 1 package",
                "lock.txt": "lock|3.14|Saved environment: Python 3.14, 2 packages",
                "plain.txt": "requirements||Requirements file: 1 package and the files it includes",
                "pyproject.toml": "project||Project file: its dependencies are installed (needs Python >=3.11)",
                "poetry.toml": "||This file has no [project] section with packages.",
                ".": "||This folder is not a Python environment.",
                "missing.txt": "||This environment or file does not exist.",
            }
            calls = "".join(
                f"$s=& $describeSource '{root / name}'; $s.Kind + '|' + $s.Version + '|' + $s.Message;\n"
                for name in expected
            )
            self.assertEqual(self.run_block(root, calls), list(expected.values()))

    def test_detects_or_restores_choices(self):
        with TemporaryDirectory() as temp:
            env = Path(temp) / "env"
            site = env / "Lib" / "site-packages"
            for name in ("scikit_learn-1.9", "binreduce-0.0.7", "cupy_cuda13x-14.2", "comtypes-1.5", "tqdm-4"):
                (site / f"{name}.dist-info").mkdir(parents=True)
            (site / "binreduce-0.0.7.dist-info" / "direct_url.json").touch()
            (env / "pyvenv.cfg").touch()
            presets = {
                "basic": "tqdm rich", "science": '"scikit-learn>=1"', "gpu": "cupy-cuda",
                "physics": "git+https://gitlab.com/leberwurscht/binreduce.git",
                "apps": "\"comtypes; sys_platform == 'win32'\"",
            }
            setup = "".join(
                f"$env:def_profile_{name}='{text.replace(chr(39), chr(39) * 2)}';\n" for name, text in presets.items()
            )
            show = (
                f"$s=& $readSettings '{env}'; "
                "foreach ($n in $profileNames) { if ($s.profiles.$n.checked) { $n } };\n"
            )
            self.assertEqual(self.run_block(env, setup + show), ["science", "physics", "gpu", "apps"])
            self.assertEqual(
                self.run_block(env, f"(& $getInstalled '{env}' | Where-Object {{ $_.Local }}).Name;\n"
                                    f"& $findEnvironments '{temp}'"),
                ["binreduce", str(env)],
            )
            saved = {"profiles": {"basic": {"checked": True, "text": "rich"}}, "shortcuts": {}}
            (env / "setup_settings.json").write_text(json.dumps(saved), encoding="ascii")
            self.assertEqual(self.run_block(env, setup + show + "$s.profiles.basic.text"), ["basic", "rich"])
            (env / "setup_settings.json").write_text("{broken", encoding="ascii")
            self.assertEqual(len(self.run_block(env, setup + show)), 4)

    def test_reads_updates_from_uv(self):
        output = "Would install 2 packages`n - numpy==2.4.0`n + numpy==2.5.1`n + new-dependency==1.0`n"
        with TemporaryDirectory() as temp:
            self.assertEqual(self.run_block(Path(temp), f'& $parseUpdates "{output}"'), ["numpy 2.4.0 -> 2.5.1"])

    def test_describes_the_selected_path(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for name, config in (
                ("uv", "version_info = 3.12.9\n"),
                ("venv", "version = 3.12.9\n"),
                ("real", f"home = {Path(sys.base_prefix)}\nversion = {sys.version_info[0]}.{sys.version_info[1]}.999\n"),
                ("broken", f"home = {root / 'missing'}\nversion = 3.12.9\n"),
                ("unknown", ""),
                ("no config", None),
            ):
                (root / name / "Scripts").mkdir(parents=True)
                (root / name / "Scripts" / "python.exe").touch()
                if config is not None:
                    (root / name / "pyvenv.cfg").write_text(config, encoding="ascii")
            (root / "empty").mkdir()
            (root / "empty" / "desktop.ini").touch()
            (root / "file").touch()
            real_version = ".".join(map(str, sys.version_info[:3]))
            cases = (
                ("uv", "", "existing", "Python 3.12.9."),
                ("venv", "3.12", "existing", "Python 3.12.9."),
                ("venv", "3.1", "problem", "has Python 3.12.9, not 3.1."),
                ("venv", "3.12.8", "problem", "has Python 3.12.9, not 3.12.8."),
                ("real", "", "existing", f"Python {real_version}."),
                ("broken", "", "problem", "installation is missing"),
                ("unknown", "", "existing", "version is unknown"),
                ("no config", "", "problem", "not a virtual environment"),
                ("empty", "", "new", "Python 3.14."),
                ("not there", "3.13", "new", "Python 3.13."),
                (".", "", "problem", "not empty"),
                ("file", "", "problem", "is a file"),
                ("a&b", "", "problem", "cannot contain"),
                ("a|b", "", "problem", "cannot be read"),
            )
            calls = "".join(
                f"$s=& $getEnvStatus '{root / path}' '{version}'; Write-Output ($s.Kind + '|' + $s.Message);\n"
                for path, version, _, _ in cases
            )
            lines = self.run_block(root, f"$env:def_version='3.14';\n{calls}")
        self.assertEqual(len(lines), len(cases))
        for (path, version, kind, message), line in zip(cases, lines, strict=True):
            with self.subTest(path=path, version=version):
                self.assertTrue(line.startswith(f"{kind}|"), line)
                self.assertIn(message, line)


class CudaSelectionTests(unittest.TestCase):
    def setUp(self):
        source = SOURCE.read_text(encoding="ascii")
        start = source.index("def has_nvidia_gpu():")
        end = source.index("def run_install(", start)
        self.runner = Mock()
        self.say = Mock()
        self.module = ModuleType("cuda_helpers")
        self.namespace = self.module.__dict__
        self.namespace.update({
            "re": re, "subprocess": self.runner, "say": self.say, "RED": "",
            "NVIDIA_ONLY_PACKAGES": re.compile(
                r"^(cupy(-cuda(\d+x)?)?|nvmath-python)$"
            ),
        })
        self.runner.SubprocessError = subprocess.SubprocessError
        exec(compile(ast.parse(source[start:end]), str(SOURCE), "exec"), self.namespace)

    def select(self, major, specs):
        self.namespace["nvidia_cuda_major"] = lambda: major
        return self.namespace["choose_cupy_build"](specs)

    def test_auto_uses_detected_major_and_preserves_constraints(self):
        for major in (11, 12, 13):
            with self.subTest(major=major):
                self.assertEqual(self.select(major, ["cupy-cuda[ctk]>=13", "numpy"]),
                                 [f"cupy-cuda{major}x[ctk]>=13", "numpy"])
        self.assertIn("cupy-cuda12x", str(self.say.call_args_list))

    def test_explicit_build_is_preserved(self):
        self.assertEqual(self.select(13, ["cupy-cuda12x==13.6", "cupy-cuda11x"]),
                         ["cupy-cuda12x==13.6", "cupy-cuda11x"])

    def test_unknown_or_old_driver_skips_auto_only(self):
        for major in (None, 10):
            with self.subTest(major=major):
                self.assertEqual(self.select(major, ["cupy-cuda", "numpy", "cupy-cuda12x"]),
                                 ["numpy", "cupy-cuda12x"])

    def test_normalized_name_and_package_boundary(self):
        self.assertEqual(self.select(13, ["CuPy_CUDA", "cupy-cuda-helper"]),
                         ["cupy-cuda13x", "cupy-cuda-helper"])

    def test_driver_output(self):
        for label in ("CUDA Version", "CUDA UMD Version"):
            self.runner.run.return_value = Mock(returncode=0, stdout=f"{label}: 13.2")
            self.assertEqual(self.namespace["nvidia_cuda_major"](), 13)
        self.runner.run.return_value = Mock(returncode=1, stdout="CUDA Version: 13.2")
        self.assertIsNone(self.namespace["nvidia_cuda_major"]())

    def test_missing_driver(self):
        self.runner.run.side_effect = FileNotFoundError
        self.assertIsNone(self.namespace["nvidia_cuda_major"]())

    def test_no_gpu_skips_auto_and_explicit_packages(self):
        self.namespace["has_nvidia_gpu"] = lambda: False
        self.assertEqual(self.namespace["select_packages_for_hardware"](
            ["cupy-cuda", "cupy-cuda12x", "numpy"]), ["numpy"])

    def test_only_lock_files_are_installed_without_dependencies(self):
        source = SOURCE.read_text(encoding="ascii")
        code = source[source.index("# ---- Copying"):source.index("# ---- Files in the environment")]
        current = "{}.{}.{}".format(*sys.version_info[:3])
        self.runner.call.return_value = 0
        namespace = {
            "re": re, "sys": sys, "os": os, "Path": Path, "subprocess": self.runner, "RED": "", "RESET": "",
            "say": Mock(), "uv_works": lambda: True, "select_packages_for_hardware": lambda specs: specs,
        }
        exec(compile(code, str(SOURCE), "exec"), namespace)
        with TemporaryDirectory() as temp:
            file = Path(temp) / "requirements.txt"
            with patch.dict(os.environ, copy_from=str(file), PY_ENV_HELPER_RESULT_FILE=str(Path(temp) / "report")):
                file.write_text(f"# Python {current}\nnumpy==2.0\nuv==9\n", encoding="ascii")
                with self.assertRaises(SystemExit) as finished:
                    namespace["copy_packages"]()
                self.assertEqual(finished.exception.code, 0)
                self.assertEqual(self.runner.call.call_args.args[0][-2:], ["--no-deps", "numpy==2.0"])

                file.write_text("pandas\n", encoding="ascii")
                namespace["copy_packages"]()
                self.assertEqual(self.runner.call.call_args.args[0][-2:], ["-r", str(file)])
                self.assertNotIn("--no-deps", self.runner.call.call_args.args[0])
                self.assertFalse((Path(temp) / "report").exists())

                self.runner.call.return_value = 1
                with self.assertRaises(SystemExit) as finished:
                    namespace["copy_packages"]()
                self.assertEqual(finished.exception.code, 3)
                self.assertTrue((Path(temp) / "report").exists())

    def test_python_support_is_compared_with_the_old_version(self):
        source = SOURCE.read_text(encoding="ascii")
        start = source.index("def normalized_name(spec):")
        support = source.index("def newest_wheel_version(")
        code = source[start:source.index("def read_copy_source(", start)]
        code += source[support:source.index("# ---- Files in the environment", support)]
        namespace = {"re": re, "sys": sys, "subprocess": self.runner}
        exec(compile(code, str(SOURCE), "exec"), namespace)
        for old, new, expected in (("2.0", "2.0", True), ("2.10", "2.9", False), ("2.0", "", False), ("", "", True)):
            # The old Python is asked first.
            answers = [f" + other==9\n + my-tool=={version}\n" if version else "error" for version in (old, new)]
            with self.subTest(old=old, new=new):
                self.runner.run = Mock(side_effect=[Mock(stdout="", stderr=answer) for answer in answers])
                self.assertIs(namespace["supports_this_python"]("My_Tool", "old"), expected)

    def test_real_package_classifier_accepts_auto_name(self):
        source = SOURCE.read_text(encoding="ascii")
        start = source.index("NVIDIA_ONLY_PACKAGES =")
        end = source.index("JsoncMember =", start)
        tree = ast.parse(source[start:end])
        assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == "NVIDIA_ONLY_PACKAGES"
                                  for t in node.targets))
        exec(compile(ast.Module(body=[assignment], type_ignores=[]), str(SOURCE), "exec"),
             self.namespace)
        self.assertTrue(self.namespace["needs_nvidia_gpu"]("cupy-cuda[ctk]>=13"))


@unittest.skipUnless(sys.platform == "win32", "requires Windows cmd.exe")
class ShortcutsFolderTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="python env ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = self.root / "my (env)"
        self.shared = self.root / "desktop"
        self.shared.mkdir()
        venv.create(self.env, with_pip=False)
        self.label = "my (env)"

    def run_batch(self, body):
        """Run batch lines with the real subroutines and embedded Python helpers."""
        source = SOURCE.read_text(encoding="ascii")
        routines = re.sub(
            r"\n:resolve_shared_shortcut_folders\n.*?(?=\n:[^:\n])",
            lambda _: (
                f'\n:resolve_shared_shortcut_folders\nset "desktop_path={self.shared}"\n'
                'set "start_menu_path="\nexit /b 0\n'
            ),
            source[source.index("\n:process_args\n"):],
            flags=re.DOTALL,
        )
        probe = self.root / "probe.cmd"
        probe.write_text(
            '@setlocal EnableExtensions EnableDelayedExpansion & @echo off\nREM=r"""\n'
            f'set "env_path={self.env}"\nset "env_name={self.env.name}"\n'
            f'set "env_python={self.env}\\Scripts\\python.exe"\n'
            f"{body}\nexit /b 0\n:fail\nexit /b 2\n{routines}",
            encoding="ascii",
        )
        return self.run_cmd(probe)

    def run_cmd(self, path, keys="\n", status=0):
        result = subprocess.run(
            f'cmd.exe /d /s /c ""{path}""', input=keys, capture_output=True, encoding="oem", timeout=60, check=False
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def create_shortcuts(self):
        source = SOURCE.read_text(encoding="ascii")
        start = source.index(":: Create Python launch and package-install shortcuts.")
        self.run_batch(source[start:source.index('IF /I "%add_to_path%"=="Y" (', start)])

    def shortcut_arguments(self, path, new_target=None):
        """Read a shortcut's arguments, or create it when new_target is given."""
        script = "$l=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
        if new_target:
            script += "$l.TargetPath=$env:ComSpec;$l.Arguments='/c call '+[char]34+$env:NEW+[char]34;$l.Save();"
        script += "[Console]::Out.Write($l.Arguments)"
        return subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            env={**os.environ, "LNK": str(path), "NEW": str(new_target)},
            capture_output=True, text=True, check=True,
        ).stdout

    def test_old_files_move_and_shared_shortcuts_follow(self):
        launchers = [f"{kind} ({self.label})" for kind in ("Python", "Packages", "Terminal")]
        folder = self.env / "Shortcuts"
        helpers = folder / "helpers"
        folder.mkdir()
        old = [self.env / f"{name}{suffix}" for name in launchers for suffix in (".cmd", ".lnk")]
        old += [folder / f"{name}.cmd" for name in launchers]
        old += [self.env / "package_terminal.py", folder / "package_terminal.py", folder / "remove_environment.ps1"]
        for path in [*old, self.env / "keep.cmd"]:
            path.touch()
        # One shared shortcut from each earlier layout.
        self.shortcut_arguments(self.shared / f"{launchers[0]}.lnk", self.env / f"{launchers[0]}.cmd")
        self.shortcut_arguments(self.shared / f"{launchers[1]}.lnk", folder / f"{launchers[1]}.cmd")

        for _ in range(2):  # A second run must still recognize its own shared shortcuts.
            self.create_shortcuts()
            self.assertEqual([path for path in old if path.exists()], [])
            self.assertEqual(
                {path.name for path in folder.iterdir()},
                {"helpers", *(f"{name}.lnk" for name in launchers),
                 *(f"{action} ({self.label}).cmd" for action in (
                     "Make default", "Undo make default", "Remove environment", "Upgrade all packages",
                     "Undo last package change"))},
            )
            self.assertEqual(
                {path.name for path in helpers.iterdir()},
                {"package_terminal.py", "remove_environment.ps1", *(f"{name}.cmd" for name in launchers)},
            )
        self.assertTrue((self.env / "keep.cmd").exists())
        for name in launchers[:2]:
            for link in (self.shared / f"{name}.lnk", folder / f"{name}.lnk"):
                self.assertEqual(self.shortcut_arguments(link), f'/c call "{helpers / name}.cmd"')

    def test_package_launchers_warn_about_running_programs(self):
        self.create_shortcuts()
        scripts = self.env / "Shortcuts"
        terminal = scripts / "helpers" / "package_terminal.py"
        # Report one package and pretend to install, so this needs no network.
        terminal.write_text(
            terminal.read_text(encoding="utf-8")
            .replace("def installed_names():\n", "def installed_names():\n    return ['demo']\n")
            .replace("def tool_command(verb, specs=()):\n",
                     "def tool_command(verb, specs=()):\n    return [PYTHON, '-c', ''], False\n"),
            encoding="utf-8",
        )
        upgrade = scripts / f"Upgrade all packages ({self.label}).cmd"
        self.assertIn("Finished.", self.run_cmd(upgrade))
        process = subprocess.Popen([self.env / "Scripts" / "python.exe", "-c", "input()"], stdin=subprocess.PIPE)
        try:
            output = self.run_cmd(upgrade, "n\n\n", status=1)
        finally:
            process.communicate(b"\n")
        self.assertIn("python (process", output)
        self.assertIn("Nothing was changed", output)

    def test_launchers_use_the_containing_environment(self):
        self.create_shortcuts()
        folder = self.env / "Shortcuts" / "helpers"
        terminal = folder / f"Terminal ({self.label}).cmd"
        with terminal.open("a", encoding="ascii") as file:
            file.write('python -c "import sys; print(sys.prefix)"\necho %UV_CACHE_DIR%\n')
        with patch.dict(os.environ):
            os.environ.pop("UV_CACHE_DIR", None)
            os.environ["UV_DEFAULT_INDEX"] = "unused"
            output = self.run_cmd(terminal)
        self.assertEqual(output.split("\n")[-3:-1], [str(self.env), str(self.root / ".uv-cache")])
        self.assertIn("Look up", self.run_cmd(folder / f"Packages ({self.label}).cmd"))
        self.run_cmd(folder / f"Python ({self.label}).cmd")

    def test_python3_starts_this_environment(self):
        self.create_shortcuts()
        python3 = self.env / "Scripts" / "python3.exe"
        output = subprocess.run(
            [python3, "-c", "import sys; print(sys.prefix)"], capture_output=True, text=True, check=True
        ).stdout
        self.assertEqual(output.strip(), str(self.env))

    def redirect_registry(self, *actions):
        """Point generated batches at a throwaway key, away from the real user PATH."""
        root = f"Software\\PyEnvHelperTest-{uuid.uuid4().hex}"
        self.addCleanup(
            subprocess.run, ["reg", "delete", f"HKCU\\{root}", "/f"], capture_output=True, check=False
        )
        scripts = []
        for action in actions:
            script = self.env / "Shortcuts" / f"{action} ({self.label}).cmd"
            text = script.read_text(encoding="ascii")
            for old, new in (("'Environment'", f"'{root}'"),
                             ("'Software\\Python\\PythonEnvs'", f"'{root}\\PythonEnvs'")):
                self.assertEqual(text.count(old), 1)
                text = text.replace(old, new)
            script.write_text(text, encoding="ascii")
            scripts.append(script)
        return root, scripts

    def test_remove_environment(self):
        self.create_shortcuts()
        root, (remove, make_default) = self.redirect_registry("Remove environment", "Make default")
        script = self.env / "Shortcuts" / "helpers" / "remove_environment.ps1"
        text = script.read_text(encoding="utf-8")
        folders = next(line for line in text.splitlines() if line.startswith("$linkFolders="))
        script.write_text(text.replace(folders, f"$linkFolders=@('{self.shared}');"), encoding="utf-8")
        (self.env / "my notes.txt").touch()
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").touch()
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(self.env / "linked"), str(outside)], capture_output=True, check=True
        )
        kernels = self.root / "appdata" / "jupyter" / "kernels"
        for name, python in (("mine", self.env / "Scripts" / "python.exe"), ("other", r"C:\other\python.exe")):
            (kernels / name).mkdir(parents=True)
            (kernels / name / "kernel.json").write_text(json.dumps({"argv": [str(python)]}), encoding="ascii")
        self.shortcut_arguments(self.shared / "mine.lnk", self.env / "Shortcuts" / "any.cmd")
        self.shortcut_arguments(self.shared / "other.lnk", self.root / "my (env) 2" / "any.cmd")
        self.run_cmd(make_default)

        with patch.dict(os.environ, APPDATA=str(self.root / "appdata")):
            output = self.run_cmd(remove, "no\n\n")
            self.assertIn("my notes.txt", output)
            self.assertIn("Nothing was changed", output)
            self.assertTrue((self.env / "Scripts" / "python.exe").exists())

            process = subprocess.Popen(
                [self.env / "Scripts" / "python.exe", "-c", "input()"], stdin=subprocess.PIPE
            )
            try:
                self.assertIn("Close these programs first", self.run_cmd(remove, f"{self.label}\n\n"))
            finally:
                process.communicate(b"\n")
            self.assertTrue((self.env / "Scripts" / "python.exe").exists())

            self.assertIn("Removed", self.run_cmd(remove, f"{self.label}\n\n"))
        self.assertEqual(
            {path.name for path in self.root.iterdir()}, {"desktop", "outside", "appdata", "probe.cmd"}
        )
        self.assertTrue((outside / "keep.txt").exists())
        self.assertEqual([path.name for path in kernels.iterdir()], ["other"])
        self.assertEqual([path.name for path in self.shared.iterdir()], ["other.lnk"])
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root) as key:
            self.assertEqual(winreg.QueryValueEx(key, "Path")[0], "")
            with self.assertRaises(FileNotFoundError):
                winreg.QueryValueEx(key, "PY_PYTHON")

    def test_make_default_and_undo(self):
        self.create_shortcuts()
        root, (make_default, undo) = self.redirect_registry("Make default", "Undo make default")
        install = f"{root}\\PythonEnvs\\default\\InstallPath"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, root) as key:
            def value(name):
                return winreg.QueryValueEx(key, name)

            old_path = rf"%USERPROFILE%\bin;{self.env}\Scripts\;C:\other"
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, old_path)
            winreg.SetValueEx(key, "PY_PYTHON", 0, winreg.REG_SZ, "3.12")
            for _ in range(2):  # Repeating it must not lose the value to restore.
                self.run_cmd(make_default)
                self.assertEqual(
                    value("Path"),
                    (rf"{self.env}\Scripts;{self.env};%USERPROFILE%\bin;C:\other", winreg.REG_EXPAND_SZ),
                )
                self.assertEqual(value("PY_PYTHON")[0], "PythonEnvs/default")
                self.assertEqual(value("PYTHON_MANAGER_DEFAULT")[0], "PythonEnvs/default")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, install) as registered:
                    self.assertEqual(
                        winreg.QueryValueEx(registered, "ExecutablePath")[0], rf"{self.env}\Scripts\python.exe"
                    )

            self.run_cmd(undo)
            self.assertEqual(value("Path"), (r"%USERPROFILE%\bin;C:\other", winreg.REG_EXPAND_SZ))
            self.assertEqual(value("PY_PYTHON")[0], "3.12")
            with self.assertRaises(FileNotFoundError):
                value("PYTHON_MANAGER_DEFAULT")
            with self.assertRaises(FileNotFoundError):
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, install)

            # Undoing an environment must not affect a different one that is the default now.
            self.run_cmd(make_default)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, install, 0, winreg.KEY_SET_VALUE) as registered:
                winreg.SetValueEx(registered, "ExecutablePath", 0, winreg.REG_SZ, r"C:\other\python.exe")
            self.run_cmd(undo)
            self.assertEqual(value("PY_PYTHON")[0], "PythonEnvs/default")

    def test_running_program_is_replaced_by_unlocked_copy(self):
        program = self.env / "Scripts" / "uv.exe"
        shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE", program)
        call = f'CALL :unlock_program "{program}"'
        content = program.read_bytes()
        self.run_batch(call)
        self.assertEqual(list(program.parent.glob("uv.exe.*")), [])
        process = subprocess.Popen([program, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
        try:
            with self.assertRaises(PermissionError):
                program.unlink()
            self.run_batch(call)
            self.assertIsNone(process.poll())
            self.assertEqual(program.read_bytes(), content)
            self.assertEqual(len(list(program.parent.glob("uv.exe.*.old"))), 1)
            program.unlink()
        finally:
            process.kill()
            process.wait()


@unittest.skipUnless(sys.platform == "win32", "requires Windows cmd.exe")
class CompleteSetupTests(unittest.TestCase):
    """Create real environments with small packages. These tests need internet access."""

    def setUp(self):
        temp = TemporaryDirectory(prefix="python env ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = self.root / "new env"

    def run_cmd(self, command, keys="\n"):
        result = subprocess.run(
            f'cmd.exe /d /s /c "{command}"', input=keys, capture_output=True, encoding="oem", errors="replace",
            timeout=240, check=False,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        return output

    def run_setup(self, options):
        output = self.run_cmd(
            f'"{SOURCE}" --path "{self.env}" --version {sys.version_info[0]}.{sys.version_info[1]} '
            f"--desktop-shortcuts N --start-menu-shortcuts N {options}"
        )
        self.assertIn("Setup finished successfully.", output)
        return output

    def installed(self):
        script = (
            "import importlib.metadata as m, json;"
            "print(json.dumps({d.metadata['Name'].lower(): d.version for d in m.distributions()}))"
        )
        python = self.env / "Scripts" / "python.exe"
        packages = json.loads(
            subprocess.run([python, "-c", script], capture_output=True, text=True, check=True).stdout
        )
        # New environments start with these. Python 3.11 and older also get setuptools and wheel.
        preinstalled = ("pip", "uv", "setuptools", "wheel", "packaging")
        return {name: version for name, version in packages.items() if name not in preinstalled}

    def test_create_upgrade_and_undo(self):
        self.run_setup('--packages "tqdm==4.66.1" --notebook-support N')
        self.assertEqual(self.installed()["tqdm"], "4.66.1")
        self.assertIn("colorama", self.installed())
        lock_file = (self.env / "requirements.lock.txt").read_text(encoding="utf-8")
        self.assertTrue(lock_file.startswith("# Python {}.{}.".format(*sys.version_info[:2])))
        self.assertIn("tqdm==4.66.1\n", lock_file)

        # Setup reuses the environment and upgrades what is there.
        self.run_setup('--packages "" --notebook-support N --upgrade Y')
        self.assertNotEqual(self.installed()["tqdm"], "4.66.1")
        self.run_cmd(f'"{self.env / "Shortcuts" / "Undo last package change (new env).cmd"}"', "y\n\n")
        self.assertEqual(self.installed()["tqdm"], "4.66.1")

    def test_copy_saved_environment(self):
        lock_file = self.root / "requirements.lock.txt"
        lock_file.write_text("# Python {}.{}.{}\ntqdm==4.66.1\n".format(*sys.version_info[:3]), encoding="ascii")
        self.run_setup(f'--copy-from "{lock_file}"')
        # A saved environment is complete, so nothing that is not in the file is added.
        self.assertEqual(self.installed(), {"tqdm": "4.66.1"})

    def test_normal_requirements_include_dependencies(self):
        (self.root / "more.txt").write_text("iniconfig\n", encoding="ascii")
        requirements = self.root / "requirements.txt"
        requirements.write_text("tqdm==4.66.1  # progress bars\n-r more.txt\n", encoding="ascii")
        self.run_setup(f'--copy-from "{requirements}"')
        self.assertEqual(self.installed().keys(), {"tqdm", "colorama", "iniconfig"})

    def test_settings_window_passes_on_the_choices(self):
        source = SOURCE.read_text(encoding="ascii")
        requirements = self.root / "requirements.txt"
        requirements.write_text("tqdm\n", encoding="ascii")
        # Operate the real window with a timer. It closes by itself if a click has no effect.
        show = "$result=$form.ShowDialog();"
        self.assertEqual(source.count(show), 1)
        source = source.replace(show, f"""$form.Opacity=0; $form.ShowInTaskbar=$false; $step=@{{ n=0 }};
$robot=New-Object System.Windows.Forms.Timer; $robot.Interval=1000;
$robot.Add_Tick({{ $step.n++;
  if ($step.n -eq 1) {{ $copyText.Text='{requirements}' }}
  elseif ($step.n -eq 2) {{ $extraText.Text='rich'; $p.Checked=$true; $kernelBox.Checked=$false }}
  elseif ($step.n -eq 3) {{ $ok.PerformClick() }}
  elseif ($step.n -gt 10) {{ $form.Close() }} }}); $robot.Start();
{show}""")
        # Stop after the window, before anything is set up.
        head, tail = source.split(":: Arguments and dialog values are read before delayed expansion", 1)
        names = ("env_path", "copy_from", "packages", "add_to_path", "register_kernel", "upgrade_packages")
        show_values = "".join(f"set {name}\n" for name in names)
        probe = self.root / "probe.cmd"
        probe.write_text(
            f'{head}\n{show_values}type "%settings_draft_file%"\ndel "%settings_draft_file%"\nexit /b 0\n:: {tail}',
            encoding="ascii",
        )
        output = self.run_cmd(f'"{probe}" "{self.env}"')
        for line in (f"env_path={self.env}", f"copy_from={requirements}", "packages=rich", "add_to_path=Y",
                     "register_kernel=N", "upgrade_packages=N"):
            self.assertIn(line, output.splitlines())
        saved = json.loads(output[output.index("{"):output.rindex("}") + 1])
        self.assertEqual(saved["other"], "rich")
        self.assertFalse(saved["profiles"]["basic"]["checked"])


class PackageTerminalTests(unittest.TestCase):
    def setUp(self):
        source = SOURCE.read_text(encoding="ascii")
        terminal = source.split("# BEGIN PACKAGE TERMINAL\n", 1)[1].split("# END PACKAGE TERMINAL", 1)[0]
        self.runner = Mock()
        self.runner.run.return_value = Mock(returncode=0, stdout="", stderr="")
        self.refresh_lock_file = Mock()
        temp = TemporaryDirectory(prefix="package terminal ")
        self.addCleanup(temp.cleanup)
        terminal_path = Path(temp.name) / "package_terminal.py"
        terminal_path.write_text(terminal, encoding="ascii")
        self.handle = runpy.run_path(str(terminal_path))["handle"]
        self.handle.__globals__.update(subprocess=self.runner, refresh_lock_file=self.refresh_lock_file)
        self.save_history = Mock()
        self.handle.__globals__.update(save_history=self.save_history, programs_in_use=Mock(return_value=[]))
        self.requirements = terminal_path.with_name("requirements.txt")
        self.requirements.touch()

    def test_pasted_path_and_installer_commands(self):
        for command in (
            str(self.requirements),
            f'"{self.requirements}"',
            f'install "{self.requirements}"',
            f'pip install -r "{self.requirements}"',
            f'uv pip install --requirement "{self.requirements}"',
        ):
            for use_uv in (False, True):
                with self.subTest(command=command, use_uv=use_uv):
                    self.runner.reset_mock()
                    self.refresh_lock_file.reset_mock()
                    self.runner.call.side_effect = [int(not use_uv), 0]
                    self.assertTrue(self.handle(command))
                    python = self.handle.__globals__["PYTHON"]
                    if use_uv:
                        install = [python, "-m", "uv", "pip", "install", "--python", python]
                    else:
                        install = [python, "-m", "pip", "install"]
                    option = "--requirement" if " --requirement " in command else "-r"
                    args = [option, str(self.requirements)]
                    self.runner.call.assert_called_with(install + args)
                    self.refresh_lock_file.assert_called_once_with()
                    if use_uv:
                        self.runner.run.assert_called_once_with(
                            install + ["--dry-run"] + args, capture_output=True, text=True
                        )
                    else:
                        self.runner.run.assert_not_called()

    def test_mistyped_commands_install_nothing(self):
        for command in ("udpate all", "unistall numpy", "lisst", "undoo"):
            with self.subTest(command=command):
                self.assertTrue(self.handle(command))
        self.runner.call.assert_not_called()

    def test_running_programs_block_only_replacements(self):
        terminal = self.handle.__globals__
        terminal["programs_in_use"].return_value = [("1", "python")]
        terminal["confirm"] = Mock(return_value=False)
        self.runner.call.return_value = 0
        self.runner.run.return_value = Mock(returncode=0, stdout="", stderr=" + new==1.0\n")
        self.assertTrue(terminal["install"](["new"]))
        self.save_history.assert_called_once_with()
        self.runner.run.return_value = Mock(returncode=0, stdout="", stderr=" - old==1.0\n + old==2.0\n")
        self.assertFalse(terminal["install"](["old"], upgrade=True))
        self.save_history.assert_called_once_with()

    def test_undo_restores_the_state_before_the_last_change(self):
        terminal = self.handle.__globals__
        history = self.requirements.parent / "package_history"
        history.mkdir()
        git = "tool @ git+https://example.com/tool.git@abc"
        states = {
            "2026-01-01_000000_000": f"numpy==1.0\n{git}\nold==3.0\n",
            "2026-01-02_000000_000": f"numpy==2.0\n{git}\nnew==1.0\n",
        }
        for name, text in states.items():
            (history / f"{name}.txt").write_text(text, encoding="ascii")
        # The newest entry equals the current state: that change did nothing and is skipped.
        self.runner.run.return_value = Mock(
            returncode=0, stderr="", stdout=states["2026-01-02_000000_000"] + "pip==9\nuv==9\n"
        )
        self.runner.call.return_value = 0
        terminal.update(HISTORY_DIR=history, confirm=Mock(return_value=False))
        self.assertFalse(terminal["undo"]())
        self.assertEqual([path.stem for path in history.iterdir()], ["2026-01-01_000000_000"])
        self.runner.call.reset_mock()
        terminal["confirm"].return_value = True
        self.assertTrue(terminal["undo"]())
        python = terminal["PYTHON"]
        base = [python, "-m", "uv", "pip"]
        self.assertEqual([call.args[0] for call in self.runner.call.call_args_list[-2:]], [
            [*base, "install", "--python", python, "--no-deps", "numpy==1.0", "old==3.0"],
            [*base, "uninstall", "--python", python, "new"],
        ])
        self.assertEqual(list(history.iterdir()), [])
        self.assertTrue(terminal["undo"]())

    def test_audit_merges_aliases_and_shows_the_fix(self):
        terminal = self.handle.__globals__
        ranges = [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "0.9"}, {"fixed": "2.10"}, {"fixed": "3.0"}]}]
        problem = {"summary": "Bad thing", "affected": [{"package": {"name": "Demo_Tool"}, "ranges": ranges}]}
        answers = {
            "querybatch": {"results": [{"vulns": [{"id": "GHSA-1"}, {"id": "PYSEC-1"}]}, {}]},
            "vulns/GHSA-1": {**problem, "aliases": ["PYSEC-1"]},
            "vulns/PYSEC-1": {**problem, "aliases": ["GHSA-1"]},
        }
        ask = Mock(side_effect=lambda path, body=None: answers[path])
        dists = [Mock(metadata={"Name": name}, version="2.9", read_text=Mock(return_value=url))
                 for name, url in (("Demo-Tool", None), ("fine", None), ("private", "{}"))]
        with (
            patch.dict(terminal, ask_osv=ask),
            patch.object(terminal["importlib"].metadata, "distributions", return_value=dists),
            patch.dict(os.environ),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            os.environ.pop("UV_DEFAULT_INDEX", None)
            os.environ.pop("UV_INDEX_URL", None)
            self.assertTrue(terminal["audit"]())
        sent = [query["package"]["name"] for query in ask.call_args_list[0].args[1]["queries"]]
        self.assertEqual(sent, ["demo-tool", "fine"])
        self.assertEqual(output.getvalue().count("Bad thing"), 1)
        self.assertIn("fixed in 2.10", output.getvalue())

    def test_folder_size_and_declined_clean(self):
        terminal = self.handle.__globals__
        folder = self.requirements.parent / "sized"
        (folder / "inner").mkdir(parents=True)
        (folder / "a").write_bytes(b"12345")
        (folder / "inner" / "b").write_bytes(b"123")
        self.assertEqual(terminal["folder_size"](folder), 8)
        terminal.update(uv_cache_dir=Mock(return_value=folder), confirm=Mock(return_value=False))
        self.assertTrue(self.handle("clean all"))
        self.runner.call.assert_not_called()

    def test_update_all_skips_packages_not_from_the_index(self):
        def dist(name, url):
            return Mock(metadata={"Name": name}, read_text=Mock(return_value=url))

        metadata = self.handle.__globals__["importlib"].metadata
        self.runner.run.return_value = Mock(
            returncode=0, stderr="", stdout=json.dumps([{"name": n} for n in ("numpy", "my-tool", "uv")])
        )
        self.runner.call.return_value = 0
        with patch.object(metadata, "distributions", return_value=[dist("numpy", None), dist("My_Tool", "{}")]):
            self.assertTrue(self.handle.__globals__["update_all"](include_uv=False))
        python = self.handle.__globals__["PYTHON"]
        self.runner.call.assert_called_with(
            [python, "-m", "uv", "pip", "install", "--python", python, "--upgrade", "numpy"]
        )

    def test_local_archives_still_install_directly(self):
        for filename in ("example-1.0-py3-none-any.whl", "example-1.0.tar.gz"):
            with self.subTest(filename=filename):
                archive = self.requirements.with_name(filename)
                archive.touch()
                self.runner.call.side_effect = [1, 0]
                self.assertTrue(self.handle(f'"{archive}"'))
                self.runner.call.assert_called_with(
                    [self.handle.__globals__["PYTHON"], "-m", "pip", "install", str(archive)]
                )


if __name__ == "__main__":
    unittest.main()
