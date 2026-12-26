# Changelog

## v2.2 - 2026-12-26

### Added

- The Python environment helper creates `Make default (NAME).cmd`, which makes
  that environment the user's default, and `Undo make default (NAME).cmd`.
- Environments include `python3.exe`, so `python3` starts the same Python.
- The settings window shows while you type whether the path has an environment
  and its Python version. It can browse for a folder and lists environments
  found next to the selected path.
- The window restores the choices last used for an environment. For environments
  without saved choices it checks only the lists that are already installed.
- The window shows available package updates. `Upgrade existing packages` or
  `--upgrade Y` installs them, unless a program still uses the environment.
- `Upgrade all packages (NAME).cmd` does the same with a double-click.
- `Undo last package change (NAME).cmd`, or `undo` in the package terminal,
  restores the versions from before an install, update or removal.
- The package terminal has `why`, `check` and `list TEXT`, a clearer overview, and
  asks about mistyped commands instead of installing a package of that name.
- `--copy-from`, or `Environment or file` in the settings window, recreates an
  environment from its folder or its `requirements.lock.txt`. With another Python
  version it installs the newest versions and lists packages without support.
  It also installs a normal requirements file or a `pyproject.toml`.
- The package terminal can look for known security problems (`audit`), show disk
  use (`disk`) and clean the uv cache (`clean`).
- `Remove environment (NAME).cmd` deletes an environment with its shortcuts,
  Jupyter kernels and default Python setting.

### Changed

- Making an environment the default also covers the `py` launcher.
- Generated shortcuts and batch files are now in the environment's `Shortcuts`
  folder. Running setup again moves the old files and updates Desktop and Start
  Menu shortcuts. Files that need no clicking are in `Shortcuts\helpers`.

### Fixed

- `update all` in the package terminal skips packages installed from Git or local
  files, so an unrelated PyPI project cannot replace them.
- Setup can update uv in an environment while that uv is running.

## v2.1 - 2026-12-13

### Fixed

- The Python environment helper reuses the existing Python version when the
  version field or flag is blank. New environments default to Python 3.14.
- The helper exits before looking up or installing Python when the target
  directory is nonempty and cannot be reused. It leaves the directory intact.
