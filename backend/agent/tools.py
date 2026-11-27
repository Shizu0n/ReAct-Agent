import ast
import importlib.util
import math
import os
import re
import subprocess
import sys
import tempfile

from langchain_core.tools import tool
from tavily import TavilyClient

_SYMPY_AVAILABLE = importlib.util.find_spec("sympy") is not None
_NUMPY_AVAILABLE = importlib.util.find_spec("numpy") is not None

DEFAULT_TAVILY_MAX_RESULTS = 2
DEFAULT_TAVILY_SNIPPET_CHARS = 360
DEFAULT_PYTHON_EXECUTOR_TIMEOUT_SECONDS = 30
DEFAULT_PYTHON_EXECUTOR_CPU_SECONDS = 10
DEFAULT_PYTHON_EXECUTOR_MEMORY_MB = 256
DEFAULT_PYTHON_EXECUTOR_OUTPUT_KB = 64
# Environment variables the sandboxed interpreter may see. Everything else in
# os.environ (provider API keys, database URLs, CRON_SECRET) is withheld.
_SANDBOX_ENV_PASSTHROUGH = ("PATH", "SYSTEMROOT", "WINDIR")

_SAFE_IMPORT_STATEMENTS = (
    r"from\s+sympy\s+import\s+(?:symbols|Eq|solve|simplify|expand|factor|Rational)"
    r"(?:\s*,\s*(?:symbols|Eq|solve|simplify|expand|factor|Rational))*",
    r"import\s+sympy(?:\s+as\s+\w+)?",
    r"import\s+numpy\s+as\s+np",
    r"import\s+numpy",
)
_FLATTENED_STATEMENT_STARTERS = (
    r"x\s*,\s*y\s*=",
    r"eq\d+\s*=",
    r"solution\s*=",
    r"print\s*\(",
    r"A\s*=",
    r"b\s*=",
)
_PYTHON_EXECUTOR_ALLOWED_IMPORTS = {
    "math",
    "json",
    "re",
    "statistics",
    "random",
    "itertools",
    "functools",
    "sys",
    "sympy",
    "numpy",
}
_PYTHON_EXECUTOR_BLOCKED_NAMES = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "builtins",
}
_PYTHON_EXECUTOR_BLOCKED_ATTRIBUTES = {
    "CDLL",
    "LibraryLoader",
    "LoadLibrary",
    "OleDLL",
    "PyDLL",
    "WinDLL",
    "ctypes",
    "ctypeslib",
    "modules",
    "path",
    "meta_path",
    "path_hooks",
    "path_importer_cache",
}
_PYTHON_EXECUTOR_STATUS_PATTERN = re.compile(
    r"\s*\[Waiting for python_executor response\.\.\.\]\s*$",
    flags=re.IGNORECASE,
)


