# Changelog

## v2.1 - 2026-12-13

### Fixed

- The Python environment helper reuses the existing Python version when the
  version field or flag is blank. New environments default to Python 3.14.
- The helper exits before looking up or installing Python when the target
  directory is nonempty and cannot be reused. It leaves the directory intact.
