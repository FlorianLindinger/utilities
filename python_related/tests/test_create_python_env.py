"""Check version selection, CUDA selection, and package terminal input."""
import ast
import re
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import Mock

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
            for path, version_flag, expected, status in (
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
                        f'cmd.exe /d /c {probe.name} --path "{path}"{version_flag}',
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
