#!/usr/bin/env python3
"""Build and validate a fresh, text-only challenge package."""
import json
import os
import re
import shutil
import sys
from pathlib import Path


PACKAGE_PATHS = (
    "SKILL.md",
    "SUBMISSION.md",
    "plot_cycles.py",
    "README.md",
    "requirements.txt",
    "GITHUB_URL.txt",
    "examples/example.csv",
    "examples/example_config.json",
)
OPTIONAL_PATHS = {"SUBMISSION.md"}
MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(?:api[_-]?key|password|passwd|token|secret)\b\s*[:=]\s*['\"]?([A-Za-z0-9_./+=-]{12,})"
)


def _reject_symlink(path, root):
    current = path
    while current != root.parent:
        if current.is_symlink():
            raise ValueError("symlink is not allowed: {}".format(current))
        current = current.parent


def build(destination):
    root = Path(__file__).resolve().parents[1]
    target = Path(destination).expanduser().absolute()
    if target.exists() or target.is_symlink():
        raise FileExistsError("output directory already exists: {}".format(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir()
    try:
        copied = []
        for relative in PACKAGE_PATHS:
            source = root / relative
            if not source.is_file():
                if relative in OPTIONAL_PATHS:
                    continue
                raise FileNotFoundError("required package file is missing: {}".format(relative))
            _reject_symlink(source, root)
            output = target / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(source), str(output))
            copied.append(output)

        # Also place a standalone copy at scripts/plot_cycles.py for evaluators/agents
        # that invoke scripts/plot_cycles.py directly.
        scripts_copy = target / "scripts" / "plot_cycles.py"
        scripts_copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(root / "plot_cycles.py"), str(scripts_copy))
        copied.append(scripts_copy)

        files = []
        total_bytes = 0
        for current, directories, names in os.walk(str(target), followlinks=False):
            current_path = Path(current)
            for name in directories:
                if (current_path / name).is_symlink():
                    raise ValueError("symlink directory is not allowed: {}".format(current_path / name))
            for name in names:
                path = current_path / name
                if path.is_symlink():
                    raise ValueError("symlink file is not allowed: {}".format(path))
                data = path.read_bytes()
                if b"\x00" in data:
                    raise ValueError("binary content is not allowed: {}".format(path.relative_to(target)))
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ValueError("file is not UTF-8 text: {} ({})".format(path.relative_to(target), exc))
                if len(data) > MAX_FILE_BYTES:
                    raise ValueError("file exceeds 500 KB: {}".format(path.relative_to(target)))
                if SECRET_ASSIGNMENT.search(text):
                    raise ValueError("secret-like assignment found: {}".format(path.relative_to(target)))
                total_bytes += len(data)
                files.append({"path": path.relative_to(target).as_posix(), "bytes": len(data)})
        if len(files) > MAX_FILES:
            raise ValueError("package contains more than 50 files")
        if total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("package exceeds 2 MB")
        return {
            "ok": True,
            "output_directory": str(target),
            "file_count": len(files),
            "total_bytes": total_bytes,
            "files": sorted(files, key=lambda item: item["path"]),
        }
    except Exception:
        shutil.rmtree(str(target), ignore_errors=True)
        raise


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else list(argv)
    if len(arguments) != 1:
        sys.stdout.write(json.dumps({"ok": False, "error": "Usage: build_package.py <outdir>"}) + "\n")
        return 2
    try:
        report = build(arguments[0])
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": "{}: {}".format(type(exc).__name__, exc)},
                                    ensure_ascii=False) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