def normalize_python_code_input(code: str) -> str:
    """Remove common Markdown wrapping and redundant safe imports."""
    stripped = code.strip()
    stripped = _strip_executor_status_annotations(stripped)
    fence_match = re.search(
        r"```\s*(?:python|py)?\s*(.*?)\s*```",
        stripped,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if fence_match:
        stripped = fence_match.group(1).strip()

    if "\n" not in stripped:
        stripped = _normalize_flattened_python_code(stripped)

    lines: list[str] = []
    for line in stripped.splitlines():
        normalized = line.strip()
        if _should_strip_safe_import_statement(normalized):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _strip_executor_status_annotations(code: str) -> str:
    return "\n".join(
        _PYTHON_EXECUTOR_STATUS_PATTERN.sub("", line) for line in code.splitlines()
    ).strip()


def _safe_import_statement_available(statement: str) -> bool:
    if "sympy" in statement:
        return _SYMPY_AVAILABLE
    if "numpy" in statement:
        return _NUMPY_AVAILABLE
    return True


def _should_strip_safe_import_statement(line: str) -> bool:
    return any(
        _safe_import_statement_available(statement)
        and re.fullmatch(rf"{statement}(?:\s*#.*)?", line)
        for statement in _SAFE_IMPORT_STATEMENTS
    )


def _normalize_flattened_python_code(code: str) -> str:
    for statement in _SAFE_IMPORT_STATEMENTS:
        if not _safe_import_statement_available(statement):
            continue
        code = re.sub(rf"\b{statement}\b", "", code, flags=re.IGNORECASE)

    starters = "|".join(_FLATTENED_STATEMENT_STARTERS)
    code = re.sub(rf"#.*?(?=(?:{starters}))", "\n", code)
    code = re.sub(rf"\s+(?=(?:{starters}))", "\n", code)
    code = re.sub(r";\s*", "\n", code)
    return code.strip()


class _PythonExecutorValidator(ast.NodeVisitor):
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            top_level_module = alias.name.split(".")[0]
            if top_level_module not in _PYTHON_EXECUTOR_ALLOWED_IMPORTS:
                raise ValueError(
                    f"ImportError: import '{alias.name}' is not allowed in this sandbox"
                )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        top_level_module = (node.module or "").split(".")[0]
        if node.level or top_level_module not in _PYTHON_EXECUTOR_ALLOWED_IMPORTS:
            module_name = "." * node.level + (node.module or "")
            raise ValueError(
                f"ImportError: import '{module_name}' is not allowed in this sandbox"
            )

    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith("_") or node.id in _PYTHON_EXECUTOR_BLOCKED_NAMES:
            raise ValueError(f"name '{node.id}' is not allowed in this sandbox")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            node.attr.startswith("_")
            or node.attr in _PYTHON_EXECUTOR_BLOCKED_ATTRIBUTES
        ):
            raise ValueError(f"attribute '{node.attr}' is not allowed in this sandbox")
        self.generic_visit(node)


def _validate_python_executor_code(code: str) -> str | None:
    try:
        tree = ast.parse(code, filename="<python_executor>", mode="exec")
    except SyntaxError as exc:
        return f"Error: SyntaxError: {exc.msg}"

    try:
        _PythonExecutorValidator().visit(tree)
    except ValueError as exc:
        return f"Error: {exc}"

    return None


def _sanitize_python_executor_error(stderr: str) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else "Unknown subprocess error."


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return min(max(value, minimum), maximum)


def _compact_snippet(content: str, limit: int) -> str:
    snippet = re.sub(r"\s+", " ", content).strip()
    if len(snippet) <= limit:
        return snippet
    return snippet[:limit].rstrip() + "..."


@tool
def web_search(query: str) -> str:
    """Search the web with the Tavily API and return compact results.

    Args:
        query: Search query to send to Tavily.

    Returns:
        A numbered list containing compact results. Each result includes title,
        URL, and a bounded snippet. If Tavily is not configured or the request
        fails, returns an error message string instead of raising.
    """
    if not query.strip():
        return "Error: query cannot be empty."

    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return "Error: TAVILY_API_KEY environment variable is not set."

    max_results = _env_int("TAVILY_MAX_RESULTS", DEFAULT_TAVILY_MAX_RESULTS, 1, 5)
    snippet_chars = _env_int(
        "TAVILY_SNIPPET_CHARS", DEFAULT_TAVILY_SNIPPET_CHARS, 80, 1200
    )

    try:
        client = TavilyClient(api_key=api_key)
        response = client.search(query=query, max_results=max_results)
        results = response.get("results", [])[:max_results]
    except Exception as exc:
        return f"Error: Tavily search failed: {exc}"

    if not results:
        return "No results found."

    formatted: list[str] = []
    for index, item in enumerate(results, start=1):
        title = item.get("title") or "Untitled"
        url = item.get("url") or "No URL"
        content = _compact_snippet(item.get("content") or "No snippet", snippet_chars)
        formatted.append(f"{index}. {title}\nURL: {url}\nSnippet: {content}")
    return "\n\n".join(formatted)


