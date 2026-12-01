"""Local CLI for the decision engine. Never sends drawing data to a model."""
import argparse
import json
import sys
from pathlib import Path

from review_engine import evaluate_numeric, screening_to_decision, summarize


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate a local reviewed plan")
    parser.add_argument("input", type=Path, help="JSON plan with local review data")
    args = parser.parse_args(argv)
    try:
        obj = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(obj, dict) or not isinstance(obj.get("items"), dict):
            raise ValueError("expected object with plan and items")
        decisions = {}
        for key, item in obj["items"].items():
            if not isinstance(item, dict):
                raise ValueError("invalid item " + key)
            mode = item.get("mode")
            if mode == "screening":
                decisions[key] = screening_to_decision(item.get("payload"))
            elif mode == "reviewed_numeric":
                decisions[key] = evaluate_numeric(item.get("rule"), item.get("fact"),
                                                  item.get("gates"))
            else:
                raise ValueError("unsupported mode for " + key)
        report = summarize(obj.get("plan"), decisions)
        print(json.dumps({"coverage": report, "decisions": decisions},
                         ensure_ascii=False, indent=2, allow_nan=False))
        return 0  # evaluation completed, NOT a compliance pass
    except (OSError, ValueError, TypeError) as exc:
        print("Invalid review input: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
