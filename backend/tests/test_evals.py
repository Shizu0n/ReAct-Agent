import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage


class ScriptedLLM:
    def __init__(self, responses):
        self._responses = iter(responses)

    def invoke(self, messages, tools=None):
        return next(self._responses)


def calculator_then_answer(answer="The answer is 433."):
    return [
        AIMessage(
            content="",
            tool_calls=[{"name": "calculator", "args": {"expression": "17*23+42"}, "id": "c1"}],
        ),
        AIMessage(content=answer),
    ]


CASE = {
    "id": "math-x",
    "category": "math",
    "query": "What is 17 * 23 + sqrt(1764)?",
    "expect_tools": ["calculator"],
    "checks": [{"type": "numeric", "value": 433}],
}


class EvalHarnessTests(unittest.TestCase):
    def test_run_case_executes_async_tool_node(self):
        # Regression: graph.invoke() cannot run the async tool node, so every
        # tool case used to fail with "No synchronous function provided".
        from agent.graph import build_graph
        from evals.evaluate import run_case

        result = run_case(build_graph(llm=ScriptedLLM(calculator_then_answer())), CASE)

        self.assertIsNone(result["error"])
        self.assertEqual(result["tools_used"], ["calculator"])
        self.assertTrue(result["answer_pass"])
        self.assertTrue(result["tool_pass"])

    def _main(self, answer, threshold, tool_threshold=0.0, responses=None):
        from agent.graph import build_graph
        from evals import evaluate

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            argv = [
                "evaluate", "--delay", "0",
                "--threshold", str(threshold), "--tool-threshold", str(tool_threshold),
            ]
            script = responses or calculator_then_answer(answer)
            with (
                patch.object(sys, "argv", argv),
                patch.object(evaluate, "load_cases", return_value=[CASE]),
                patch.object(evaluate, "load_model_environment"),
                patch.object(
                    evaluate,
                    "build_graph",
                    lambda: build_graph(llm=ScriptedLLM(script)),
                ),
                patch.object(evaluate, "RESULTS_JSON", out / "results.json"),
                patch.object(evaluate, "RESULTS_MD", out / "results.md"),
                patch("builtins.print"),
            ):
                return evaluate.main()

    def test_main_exits_zero_at_or_above_threshold(self):
        self.assertEqual(self._main("The answer is 433.", 0.85), 0)

    def test_main_exits_non_zero_below_threshold(self):
        self.assertEqual(self._main("I am not sure.", 0.85), 1)

    def test_main_exits_non_zero_below_tool_threshold(self):
        # Right answer without the expected tool: passes the task gate only.
        direct = [AIMessage(content="433")]
        self.assertEqual(self._main("", 0.85, responses=direct), 0)
        self.assertEqual(self._main("", 0.85, tool_threshold=0.8, responses=direct), 1)


if __name__ == "__main__":
    unittest.main()
