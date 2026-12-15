"""Tests for the workflow benchmark (``bots.tools.workflow_benchmark``).

Hermetic and fast: a tiny synthetic match archive (``logs.tar.gz`` with one
decision JSONL), a fake stage runner and real one-liner subprocesses.
The benchmark on the real s6004 archive is opt-in::

    VGAP_BENCH_SLOW=1 PYTHONPATH=. .venv/bin/python -m unittest \
        tests.test_workflow_benchmark -q
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bots.tools import workflow_benchmark as bench

MATCH = bench.ROOT / "arena" / "matches" / "s6004-t50-self-r1-11-std"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
def write_tar(path: Path, entries: dict[str, bytes]) -> Path:
    """A .tar.gz with exactly *entries* (name -> payload)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as archive:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def make_match(
    root: Path,
    *,
    match_id: str = "synthetic-match",
    with_logs: bool = True,
    with_meta: bool = True,
) -> Path:
    """A minimal match directory: match.json plus logs.tar.gz/decisions."""
    match = root / match_id
    match.mkdir(parents=True, exist_ok=True)
    if with_meta:
        (match / "match.json").write_text(
            json.dumps({"match_id": match_id}), encoding="utf-8"
        )
    if with_logs:
        content = root / f"content-{match_id}"
        turn = content / "logs" / "decisions" / "mp" / "turn001"
        turn.mkdir(parents=True)
        (turn / "race1.jsonl").write_text(
            '{"turn": 1, "race": 1, "command": {"name": "speed"}}\n',
            encoding="utf-8",
        )
        with tarfile.open(match / "logs.tar.gz", "w:gz") as archive:
            archive.add(content / "logs", arcname="logs")
    return match


class FakeRunner:
    """Records stage calls; returns fixed timings and optional failures."""

    def __init__(self, fail: str | None = None):
        self.calls: list[dict] = []
        self.fail = fail

    def __call__(self, command, *, cwd=None, env=None):
        self.calls.append({"command": list(command), "cwd": cwd, "env": env})
        failed = self.fail is not None and any(
            self.fail in str(part) for part in command
        )
        code = 2 if failed else 0
        result = {"command": list(command), "seconds": 0.25, "returncode": code}
        if code:
            result["stderr_tail"] = "boom"
        return result


# ---------------------------------------------------------------------------
# archive handling
# ---------------------------------------------------------------------------
class ArchiveTests(unittest.TestCase):
    def test_extracts_logs_and_finds_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match = make_match(root)
            work = root / "work"
            names = bench.extract_archive(match / "logs.tar.gz", work)
            self.assertIn("logs/decisions/mp/turn001/race1.jsonl", names)
            self.assertEqual(
                bench.find_decisions_dir(work),
                work / "logs" / "decisions" / "mp",
            )

    def test_source_archive_is_not_modified(self):
        with tempfile.TemporaryDirectory() as tmp:
            match = make_match(Path(tmp))
            archive = match / "logs.tar.gz"
            before = hashlib.sha256(archive.read_bytes()).hexdigest()
            bench.extract_archive(archive, Path(tmp) / "work")
            after = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertEqual(before, after)

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = write_tar(root / "evil.tar.gz", {"../evil.txt": b"x"})
            with self.assertRaises(ValueError):
                bench.extract_archive(archive, root / "work")
            self.assertFalse((root / "evil.txt").exists())

    def test_missing_decisions_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "logs").mkdir()
            self.assertIsNone(bench.find_decisions_dir(root))

    def test_read_match_id_falls_back_to_directory_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with_meta = make_match(root, match_id="with-meta")
            without = make_match(root, match_id="bare", with_meta=False)
            self.assertEqual(bench.read_match_id(with_meta), "with-meta")
            self.assertEqual(bench.read_match_id(without), "bare")