@tool
def python_executor(code: str) -> str:
    """Execute Python code with restricted globals and captured stdout.

    Sympy is available when installed. To solve 2x + 4y + 6 = 0 for x:
    x, y = symbols('x y')
    print(solve(2*x + 4*y + 6, x))

    Args:
        code: Python source code to execute with exec().

    Returns:
        Captured stdout with surrounding whitespace stripped. The execution
        environment exposes a safe whitelist of common builtins, plus math,
        json, re, statistics, random, itertools, functools, sys, numpy as np when
        installed, and sympy helpers when installed. Markdown code fences and
        redundant safe imports for sympy/numpy are stripped before execution.
        Other imports and unsafe builtins such as open, eval, exec, compile,
        globals, locals, vars, getattr, setattr, and __import__ are unavailable.
        The code runs in a separate interpreter with an empty environment (no
        server secrets), no network sockets, and CPU, memory, output-size and
        wall-clock limits. Runtime errors are returned as strings.
    """
    code = normalize_python_code_input(code)
    if not _SYMPY_AVAILABLE and re.search(
        r"(?<!\.)\b(?:symbols|Eq|solve|simplify|expand|factor|Rational)\b",
        code,
    ):
        return "Error: sympy is not installed in this environment. Symbolic algebra is unavailable."
    if not _NUMPY_AVAILABLE and re.search(r"(?:\bnp\s*\.|\bnumpy\b)", code):
        return "Error: numpy is not installed in this environment."

    validation_error = _validate_python_executor_code(code)
    if validation_error is not None:
        return validation_error

    cpu_seconds = _env_int(
        "PYTHON_EXECUTOR_CPU_SECONDS", DEFAULT_PYTHON_EXECUTOR_CPU_SECONDS, 1, 60
    )
    memory_mb = _env_int(
        "PYTHON_EXECUTOR_MEMORY_MB", DEFAULT_PYTHON_EXECUTOR_MEMORY_MB, 64, 2048
    )
    output_kb = _env_int(
        "PYTHON_EXECUTOR_OUTPUT_KB", DEFAULT_PYTHON_EXECUTOR_OUTPUT_KB, 4, 1024
    )
    limits_prelude = sandbox_prelude(cpu_seconds, memory_mb, output_kb)
    safe_wrapper = """
import sys, builtins

import functools, itertools, json, math, random, re, statistics
try:
    import sympy
    from sympy import Eq, Rational, expand, factor, simplify, solve, symbols
    _x, _y = symbols("_x _y")
    solve(2 * _x + 4 * _y + 6, _x)
except ImportError:
    pass
try:
    import numpy as np
    numpy = np
except ImportError:
    pass

def _format_exception(exc_type, exc, tb):
    sys.stderr.write(f"{exc_type.__name__}: {exc}")

sys.excepthook = _format_exception

_BLOCKED = {
    "open", "exec", "eval", "compile", "__import__",
    "globals", "locals", "vars", "getattr", "setattr", "delattr",
}
_ALLOWED_MODULES = {
    "math", "json", "re", "statistics", "random", "sys",
    "itertools", "functools", "sympy", "numpy",
}

# importlib's own frames import low-level modules (e.g. _io) while loading a
# module that already passed this hook, such as a lazily imported sympy
# submodule. User code cannot import importlib, so trusting it is safe.
_IMPORT_MACHINERY = {"importlib"}

_real_import = builtins.__import__
_real_exec = builtins.exec

def _safe_import(name, *args, **kwargs):
    top = name.split(".")[0]
    level = kwargs.get("level", args[3] if len(args) > 3 else 0)
    package = ""
    if args and isinstance(args[0], dict):
        package = args[0].get("__package__", "") or ""
    if package.split(".")[0] in _ALLOWED_MODULES or package in _IMPORT_MACHINERY:
        return _real_import(name, *args, **kwargs)
    if top not in _ALLOWED_MODULES:
        raise ImportError(f"import '{name}' is not allowed in this sandbox")
    return _real_import(name, *args, **kwargs)

def _safe_exec(source, globals=None, locals=None):
    try:
        package = sys._getframe(1).f_globals.get("__package__", "") or ""
    except Exception:
        package = ""
    if package.split(".")[0] not in _ALLOWED_MODULES and package not in _IMPORT_MACHINERY:
        raise RuntimeError("exec is not allowed in this sandbox")
    if globals is None:
        return _real_exec(source)
    if locals is None:
        return _real_exec(source, globals)
    return _real_exec(source, globals, locals)

_real_compile = builtins.compile

def _safe_compile(*args, **kwargs):
    # importlib compiles module source when no .pyc is cached (common on fresh
    # installs), so allowed packages and the import machinery keep compile.
    try:
        package = sys._getframe(1).f_globals.get("__package__", "") or ""
    except Exception:
        package = ""
    if package.split(".")[0] not in _ALLOWED_MODULES and package not in _IMPORT_MACHINERY:
        raise RuntimeError("compile is not allowed in this sandbox")
    return _real_compile(*args, **kwargs)

builtins.__import__ = _safe_import
_compile = _real_compile
_exec = _real_exec
_delattr = builtins.delattr
_hasattr = builtins.hasattr
for name in list(_BLOCKED):
    if name in {"__import__", "getattr", "locals", "setattr"}:
        continue
    if _hasattr(builtins, name):
        try:
            _delattr(builtins, name)
        except AttributeError:
            pass
builtins.exec = _safe_exec
builtins.compile = _safe_compile
del builtins
""".strip()
    timeout_seconds = _env_int(
        "PYTHON_EXECUTOR_TIMEOUT_SECONDS",
        DEFAULT_PYTHON_EXECUTOR_TIMEOUT_SECONDS,
        1,
        60,
    )
    output_limit = output_kb * 1024
    with tempfile.TemporaryDirectory(prefix="pyexec-") as workdir:
        script_path = os.path.join(workdir, "main.py")
        stdout_path = os.path.join(workdir, "stdout.txt")
        stderr_path = os.path.join(workdir, "stderr.txt")
        with open(script_path, "w", encoding="utf-8") as script:
            script.write(
                f"{limits_prelude}\n{safe_wrapper}\n"
                f"_USER_CODE = {code!r}\n"
                "_exec(_compile(_USER_CODE, '<python_executor>', 'exec'))"
            )
        try:
            with open(stdout_path, "wb") as stdout, open(stderr_path, "wb") as stderr:
                result = subprocess.run(
                    # -I: isolated mode (ignores PYTHON* env vars, user site and
                    # the script directory on sys.path); -B: no .pyc writes.
                    [sys.executable, "-I", "-B", script_path],
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                    cwd=workdir,
                    timeout=timeout_seconds,
                    env=sandbox_environment(workdir),
                )
        except subprocess.TimeoutExpired:
            return f"Error: execution timed out ({timeout_seconds}s limit)."
        stdout_text = _read_capped(stdout_path, output_limit)
        stderr_text = _read_capped(stderr_path, output_limit)

    if result.returncode != 0:
        return f"Error: {_describe_failure(result.returncode, stderr_text, cpu_seconds, memory_mb, output_kb)}"

    output = stdout_text.strip()
    return output if output else "No output."


