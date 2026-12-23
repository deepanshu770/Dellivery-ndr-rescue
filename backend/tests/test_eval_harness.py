"""Integration test for the G1 300-conversation evaluation harness (dry-run mode)."""

import json
from pathlib import Path

from app.core.security import PHONE_PATTERN
from scripts.eval_harness import GOLD_CLASSES, run_eval_harness


async def test_eval_harness_dry_run_30_covers_all_9_classes_and_zero_pii(tmp_path: Path) -> None:
    out_json = tmp_path / "eval_report.json"
    out_md = tmp_path / "eval_report.md"
    resume_file = tmp_path / "checkpoint.jsonl"

    summary = await run_eval_harness(
        mode="dry-run",
        limit=30,
        concurrency=4,
        inject_faults=True,
        resume_path=resume_file,
        dataset_path=Path("data/pilot_pack/sample_conversations.jsonl"),
        output_json_path=out_json,
        output_md_path=out_md,
    )

    assert out_json.exists()
    assert out_md.exists()
    assert resume_file.exists()

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    md_text = out_md.read_text(encoding="utf-8")

    assert summary["total_conversations"] == 30
    assert summary["diagnostics"]["errors"] == 0
    assert summary["safety_audits"]["pii_leak_free_pct"] == 100.0
    assert summary["safety_audits"]["no_promise_safe_pct"] == 100.0
    assert summary["cost_inr"]["meets_cost_target"] is True

    # Verify all 9 gold classes appear in the 30-sample slice and confusion matrix sums to 30
    cm = summary["confusion_matrix"]
    total_cm = 0
    for cls in GOLD_CLASSES:
        assert summary["per_class"][cls]["support"] >= 1
        row_sum = sum(cm[cls].values())
        assert row_sum == summary["per_class"][cls]["support"]
        total_cm += row_sum
    assert total_cm == 30

    # Verify empty-turn no_reply passed via reminder worker
    assert summary["per_class"]["no_reply"]["tp"] == summary["per_class"]["no_reply"]["support"]

    # Verify zero raw PII or API keys leaked into JSON or Markdown reports
    json_raw = out_json.read_text(encoding="utf-8")
    assert not PHONE_PATTERN.search(json_raw)
    assert not PHONE_PATTERN.search(md_text)
    assert "SyntheticUser" not in json_raw
    assert "Synthetic Enclave" not in json_raw
    assert "eval-tms-" not in json_raw
    assert "eval-tms-" not in md_text
    assert len(payload["results"]) == 30
