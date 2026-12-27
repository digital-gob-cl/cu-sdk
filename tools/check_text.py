"""Reject Python text methods that follow Unicode where HTTP and ClaveÚnica fields are ASCII."""

import ast
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WHITESPACE = {"strip", "lstrip", "rstrip", "split", "rsplit"}
CLASSES = {"isspace", "isdigit", "isdecimal", "isnumeric", "isalnum", "isalpha"}
REGEX = {
    "compile",
    "search",
    "match",
    "fullmatch",
    "split",
    "findall",
    "finditer",
    "sub",
    "subn",
}


def problem(node):
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return None
    name, target = node.func.attr, node.func.value
    if isinstance(target, ast.Name) and target.id == "re" and name in REGEX:
        pattern = node.args[0] if node.args else None
        text = ast.unparse(pattern) if pattern else ""
        unicode = any("\\" + item in text for item in "sSdDwW")
        if unicode and "ASCII" not in ast.unparse(node):
            return "\\s, \\d and \\w match Unicode; list the characters or pass re.ASCII"
        return None
    if name in WHITESPACE and not node.args and not node.keywords:
        return f'{name}() drops Unicode whitespace; use read_cookie for cookies, or {name}(" \\t")'
    if name in CLASSES:
        return f"{name}() accepts Unicode; compare against the exact ASCII characters"
    return None


def main():
    listed = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py"]
    names = sys.argv[1:] or subprocess.check_output(listed, cwd=ROOT, text=True).splitlines()
    assert names, "no Python files found"
    failures = [
        f"{name}:{node.lineno}: {message}"
        for name in names
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8")))
        if (message := problem(node))
    ]
    print("\n".join(failures) or f"PASS text checks: {len(names)} Python files")
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
