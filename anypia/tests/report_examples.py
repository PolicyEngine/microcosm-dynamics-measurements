"""Summarize comparisons already executed by test_examples.py."""
from __future__ import annotations

import json
from pathlib import Path


def clear_summary(work: Path) -> None:
    """An incomplete set of comparisons cannot support either report."""
    (work / "example-results.json").unlink(missing_ok=True)
    (work / "example-results-table.md").unlink(missing_ok=True)


def main() -> None:
    work = Path(__file__).resolve().parents[1] / "work"
    clear_summary(work)
    results = [json.loads((work / "examples" / f"sample-{number:02d}" / "comparison.json").read_text())
               for number in range(1, 31)]
    embedded = json.loads((work / "examples/embedded-source-sample/comparison.json").read_text())
    summary = {
        "all_distinct_examples": 31,
        "guide_examples": 30,
        "status": {status: sum(result["status"] == status for result in results)
                   for status in ("ran", "refused", "inconsistent", "crashed")},
        "reproduced_all_documented_fields": sum(result["reproduced"] for result in results),
        "different": sum(bool(result["different"]) for result in results),
        "pinned_known_differences": sum(result["known_difference"] for result in results),
        "source_computation_year": 2025,
        "guide_computation_year": 2026,
        "embedded_source_example": embedded,
        "results": results,
    }
    (work / "example-results.json").write_text(json.dumps(summary, indent=2) + "\n")
    table = ["| Guide sample | Result | Differences |",
             "|---|---|---|"]
    for result in results:
        if result["status"] != "ran":
            state = f"Calculator status {result['status']}"
        elif result["reproduced"]:
            state = "All documented fields reproduced"
        else:
            state = "Documented output differs" + (" (pinned)" if result["known_difference"] else "")
        notes = [f"{field}: expected {amounts['expected']}, observed {amounts['actual']}"
                 for field, amounts in result["different"].items()]
        table.append(f"| {result['number']} (PDF p. {result['guide_pdf_page']}) | {state} | {'; '.join(notes) or '—'} |")
    (work / "example-results-table.md").write_text("\n".join(table) + "\n")
    print(json.dumps({key: value for key, value in summary.items() if key not in {"results", "embedded_source_example"}}, indent=2))


if __name__ == "__main__":
    main()
