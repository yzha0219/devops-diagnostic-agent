"""Compare latest evaluation results against the committed baseline to block regressions in CI."""
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

BASELINE_FILE = ROOT / "evaluation" / "baseline_results.json"
LATEST_FILE = ROOT / "evaluation" / "latest_results.json"


# Minimum hard thresholds enforced for every case
THRESHOLDS = {
    "tool_recall": 1.0,
    "diagnosis_accuracy": 1.0,
    "evidence_recall": 1.0,
    "duplicate_tool_call_rate": 0.0,
}


def load_results(path: Path) -> dict:
    """Load an evaluation report JSON file."""

    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def check_new_case(case_id: str, result: dict) -> list[str]:
    """Validate a newly added case (with no prior baseline entry) against hard quality thresholds."""

    failures = []

    if not result.get("passed", False):
        failures.append("Case evaluation failed")

    for metric in ("tool_recall", "diagnosis_accuracy", "evidence_recall"):
        actual = result.get(metric)
        threshold = THRESHOLDS[metric]

        if actual is None:
            failures.append(f"{metric} is missing")
            continue

        if actual < threshold:
            failures.append(
                f"{metric} below threshold: "
                f"expected >= {threshold}, got {actual}"
            )

    dup_rate = result.get("duplicate_tool_call_rate")
    dup_threshold = THRESHOLDS["duplicate_tool_call_rate"]
    if dup_rate is None:
        failures.append("duplicate_tool_call_rate is missing")
    elif dup_rate > dup_threshold:
        failures.append(
            f"duplicate_tool_call_rate exceeds threshold: "
            f"{dup_rate} > {dup_threshold}"
        )

    if not result.get("first_tool_correct", False):
        failures.append("First tool selection is incorrect")

    if result.get("unexpected_tools"):
        failures.append(
            f"Unexpected tools: {result['unexpected_tools']}"
        )

    if result.get("forbidden_tool_violations"):
        failures.append(
            f"Forbidden tool violations: "
            f"{result['forbidden_tool_violations']}"
        )

    if result.get("forbidden_terms_found"):
        failures.append(
            f"Forbidden terms found: {result['forbidden_terms_found']}"
        )

    if not result.get("report_complete", False):
        failures.append("Final report is incomplete")

    return failures


def check_case(
    case_id: str,
    baseline: dict,
    latest: dict,
) -> list[str]:
    """Verify that an existing case neither regressed against baseline nor dropped below thresholds."""

    failures = []

    if not latest.get("passed", False):
        failures.append("Case evaluation failed")

    # Higher-is-better quality metrics
    higher_is_better = [
        "tool_recall",
        "diagnosis_accuracy",
        "evidence_recall",
    ]

    for metric in higher_is_better:
        old = baseline.get(metric)
        new = latest.get(metric)
        threshold = THRESHOLDS[metric]

        if old is None or new is None:
            failures.append(f"{metric} is missing")
            continue

        if new < threshold:
            failures.append(
                f"{metric} below threshold: {new} < {threshold}"
            )
        elif new < old:
            failures.append(
                f"{metric} regressed: {old} -> {new}"
            )

    # Lower-is-better efficiency metric
    metric = "duplicate_tool_call_rate"
    old = baseline.get(metric)
    new = latest.get(metric)
    threshold = THRESHOLDS[metric]

    if old is None or new is None:
        failures.append(f"{metric} is missing")
    else:
        if new > threshold:
            failures.append(
                f"{metric} exceeds threshold: {new} > {threshold}"
            )
        elif new > old:
            failures.append(
                f"{metric} regressed: {old} -> {new}"
            )

    if not latest.get("first_tool_correct", False):
        failures.append("First tool selection is incorrect")

    if latest.get("unexpected_tools"):
        failures.append(
            f"Unexpected tools: {latest['unexpected_tools']}"
        )

    if latest.get("forbidden_tool_violations"):
        failures.append(
            f"Forbidden tool violations: "
            f"{latest['forbidden_tool_violations']}"
        )

    if latest.get("forbidden_terms_found"):
        failures.append(
            f"Forbidden terms found: {latest['forbidden_terms_found']}"
        )

    if not latest.get("report_complete", False):
        failures.append("Final report is incomplete")

    return failures

def main():
    baseline = load_results(BASELINE_FILE)
    latest = load_results(LATEST_FILE)

    baseline_cases = {
        item["case_id"]: item
        for item in baseline["results"]
    }

    latest_cases = {
        item["case_id"]: item
        for item in latest["results"]
    }

    regression_count = 0

    print("\n========== Regression Test ==========")

    # 1. Verify no baseline case was accidentally dropped.
    for case_id in baseline_cases:
        if case_id not in latest_cases:
            regression_count += 1
            print(f"\nFAIL: {case_id}")
            print("  Case is missing from latest results")

    # 2. Check every case present in the latest evaluation report.
    for case_id, result in latest_cases.items():

        # Newly added case with no baseline history
        if case_id not in baseline_cases:
            failures = check_new_case(case_id, result)

            if failures:
                regression_count += 1
                print(f"\nFAIL: {case_id} (NEW CASE)")
                for failure in failures:
                    print(f"  - {failure}")
            else:
                print(f"\nNEW CASE PASS: {case_id}")

            continue

        failures = check_case(
            case_id,
            baseline_cases[case_id],
            result,
        )

        if failures:
            regression_count += 1
            print(f"\nFAIL: {case_id}")

            for failure in failures:
                print(f"  - {failure}")

        else:
            print(f"\nPASS: {case_id}")

    # 3. Print final regression summary and exit non-zero on any failure.
    print("\n========== Regression Summary ==========")
    print(f"Baseline cases: {len(baseline_cases)}")
    print(f"Latest cases: {len(latest_cases)}")
    print(f"Regressions: {regression_count}")

    if regression_count:
        print("\nREGRESSION TEST FAILED")
        sys.exit(1)

    print("\nREGRESSION TEST PASSED")
    sys.exit(0)


if __name__ == "__main__":
    main()