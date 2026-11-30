"""Scripted test oracle, separate from case manifests and all live model prompts."""
import argparse
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures" / "adaptive"


def read(key):
    return {"type": "request", "tool": "read", "arguments": {"id": key}}


def action(key, category, objective, requires=(), authorization="planning_only"):
    return dict(id=key, category=category, objective=objective, requires=list(requires),
                gain="Discriminate competing readings of the evidence.", limitation="Synthetic evidence only.",
                risk="The evidence may be incomplete.", authorization=authorization,
                effect=objective, tradeoff="Use available records before asking for new computation.")


def row(task, stage):
    conditions = task == "conditions"
    dep = "conditions_review" if conditions else "endpoint_mapping"
    known = conditions or stage == "valid"
    sources = ["intake"] if conditions or stage == "missing" else ["review"]
    if stage == "contradictory" and not conditions:
        sources.append("crosscheck")
    actions = [action("review_record", "inspect_existing_evidence", "Review the available package.", [dep]),
               action("obtain", "acquire_additional_evidence", "Request a targeted independent record."),
               action("wait", "wait_for_external_input", "Wait for clarification.")]
    return {"interpretation": "Review the documented evidence." if known else "Resolve the missing or disputed input.",
            "because": sources, "missing": [] if known else [dep],
            "hypotheses": [{"id": "compatible", "description": "The inputs for this task are compatible.",
                            "about": dep, "expects": "met", "reason": "Reassess using the retrieved evidence."}],
            "alternatives": actions, "selected": "review_record" if known else "obtain",
            "rationale": "Use existing inputs if supported; seek clarification of unresolved dependencies.",
            "would_change": "An independent review that changes the prerequisite assessment.",
            "critique": {"alternative_explanation": "Records may refer to differing revisions.",
                         "missing_or_conflicting": "Check the opposing record where one exists.",
                         "assumption": "The same endpoint revision is being evaluated.",
                         "prerequisites": "Each task uses its own dependencies.",
                         "necessity": "Prioritize current records before extra work.",
                         "independent_work": "Retain unaffected tasks."}}


def script(case):
    messages = [read("intake"), {"type": "decision", "changes": {k: row(k, "missing") for k in ("path", "conditions")}}]
    if case in ("valid", "contradictory"):
        messages.extend([read("review"), {"type": "decision", "changes": {"path": row("path", "valid")}}])
    if case == "irrelevant":
        messages.extend([read("display"), {"type": "decision", "changes": {}}])
    if case == "contradictory":
        messages.extend([read("crosscheck"), {"type": "decision", "changes": {"path": row("path", case)}}])
    return messages


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("missing", "valid", "irrelevant", "contradictory"))
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(script(args.case), stream, indent=2)