def sandbox_prelude(cpu_seconds: int, memory_mb: int, output_kb: int) -> str:
    """Trusted code the sandboxed child runs before any user code: OS resource
    limits plus a socket module that refuses to open connections."""
    # Limits are applied by the child to itself before any user code runs
    # (lowering a limit needs no privilege). This avoids preexec_fn, which is
    # unsafe in a threaded server. On Windows the resource module does not
    # exist: the clean env, import allowlist and wall-clock timeout still apply.
    return f"""
try:
    import resource as _resource
    def _cap(_name, _value):
        _limit = getattr(_resource, _name, None)
        if _limit is None:
            return
        try:
            _resource.setrlimit(_limit, (_value, _value))
        except (ValueError, OSError):
            pass
    _cap("RLIMIT_CPU", {cpu_seconds})
    _cap("RLIMIT_AS", {memory_mb * 1024 * 1024})
    _cap("RLIMIT_FSIZE", {output_kb * 1024})
    _cap("RLIMIT_CORE", 0)
    del _cap, _resource
except ImportError:
    pass

import socket as _socket
def _no_network(*_args, **_kwargs):
    raise PermissionError("network access is disabled in this sandbox")
for _attr in ("socket", "create_connection", "create_server", "getaddrinfo",
              "gethostbyname", "gethostbyname_ex", "socketpair", "fromfd"):
    if hasattr(_socket, _attr):
        setattr(_socket, _attr, _no_network)
del _socket, _attr
""".strip()


