"""Model-independent, fail-closed decision primitives.

Inputs are local, human-reviewed data. The engine validates structure and
arithmetic, not the truth of approvals or the content of referenced artifacts.
Do not pass LLM-generated attestations as trusted inputs.
"""
from decimal import Decimal, InvalidOperation
import re

STATES = ("COMPLIANT", "NONCOMPLIANT", "UNKNOWN", "NOT_APPLICABLE")
UNITS = ("mm", "m", "m2", "Pa", "h", "count")
COMPARATORS = ("ge", "le")
HASH = re.compile(r"[0-9a-f]{64}")


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def digest(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def number(value):
    # Decimal strings avoid binary float roundoff and accidental bools.
    if not isinstance(value, str) or not value.strip():
        raise ValueError("decimal string required")
    try:
        n = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal") from exc
    if not n.is_finite():
        raise ValueError("non-finite decimal")
    return n


def approved(record):
    """An explicit local attestation, NOT an independently verified signature."""
    return (isinstance(record, dict)
            and record.get("review_status") == "approved"
            and nonblank(record.get("reviewer"))
            and nonblank(record.get("review_id")))


def source_valid(source):
    return (isinstance(source, dict)
            and all(nonblank(source.get(k)) for k in
                    ("standard", "edition", "clause", "locator"))
            and digest(source.get("artifact_sha256")))


def evidence_valid(evidence, kind):
    return (isinstance(evidence, dict) and evidence.get("kind") == kind
            and nonblank(evidence.get("artifact_id"))
            and digest(evidence.get("artifact_sha256"))
            and nonblank(evidence.get("locator"))
            and nonblank(evidence.get("method")))


def result(state, reason, **extra):
    return {"status": state, "reason": reason, **extra}


def evaluate_numeric(rule, fact, gates):
    """Compare a trusted, reviewed measurement interval to an inclusive limit.

    Direct API callers must enforce their own trust boundary; the CLI uses
    review_trust to require an independent manifest and artifact byte hashes.

    A numeric rule is a single, already interpreted predicate. Applicability
    and exceptions must be resolved by the local reviewer. Unknown blocks
    both pass and fail; no automatic unit conversions or tolerance guessing.
    """
    if not all(isinstance(v, dict) for v in (rule, fact, gates)):
        return result("UNKNOWN", "invalid_input")
    if not approved(rule) or not source_valid(rule.get("source")):
        return result("UNKNOWN", "rule_unapproved_or_untraceable")
    if not nonblank(rule.get("rule_id")) or not nonblank(rule.get("revision")):
        return result("UNKNOWN", "rule_identity_missing")
    if not nonblank(rule.get("quantity")) or rule.get("unit") not in UNITS:
        return result("UNKNOWN", "unsupported_quantity_or_unit")
    if rule.get("operator") not in COMPARATORS:
        return result("UNKNOWN", "unsupported_operator")
    if not approved(fact):
        return result("UNKNOWN", "fact_unapproved")
    if (fact.get("rule_id"), fact.get("rule_revision")) != (
            rule["rule_id"], rule["revision"]):
        return result("UNKNOWN", "rule_fact_identity_mismatch")
    if gates.get("input_complete") is not True or gates.get("scope_complete") is not True:
        return result("UNKNOWN", "input_or_scope_incomplete")
    if not evidence_valid(fact.get("applicability_evidence"), "applicability"):
        return result("UNKNOWN", "applicability_evidence_missing")
    applicability = fact.get("applicable")
    if applicability is False:
        return result("NOT_APPLICABLE", "reviewed_exclusion")
    if applicability is not True:
        return result("UNKNOWN", "applicability_unresolved")
    if (fact.get("quantity"), fact.get("unit")) != (rule["quantity"], rule["unit"]):
        return result("UNKNOWN", "quantity_or_unit_mismatch")
    if not evidence_valid(fact.get("measurement_evidence"), "measurement"):
        return result("UNKNOWN", "measurement_evidence_missing")
    try:
        lo, hi, limit = map(number, (fact.get("lower"), fact.get("upper"),
                                     rule.get("limit")))
    except ValueError:
        return result("UNKNOWN", "invalid_decimal")
    if lo > hi:
        return result("UNKNOWN", "invalid_interval")
    if rule["operator"] == "ge":
        status = ("COMPLIANT" if lo >= limit else
                  "NONCOMPLIANT" if hi < limit else "UNKNOWN")
    else:
        status = ("COMPLIANT" if hi <= limit else
                  "NONCOMPLIANT" if lo > limit else "UNKNOWN")
    return result(status, "interval_overlaps_threshold" if status == "UNKNOWN"
                  else "interval_comparison", lower=str(lo), upper=str(hi),
                  limit=str(limit), unit=rule["unit"])


def screening_to_decision(payload):
    """Legacy candidate-screening output can NEVER certify compliance."""
    if not isinstance(payload, dict):
        return result("UNKNOWN", "invalid_screening_payload")
    flag = payload.get("screening_status")
    if flag not in ("NO_FLAG", "FLAG", "UNKNOWN"):
        flag = "UNKNOWN"
    return result("UNKNOWN", "candidate_screening_only", screening_status=flag)


def summarize(plan, decisions):
    """Plan must be independently defined; no inference of missing work.

    Each plan ID represents one rule/object/scope obligation. Decisions keyed
    by ID. An empty or incomplete plan never implies full project coverage.
    """
    if (not isinstance(plan, list) or not all(nonblank(x) for x in plan)
            or len(set(plan)) != len(plan) or not isinstance(decisions, dict)
            or set(decisions).difference(plan)):
        raise ValueError("invalid, duplicate or out-of-plan obligation IDs")
    counts = {s: 0 for s in STATES}
    missing = []
    for key in plan:
        d = decisions.get(key)
        if key not in decisions:
            missing.append(key)
            continue
        if not isinstance(d, dict) or d.get("status") not in STATES:
            raise ValueError("invalid decision for " + key)
        counts[d["status"]] += 1
    n = len(plan)
    executed = n - len(missing)
    resolved = executed - counts["UNKNOWN"]
    return {"planned": n, "executed": executed, "not_executed": len(missing),
            "missing_ids": missing, "counts": counts,
            "execution_coverage": executed / n if n else None,
            "resolution_coverage": resolved / n if n else None,
            "project_compliance": "NOT_ASSESSED"}
