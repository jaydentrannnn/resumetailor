"""Every program the app starts gets its own input."""

import ast
from pathlib import Path

import resume_tailor

ROOT = Path(resume_tailor.__file__).parent
#: Runs only in the home server's LibreOffice container, which has no input pipe.
_CONTAINER_ONLY = {"office/service.py", "office/writer.py"}


def test_no_started_program_inherits_the_desktop_apps_input_pipe():
    """The desktop shell holds the app's stdin open and a thread waits on it. On Windows a
    program that inherits such a pipe hangs before it runs."""
    missing = []
    for path in sorted(ROOT.rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if name in _CONTAINER_ONLY:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            owner = node.func.value
            if (isinstance(owner, ast.Name) and owner.id == "subprocess"
                    and node.func.attr in ("run", "Popen", "check_output", "call")
                    and not any(word.arg in ("stdin", None) for word in node.keywords)):
                missing.append(f"{name}:{node.lineno}")
    assert not missing, f"pass stdin=subprocess.DEVNULL: {missing}"