def sandbox_environment(workdir: str) -> dict[str, str]:
    """Minimal environment for the sandboxed interpreter: no API keys, database
    URLs or other server secrets, single-threaded BLAS so the memory cap holds,
    and HOME/TMPDIR pointed at the throwaway working directory."""
    env = {
        name: os.environ[name]
        for name in _SANDBOX_ENV_PASSTHROUGH
        if name in os.environ
    }
    env.update(
        {
            "HOME": workdir,
            "TMPDIR": workdir,
            "TEMP": workdir,
            "TMP": workdir,
            "LANG": "C.UTF-8",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        }
    )
    return env


def _read_capped(path: str, limit: int) -> str:
    try:
        with open(path, "rb") as handle:
            data = handle.read(limit)
    except OSError:
        return ""
    return data.decode("utf-8", errors="replace")


def _describe_failure(
    returncode: int, stderr: str, cpu_seconds: int, memory_mb: int, output_kb: int
) -> str:
    """Translate resource-limit kills into readable errors for the agent."""
    last_line = _sanitize_python_executor_error(stderr) if stderr.strip() else ""
    if returncode == -24:  # SIGXCPU
        return f"execution exceeded the CPU limit ({cpu_seconds}s)."
    if returncode == -9:  # SIGKILL: hard CPU limit or the kernel OOM killer
        return (
            f"execution was killed after exceeding a resource limit "
            f"({cpu_seconds}s CPU, {memory_mb} MB memory)."
        )
    if last_line.startswith("MemoryError"):
        return f"MemoryError: execution exceeded the memory limit ({memory_mb} MB)."
    if "File too large" in stderr or returncode == -25:  # SIGXFSZ
        return f"output exceeded the {output_kb} KB limit."
    return last_line or "Unknown subprocess error."


_MATH_NAMES = {
    name: value for name, value in vars(math).items() if not name.startswith("_")
}
_CALCULATOR_GLOBALS = {"__builtins__": {}, "math": math, **_MATH_NAMES}
_ALLOWED_AST_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.Call,
    ast.Attribute,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
    ast.Tuple,
    ast.List,
)


class _CalculatorValidator(ast.NodeVisitor):
    def generic_visit(self, node: ast.AST) -> None:
        if not isinstance(node, _ALLOWED_AST_NODES):
            raise ValueError(f"unsupported syntax: {type(node).__name__}")
        super().generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith("__") or node.id not in _CALCULATOR_GLOBALS:
            raise ValueError(f"name is not allowed: {node.id}")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            not isinstance(node.value, ast.Name)
            or node.value.id != "math"
            or node.attr.startswith("_")
            or not hasattr(math, node.attr)
        ):
            raise ValueError("only public attributes on math are allowed")

    def visit_Call(self, node: ast.Call) -> None:
        self.visit(node.func)
        for arg in node.args:
            self.visit(arg)
        for keyword in node.keywords:
            self.visit(keyword.value)


@tool
def calculator(expression: str) -> str:
    """Evaluate a math expression with eval() and no builtin access.

    Args:
        expression: Arithmetic expression using Python operators and the math
        module, for example "math.sqrt(81) + 3".

    Returns:
        The evaluated result as a string. Builtins, private attributes, imports,
        comprehensions, and unsupported syntax return an error message.
    """
    try:
        tree = ast.parse(expression, mode="eval")
        _CalculatorValidator().visit(tree)
        result = eval(compile(tree, "<calculator>", "eval"), _CALCULATOR_GLOBALS, {})
    except Exception as exc:
        return f"Error: {type(exc).__name__}: {exc}"
    return str(result)
