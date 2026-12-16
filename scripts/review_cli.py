"""Local CLI for the decision engine. Never sends drawing data to a model."""
import argparse
import json
import sys
from pathlib import Path

from review_engine import evaluate_numeric, screening_to_decision, summarize, result
from review_trust import trust_reason


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate a local reviewed plan")
    parser.add_argument("input", type=Path, help="JSON plan or cross-view case directory")
    parser.add_argument("--trusted-manifest", type=Path,
                        help="Reviewer-controlled approval manifest; absent means UNKNOWN")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--freeze", type=Path, help="Operator only: copy inputs to a new directory")
    mode.add_argument("--pin", help="Independently retained SHA-256 of frozen case")
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--actions", nargs="*", help="Host action prefix; empty lists available tools")
    policy.add_argument("--replay", type=Path, help="Recompute saved report from the pinned case")
    parser.add_argument("--save", type=Path, help="Create a new UTF-8 case report without overwrite")
    args = parser.parse_args(argv)
    case_options = any(x is not None for x in (args.actions, args.save, args.replay))
    if args.pin is not None or args.freeze or case_options or args.input.is_dir():
        if args.trusted_manifest or (args.freeze and case_options):
            parser.error("case screening, freeze and formal approval are separate modes")
        from review_agent import run_cli
        return run_cli(args)
    try:
        obj = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(obj, dict) or not isinstance(obj.get("items"), dict):
            raise ValueError("expected object with plan and items")
        manifest = (json.loads(args.trusted_manifest.read_text(encoding="utf-8"))
                    if args.trusted_manifest else None)
        root = args.trusted_manifest.parent if args.trusted_manifest else None
        decisions = {}
        for key, item in obj["items"].items():
            if not isinstance(item, dict):
                raise ValueError("invalid item " + key)
            mode = item.get("mode")
            if mode == "screening":
                decisions[key] = screening_to_decision(item.get("payload"))
            elif mode == "reviewed_numeric":
                reason = trust_reason(obj.get("plan"), key, item, manifest, root)
                decisions[key] = (result("UNKNOWN", reason) if reason else
                                  evaluate_numeric(item.get("rule"), item.get("fact"),
                                                   item.get("gates")))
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
    if sys.argv[1:2] == ["owner-screen"]:
        from owner_cold import cli
        sys.exit(cli(sys.argv[2:]))
    if sys.argv[1:2] == ["owner"]:
        from owner_review import cli
        sys.exit(cli(sys.argv[2:]))
    if sys.argv[1:2] == ["original"]:
        from dwg_question import cli
        sys.exit(cli(sys.argv[2:]))
    if sys.argv[1:2] == ["dwg"]:
        from dwg_evidence import cli
        sys.exit(cli(sys.argv[2:]))
    sys.exit(main())
