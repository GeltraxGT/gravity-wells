"""Slice B tests: SPEC/bench/CLI static checks + graceful core absence.

These must pass whether or not the gravitywells core (Slice A) is
present: without core, bench/CLI exit 2 and fabricate nothing; with
core, they run for real (writing only to a temp output path).
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = REPO_ROOT / "SPEC.md"
BENCHMARK = REPO_ROOT / "bench" / "benchmark.py"
RESULTS = REPO_ROOT / "bench" / "results.json"
CLI = REPO_ROOT / "bin" / "wells"

CORE_PRESENT = importlib.util.find_spec("gravitywells") is not None or (
    REPO_ROOT / "gravitywells" / "__init__.py"
).exists()


def run(*args):
    return subprocess.run(
        [sys.executable, *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=120,
    )


class TestSpec(unittest.TestCase):
    def test_spec_exists_and_is_honest_about_status(self):
        text = SPEC.read_text(encoding="utf-8")
        self.assertIn("not an IETF RFC", text)
        self.assertIn("simulation", text.lower())

    def test_spec_covers_required_topics(self):
        text = SPEC.read_text(encoding="utf-8").lower()
        for topic in (
            "locality cost",
            "migration cost",
            "cooldown",
            "hysteresis",
            "thrash",
            "well formation",
            "mass lying",
            "migration storm",
            "honest limits",
            "herfindahl",
        ):
            self.assertIn(topic, text, topic)


class TestBenchmarkStatic(unittest.TestCase):
    def test_benchmark_covers_contract_scenarios_and_policies(self):
        text = BENCHMARK.read_text(encoding="utf-8")
        for name in ("stable", "shifting", "oscillating",
                     "static", "greedy", "gravity"):
            self.assertIn(name, text, name)
        self.assertIn("results.json", text)
        self.assertIn("methodology", text)

    def test_benchmark_never_fabricates(self):
        text = BENCHMARK.read_text(encoding="utf-8")
        self.assertIn("return 2", text)
        self.assertIn("fabricat", text.lower())


class TestCliStatic(unittest.TestCase):
    def test_cli_exists_with_demo_and_bench(self):
        text = CLI.read_text(encoding="utf-8")
        self.assertIn("demo", text)
        self.assertIn("bench", text)

    def test_cli_usage_errors_exit_1(self):
        self.assertEqual(run(str(CLI)).returncode, 1)
        self.assertEqual(run(str(CLI), "bogus").returncode, 1)

    def test_cli_help_exits_0(self):
        self.assertEqual(run(str(CLI), "--help").returncode, 0)


class TestGracefulAbsenceOrRealRun(unittest.TestCase):
    def test_benchmark_exit_code_and_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            proc = run(str(BENCHMARK), "--output", str(out),
                       "--ticks", "60", "--seeds", "42", "7")
            if CORE_PRESENT:
                self.assertEqual(proc.returncode, 0, proc.stderr)
                data = json.loads(out.read_text(encoding="utf-8"))
                self.assertIn("methodology", data)
                for scenario in ("stable", "shifting", "oscillating"):
                    for policy in ("static", "greedy", "gravity"):
                        entry = data["scenarios"][scenario][policy]
                        self.assertIn("total_cost", entry["averaged"])
                        self.assertEqual(len(entry["per_seed"]), 2)
            else:
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("gravitywells", proc.stderr)
                self.assertFalse(out.exists(),
                                 "no results may be fabricated without core")

    def test_cli_demo_exit_code(self):
        proc = run(str(CLI), "demo")
        if CORE_PRESENT:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("gravity", proc.stdout)
        else:
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("gravitywells", proc.stderr)

    def test_cli_bench_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            proc = run(str(CLI), "bench", "--output", str(out),
                       "--ticks", "60", "--seeds", "42")
            if CORE_PRESENT:
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue(out.exists())
            else:
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertFalse(out.exists())

    def test_committed_results_if_present_are_well_formed(self):
        # results.json is generated at integration from the real core;
        # absent is correct before that. If present it must carry
        # methodology and all scenario/policy pairs.
        if not RESULTS.exists():
            self.skipTest("bench/results.json not generated yet (deferred)")
        data = json.loads(RESULTS.read_text(encoding="utf-8"))
        self.assertIn("methodology", data)
        for scenario in ("stable", "shifting", "oscillating"):
            for policy in ("static", "greedy", "gravity"):
                self.assertIn("averaged", data["scenarios"][scenario][policy])


if __name__ == "__main__":
    unittest.main()
