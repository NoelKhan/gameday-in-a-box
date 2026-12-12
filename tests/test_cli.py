import json

from conftest import FIXTURES, SCENARIOS

from gameday.cli import main


def test_run_replay_writes_a_passing_report(tmp_path, capsys):
    rc = main(
        [
            "run",
            str(SCENARIOS / "dependency-5xx.yaml"),
            "--replay",
            str(FIXTURES / "dependency-5xx-pass.jsonl"),
            "--out",
            str(tmp_path),
        ]
    )
    assert rc == 0
    (run_dir,) = tmp_path.iterdir()
    assert json.loads((run_dir / "timeline.json").read_text())["verdict"] == "pass"
    assert "PASS" in (run_dir / "report.md").read_text()


def test_run_replay_fail_exit_code(tmp_path):
    rc = main(
        [
            "run",
            str(SCENARIOS / "dependency-5xx.yaml"),
            "--replay",
            str(FIXTURES / "dependency-5xx-pass.jsonl"),
            "--out",
            str(tmp_path),
            "--timeout-scale",
            "0.1",
        ]
    )
    assert rc == 1


def test_report_rerenders(tmp_path):
    main(
        [
            "run",
            str(SCENARIOS / "db-latency.yaml"),
            "--replay",
            str(FIXTURES / "db-latency-pass.jsonl"),
            "--out",
            str(tmp_path),
        ]
    )
    (run_dir,) = tmp_path.iterdir()
    (run_dir / "report.md").unlink()
    assert main(["report", str(run_dir)]) == 0
    assert (run_dir / "report.md").exists()


def test_validate_and_rules_check(capsys):
    assert main(["validate", *map(str, SCENARIOS.glob("*.yaml"))]) == 0
    assert main(["rules", "--check"]) == 0
