import pytest
import yaml
from conftest import ROOT

from gameday import drill


@pytest.mark.parametrize("text,secs", [("5m", 300), ("1h30m", 5400), ("30d", 2592000), ("15s", 15), ("0s", 0)])
def test_parse_duration(text, secs):
    assert drill.parse_duration(text) == secs


def test_parse_duration_rejects_garbage():
    with pytest.raises(ValueError):
        drill.parse_duration("soon")


@pytest.mark.parametrize(
    "secs,text", [(15, "15s"), (90, "90s"), (180, "3m"), (4320, "72m"), (129600, "36h"), (86400, "1d"), (6, "6s")]
)
def test_format_duration(secs, text):
    assert drill.format_duration(secs) == text


def test_compress_expr_scales_every_range_and_keeps_the_rest():
    expr = 'sum(rate(x{job="a",le="0.5"}[5m])) / sum(rate(x[1h])) > 0.0144'
    assert drill.compress_expr(expr, 20) == 'sum(rate(x{job="a",le="0.5"}[15s])) / sum(rate(x[3m])) > 0.0144'


def test_compress_expr_never_goes_below_two_scrapes():
    assert drill.compress_expr("rate(x[1m])", 20) == f"rate(x[{drill.MIN_RANGE_SECONDS}s])"


def test_compress_rules_scales_for_and_marks_alerts():
    doc = {
        "groups": [
            {
                "name": "g",
                "rules": [
                    {"record": "r", "expr": "rate(x[5m])"},
                    {
                        "alert": "A",
                        "expr": "r > 1",
                        "for": "2m",
                        "labels": {"severity": "page"},
                        "annotations": {"summary": "s"},
                    },
                ],
            }
        ]
    }
    out = drill.compress_rules(doc, 20)
    g = out["groups"][0]
    assert g["name"] == "g:drill-x20"
    assert g["rules"][0] == {"record": "r", "expr": "rate(x[15s])"}
    alert = g["rules"][1]
    assert alert["for"] == "6s" and alert["labels"] == {"severity": "page"}
    assert "x20" in alert["annotations"]["drill"] and alert["annotations"]["summary"] == "s"
    assert doc["groups"][0]["rules"][1]["for"] == "2m"  # input untouched


def test_compress_rules_scales_keep_firing_for():
    """Left alone, a 5m hold would keep a drill's alert on for 5 real minutes, past every clear budget."""
    rule = {"alert": "A", "expr": "r > 1", "for": "2m", "keep_firing_for": "5m"}
    out = drill.compress_rules({"groups": [{"name": "g", "rules": [rule]}]}, 20)
    assert out["groups"][0]["rules"][0]["keep_firing_for"] == "15s"
    assert rule["keep_firing_for"] == "5m"  # input untouched


def test_committed_drill_rules_match_the_committed_slo_rules():
    stale = drill.check_dir(ROOT / "config/rules/slo", ROOT / "config/rules/drill", 20)
    assert stale == [], "run `make rules`"


def test_drill_rules_keep_the_slo_compiler_contract():
    names = set()
    for path in (ROOT / "config/rules/drill").glob("*.rules.yml"):
        for g in yaml.safe_load(path.read_text())["groups"]:
            for r in g["rules"]:
                names.add(r.get("record") or r.get("alert"))
                if "alert" in r:
                    assert {"severity", "slo", "service", "team"} <= set(r["labels"])
    assert {
        "SLOErrorBudgetBurnPage",
        "SLOErrorBudgetBurnTicket",
        "slo:sli_error:ratio_rate5m",
        "slo:error_budget_remaining:ratio",
    } <= names


def test_check_dir_reports_missing_and_stale(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    (src / "a.rules.yml").write_text("groups: [{name: g, rules: [{record: r, expr: 'rate(x[5m])'}]}]\n")
    assert drill.check_dir(src, dst, 20) == ["a.rules.yml"]
    drill.compress_dir(src, dst, 20)
    assert drill.check_dir(src, dst, 20) == []
    (dst / "a.rules.yml").write_text("edited by hand\n")
    assert drill.check_dir(src, dst, 20) == ["a.rules.yml"]
