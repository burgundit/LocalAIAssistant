"""Reproducible offline benchmark on synthetic code. No API or account usage."""
import json
import tempfile
from pathlib import Path

from lumi_hybrid import build


def benchmark():
    tasks = ("retry_save", "calculate_fare", "validate_route", "load_config",
             "choose_vehicle")
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for i in range(40):
            task = tasks[i] if i < len(tasks) else f"unrelated_{i}"
            (root / f"module_{i}.py").write_text(
                "# example implementation details\n" * 900 +
                f"def {task}(): return {i}\n", encoding="utf-8")
        for i, task in enumerate(tasks):
            result = build(root, task, no_model=True, no_cache=True)
            metrics = result.metrics()
            metrics["evidence_found"] = f"def {task}(): return {i}" in result.wire_content()
            rows.append(metrics)
        assert all(row["evidence_found"] for row in rows)
    total_before = sum(row["scanned_estimated_tokens"] for row in rows)
    total_after = sum(row["delivered_estimated_tokens"] for row in rows)
    legacy = sum(row["legacy_pack_estimated_tokens"] for row in rows)
    return {"cases": len(rows), "evidence_found": sum(row["evidence_found"] for row in rows),
            "full_scan_estimated_tokens": total_before,
            "delivered_estimated_tokens": total_after,
            "reduction_pct": round(100 * (1 - total_after / total_before), 2),
            "legacy_pack_estimated_tokens": legacy,
            "legacy_pack_reduction_pct": round(100 * (1 - total_after / legacy), 2),
            "basis": "Synthetic full source and legacy full pack vs compact MCP response, not billing",
            "rows": rows}


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
