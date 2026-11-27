"""Isolation boundary of the python_executor subprocess.

The AST validator and import hook decide *what* user code may call; these tests
pin down what happens if that layer is ever bypassed: the child must not see
server secrets, must not open sockets, and must stay inside CPU, memory and
output limits.
"""

import os
import subprocess
import sys
import unittest
from unittest import mock

from agent.tools import python_executor, sandbox_environment, sandbox_prelude

POSIX = os.name == "posix"


class SandboxEnvironmentTests(unittest.TestCase):
    def test_environment_drops_server_secrets(self):
        secrets = {
            "GEMINI_API_KEY": "gemini-secret",
            "GROQ_API_KEY": "groq-secret",
            "TAVILY_API_KEY": "tavily-secret",
            "SUPABASE_POOLER_URL": "postgresql://user:pw@host/db",
            "CRON_SECRET": "cron-secret",
        }
        with mock.patch.dict(os.environ, secrets):
            env = sandbox_environment("/tmp/work")

        for name, value in secrets.items():
            self.assertNotIn(name, env)
            self.assertNotIn(value, env.values())
        self.assertEqual(env["HOME"], "/tmp/work")
        self.assertEqual(env["OPENBLAS_NUM_THREADS"], "1")

    def test_executor_passes_only_the_clean_environment(self):
        captured = {}
        real_run = subprocess.run

        def spy(*args, **kwargs):
            captured.update(kwargs)
            captured["argv"] = args[0]
            return real_run(*args, **kwargs)

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gemini-secret"}):
            with mock.patch("agent.tools.subprocess.run", side_effect=spy):
                self.assertEqual(python_executor.invoke({"code": "print(1)"}), "1")

        self.assertNotIn("GEMINI_API_KEY", captured["env"])
        self.assertIn("-I", captured["argv"])
        self.assertIs(captured["stdin"], subprocess.DEVNULL)

    def test_child_runs_in_isolated_mode(self):
        result = python_executor.invoke({"code": "import sys\nprint(sys.flags.isolated)"})
        self.assertEqual(result, "1")


class SandboxPreludeTests(unittest.TestCase):
    def _run_with_prelude(self, code: str, **limits) -> subprocess.CompletedProcess:
        prelude = sandbox_prelude(
            limits.get("cpu", 5), limits.get("memory", 256), limits.get("output", 64)
        )
        return subprocess.run(
            [sys.executable, "-I", "-c", f"{prelude}\n{code}"],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_prelude_blocks_sockets(self):
        result = self._run_with_prelude(
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('127.0.0.1', 9))\n"
            "except PermissionError as exc:\n"
            "    print('blocked:', exc)\n"
        )
        self.assertIn("blocked: network access is disabled", result.stdout)

    @unittest.skipUnless(POSIX, "resource limits are POSIX-only")
    def test_prelude_sets_hard_limits_user_code_cannot_raise(self):
        result = self._run_with_prelude(
            "import resource\n"
            "soft, hard = resource.getrlimit(resource.RLIMIT_AS)\n"
            "print(soft, hard)\n"
            "try:\n"
            "    resource.setrlimit(resource.RLIMIT_AS, (hard * 2, hard * 2))\n"
            "except ValueError:\n"
            "    print('cannot raise')\n",
            memory=128,
        )
        lines = result.stdout.split("\n")
        self.assertEqual(lines[0], f"{128 * 1024 * 1024} {128 * 1024 * 1024}")
        self.assertIn("cannot raise", result.stdout)


@unittest.skipUnless(POSIX, "resource limits are POSIX-only")
class SandboxLimitTests(unittest.TestCase):
    def test_memory_limit(self):
        # 192 MB, not lower: without cached .pyc files the sandbox compiles
        # numpy and sympy at import time, which needs ~150 MB of address space.
        with mock.patch.dict(os.environ, {"PYTHON_EXECUTOR_MEMORY_MB": "192"}):
            result = python_executor.invoke(
                {"code": "data = bytearray(512 * 1024 * 1024)\nprint(len(data))"}
            )
        self.assertTrue(result.startswith("Error: MemoryError"), result)
        self.assertIn("192 MB", result)

    def test_cpu_limit(self):
        with mock.patch.dict(
            os.environ,
            {"PYTHON_EXECUTOR_CPU_SECONDS": "1", "PYTHON_EXECUTOR_TIMEOUT_SECONDS": "20"},
        ):
            result = python_executor.invoke({"code": "while True:\n    pass"})
        self.assertTrue(result.startswith("Error: execution"), result)
        self.assertNotIn("timed out", result)

    def test_output_limit(self):
        with mock.patch.dict(os.environ, {"PYTHON_EXECUTOR_OUTPUT_KB": "4"}):
            result = python_executor.invoke(
                {"code": "for i in range(100000):\n    print('x' * 100)"}
            )
        self.assertEqual(result, "Error: output exceeded the 4 KB limit.")

    def test_wall_clock_timeout_still_applies(self):
        with mock.patch.dict(
            os.environ,
            {"PYTHON_EXECUTOR_TIMEOUT_SECONDS": "1", "PYTHON_EXECUTOR_CPU_SECONDS": "30"},
        ):
            result = python_executor.invoke({"code": "while True:\n    pass"})
        self.assertEqual(result, "Error: execution timed out (1s limit).")


class SandboxRegressionTests(unittest.TestCase):
    def test_user_code_cannot_call_compile(self):
        # compile stays available to importlib (needed when no .pyc is cached).
        # User code is stopped by the AST check first and by the runtime
        # compile guard as a second layer.
        result = python_executor.invoke(
            {"code": "c = __builtins__.compile\nprint(c('1', 'x', 'eval'))"}
        )
        self.assertTrue(result.startswith("Error"), result)

    def test_sympy_lazy_submodule_imports_work(self):
        # Solving a quadratic lazily loads sympy submodules through importlib,
        # which used to trip the import hook ("import '_io' is not allowed").
        result = python_executor.invoke(
            {"code": "x = symbols('x')\nprint(solve(x**2 - 4, x))"}
        )
        self.assertEqual(result, "[-2, 2]")

    def test_importlib_stays_blocked_for_user_code(self):
        result = python_executor.invoke({"code": "import importlib"})
        self.assertTrue(result.startswith("Error: ImportError"), result)


if __name__ == "__main__":
    unittest.main()
