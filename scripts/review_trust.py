"""Local approval manifest and artifact integrity gate, not a signature system.

The manifest must be curated outside the agent's write boundary by the
reviewer/operator. No approval or manifest generation is exposed in the CLI.
"""
import hashlib
import hmac
import json
from pathlib import Path


def canonical_hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False)
                          .encode("utf-8")).hexdigest()


def artifact_matches(root, artifacts, evidence):
    if not isinstance(evidence, dict) or not isinstance(artifacts, dict):
        return False
    key, expected = evidence.get("artifact_id"), evidence.get("artifact_sha256")
    if not isinstance(key, str) or not isinstance(expected, str):
        return False
    name = artifacts.get(key)
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        return False
    try:
        root = Path(root).resolve(strict=True)
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            return False
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(chunk)
        return hmac.compare_digest(h.hexdigest(), expected)
    except (OSError, RuntimeError, ValueError, TypeError):
        return False


def trust_reason(plan, key, item, manifest, root):
    if not isinstance(manifest, dict):
        return "trusted_manifest_missing"
    try:
        if manifest.get("plan_sha256") != canonical_hash(plan):
            return "approved_plan_mismatch"
        approvals = manifest.get("approvals")
        if not isinstance(approvals, dict) or approvals.get(key) != canonical_hash(item):
            return "approved_item_mismatch"
        rule, fact = item.get("rule"), item.get("fact")
        if not isinstance(rule, dict) or not isinstance(fact, dict):
            return "invalid_reviewed_item"
        evidence = [rule.get("source"), fact.get("applicability_evidence")]
        if fact.get("applicable") is not False:
            evidence.append(fact.get("measurement_evidence"))
        if not all(artifact_matches(root, manifest.get("artifacts"), e) for e in evidence):
            return "artifact_missing_or_hash_mismatch"
        return None
    except (ValueError, TypeError):
        return "invalid_trust_payload"