# ---------------------------------------------------------------------------
# run_series summary
# ---------------------------------------------------------------------------
class SeriesTests(unittest.TestCase):
    def series(self, root: Path, match_id: str = "s6004-t50-self-r1-11-std") -> Path:
        path = root / "cycle-04" / "summary.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps(
                {
                    "matches": [
                        {"match_id": "other", "duration_seconds": 1.0},
                        {
                            "match_id": match_id,
                            "duration_seconds": 125.5,
                            "vpa_replay_seconds": 38.1,
                            "digest_seconds": 5.3,
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        return path

    def test_series_timings_are_renamed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.series(Path(tmp))
            row = bench.series_timings(path, "s6004-t50-self-r1-11-std")
            self.assertEqual(row["match_duration_seconds"], 125.5)
            self.assertEqual(row["vpa_replay_seconds"], 38.1)
            self.assertEqual(row["digest_seconds"], 5.3)
            self.assertEqual(row["source"], str(path))

    def test_unknown_match_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.series(Path(tmp))
            self.assertIsNone(bench.series_timings(path, "nope"))

    def test_find_series_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.series(root)
            self.assertEqual(
                bench.find_series_summary("s6004-t50-self-r1-11-std", root), path
            )
            self.assertIsNone(bench.find_series_summary("nope", root))

    def test_cycle_shares(self):
        shares = bench.cycle_shares(
            {
                "pattern_extraction_seconds": 25.0,
                "decision_digest_seconds": 10.0,
            },
            {"match_duration_seconds": 100.0, "vpa_replay_seconds": 40.0},
        )
        self.assertEqual(shares["pattern_extraction_of_match_pct"], 25.0)
        self.assertEqual(shares["digest_of_match_pct"], 10.0)
        self.assertEqual(shares["vpa_replay_of_match_pct"], 40.0)
        self.assertEqual(bench.cycle_shares({}, {}), {})


# ---------------------------------------------------------------------------
# stage runner / outputs
# ---------------------------------------------------------------------------
class RunnerTests(unittest.TestCase):
    def test_build_env_prepends_repository(self):
        env = bench.build_env({"PYTHONPATH": "/elsewhere"})
        self.assertEqual(env["PYTHONPATH"], f"{bench.ROOT}{os.pathsep}/elsewhere")
        self.assertEqual(bench.build_env({})["PYTHONPATH"], str(bench.ROOT))

    def test_run_command_success(self):
        result = bench.run_command(
            [sys.executable, "-c", "print('ok')"], timeout=60
        )
        self.assertEqual(result["returncode"], 0)
        self.assertGreaterEqual(result["seconds"], 0)
        self.assertNotIn("stdout_tail", result)

    def test_run_command_failure_keeps_tails(self):
        result = bench.run_command(
            [sys.executable, "-c", "import sys; print('out'); sys.exit(3)"],
            timeout=60,
        )
        self.assertEqual(result["returncode"], 3)
        self.assertEqual(result["stdout_tail"], "out")

    def test_output_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            digest = work / "digest"
            digest.mkdir()
            for race in (1, 2):
                (digest / f"race{race}.digest.md").write_text("x", encoding="utf-8")
            (work / "probes.json").write_text(
                json.dumps({"probes": [{}, {}, {}], "errors": [{"error": "bad"}]}),
                encoding="utf-8",
            )
            (work / "analysis.json").write_text(
                json.dumps(
                    {
                        "sources": {"records": 7},
                        "findings": [{"id": "a"}, {"id": "b"}],
                    }
                ),
                encoding="utf-8",
            )
            stats = bench.output_stats(work)
            self.assertEqual(stats["digest_files"], 2)
            self.assertEqual(stats["probes"], 3)
            self.assertEqual(stats["probe_errors"], 1)
            self.assertEqual(stats["analysis_records"], 7)
            self.assertEqual(stats["analysis_findings"], 2)


# ---------------------------------------------------------------------------
# benchmark orchestration
# ---------------------------------------------------------------------------
class BenchmarkTests(unittest.TestCase):
    def test_runs_all_stages_and_sums_timings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match = make_match(root)
            runner = FakeRunner()
            report = bench.benchmark(
                match,
                work_dir=root / "work",
                series_root=None,
                runner=runner,
            )
            self.assertTrue(report["ok"])
            self.assertEqual(len(runner.calls), len(bench.STAGES))
            self.assertEqual(set(report["stages"]), set(bench.STAGES))
            self.assertAlmostEqual(
                report["timings"]["pattern_extraction_seconds"], 0.75
            )
            self.assertGreaterEqual(report["timings"]["total_seconds"], 0)
            self.assertIn("unpack_seconds", report["timings"])
            for call in runner.calls:
                self.assertEqual(call["cwd"], bench.ROOT)
            digest_call = runner.calls[0]["command"]
            self.assertEqual(digest_call[1:3], ["-m", "bots.tools.decision_digest"])
            self.assertIn("decisions", " ".join(digest_call))
            json.dumps(report)  # serialisable

    def test_failed_stage_marks_report_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match = make_match(root)
            report = bench.benchmark(
                match,
                work_dir=root / "work",
                series_root=None,
                runner=FakeRunner(fail="analyze_decisions"),
            )
            self.assertFalse(report["ok"])
            self.assertEqual(report["stages"]["analyze_decisions"]["returncode"], 2)
            self.assertEqual(report["stages"]["decision_digest"]["returncode"], 0)

    def test_series_timings_and_shares_are_joined(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            match = make_match(root, match_id="bench-match")
            summary = root / "cycle-99" / "summary.json"
            summary.parent.mkdir()
            summary.write_text(
                json.dumps(
                    {
                        "matches": [
                            {
                                "match_id": "bench-match",
                                "duration_seconds": 100.0,
                                "vpa_replay_seconds": 40.0,
                                "digest_seconds": 5.0,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            report = bench.benchmark(
                match,
                work_dir=root / "work",
                series_root=root,
                runner=FakeRunner(),
            )
            self.assertEqual(
                report["series"]["match_duration_seconds"], 100.0
            )
            self.assertEqual(
                report["shares"]["pattern_extraction_of_match_pct"], 0.75
            )

    def test_missing_match_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                bench.benchmark(Path(tmp) / "nope", runner=FakeRunner())

    def test_missing_logs_archive_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            match = make_match(Path(tmp), with_logs=False)
            with self.assertRaises(FileNotFoundError):
                bench.benchmark(match, runner=FakeRunner())


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
class CliTests(unittest.TestCase):
    def test_missing_match_returns_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = bench.main(["--match", str(Path(tmp) / "nope")])
            self.assertEqual(code, 2)
            self.assertIn("error:", stderr.getvalue())

    def test_writes_out_report_and_returns_0(self):
        report = {"ok": True, "timings": {"total_seconds": 1.0}}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "bench" / "report.json"
            stdout = io.StringIO()
            with mock.patch.object(
                bench, "benchmark", return_value=report
            ), contextlib.redirect_stdout(stdout):
                code = bench.main(["--match", "x", "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8")), report)
            self.assertEqual(json.loads(stdout.getvalue()), report)

    def test_failed_report_returns_3(self):
        with mock.patch.object(
            bench, "benchmark", return_value={"ok": False}
        ), contextlib.redirect_stdout(io.StringIO()):
            code = bench.main(["--match", "x"])
        self.assertEqual(code, 3)


# ---------------------------------------------------------------------------
# dependencies
# ---------------------------------------------------------------------------
class ImportTests(unittest.TestCase):
    def test_module_imports_only_stdlib(self):
        tree = ast.parse(Path(bench.__file__).read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
            ):
                names.add(node.module.split(".")[0])
        self.assertLessEqual(names, sys.stdlib_module_names)


# ---------------------------------------------------------------------------
# slow: real archive (opt-in)
# ---------------------------------------------------------------------------
@unittest.skipUnless(
    os.environ.get("VGAP_BENCH_SLOW") == "1" and MATCH.is_dir(),
    "set VGAP_BENCH_SLOW=1 to benchmark the real s6004 archive",
)
class SlowBenchmarkTests(unittest.TestCase):
    def test_real_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = bench.benchmark(
                MATCH,
                work_dir=Path(tmp) / "work",
                series_root=bench.DEFAULT_SERIES_ROOT,
            )
        self.assertTrue(report["ok"], report["stages"])
        self.assertGreater(report["timings"]["pattern_extraction_seconds"], 0)
        self.assertIn("series", report)


if __name__ == "__main__":
    unittest.main()
