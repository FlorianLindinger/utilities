@echo off
rem Runs all automatic tests of this repository. release.bat and GitHub Actions use this file.
rem Arguments are passed to pytest, for example: run_tests.bat -k settings_window
rem Set UTILITIES_TEST_PYTHON to test with another Python version.
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
where.exe uv >nul 2>&1 || (
  echo uv is required to run the tests. Install it with: winget install astral-sh.uv 1>&2
  exit /b 1
)
if not defined UTILITIES_TEST_PYTHON set "UTILITIES_TEST_PYTHON=3.14"
set "PYTHONDONTWRITEBYTECODE=1"
uv run --no-project --python "%UTILITIES_TEST_PYTHON%" --with pytest --with pytest-xdist pytest -q -n 4 -p no:cacheprovider python_related\tests git_related\git_hooks\tests vscode_related\helper tests %*
if errorlevel 1 exit /b 1
if not "%~1"=="" exit /b 0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File batch_related\tests\test_run_with_crash_log.ps1
if errorlevel 1 exit /b 1
echo All tests passed.
exit /b 0
