"""Run the local GNU LibreDWG converter and emit a JSON conversion receipt."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

import ezdxf


def file_sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def convert(source, output, converter, timeout=90):
    source, output, converter = (Path(path).absolute() for path in (source, output, converter))
    result = {"status": "UNKNOWN", "compliance_status": "UNKNOWN",
              "source": str(source), "requested_output": str(output),
              "converter": str(converter), "published": False}
    if source.suffix.lower() != ".dwg" or output.suffix.lower() != ".dxf":
        return {**result, "reason": "expected_dwg_input_and_dxf_output"}
    if not source.is_file():
        return {**result, "reason": "dwg_unavailable"}
    if not converter.is_file():
        return {**result, "reason": "converter_unavailable"}
    if output.exists():
        return {**result, "reason": "output_already_exists"}

    stage = "source_read_failed"
    try:
        result["source_sha256"] = file_sha256(source)
        stage = "staging_failed"
        with tempfile.TemporaryDirectory(prefix=".dwg-review-", dir=output.parent) as staging:
            staged = Path(staging) / "converted.dxf"
            log = Path(staging) / "converter.log"
            stage = "converter_start_failed"
            version = subprocess.run([str(converter), "--version"], cwd=staging,
                                     stdin=subprocess.DEVNULL, capture_output=True,
                                     timeout=min(timeout, 10), check=False)
            if version.returncode != 0:
                return {**result, "reason": "converter_version_probe_failed",
                        "exit_code": version.returncode}
            result["converter_version"] = version.stdout.decode("utf-8", errors="replace").strip()[:300]
            with log.open("wb") as stream:
                proc = subprocess.run([str(converter), "-o", str(staged), str(source)],
                                      cwd=staging, stdin=subprocess.DEVNULL, stdout=stream,
                                      stderr=subprocess.STDOUT, timeout=timeout, check=False)
            result["exit_code"] = proc.returncode
            stage = "converter_log_read_failed"
            diagnostics = []
            warnings = errors = 0
            with log.open(encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    normalized = line.lstrip().lower()
                    if normalized.startswith("warning"):
                        warnings += 1
                    if normalized.startswith(("error", "fatal", "critical")):
                        errors += 1
                    if len(diagnostics) < 12:
                        diagnostics.append(line.strip()[:500])
            result.update(warning_count=warnings, error_count=errors, diagnostics=diagnostics)
            if proc.returncode or errors:
                return {**result, "reason": "converter_reported_failure"}
            if not staged.is_file() or staged.stat().st_size == 0:
                return {**result, "reason": "converter_produced_no_dxf"}
            try:
                doc = ezdxf.readfile(staged)
            except (ezdxf.DXFError, OSError, UnicodeError, ValueError) as exc:
                return {**result, "reason": "converted_dxf_unreadable",
                        "parser_error": type(exc).__name__}
            stage = "source_recheck_failed"
            if file_sha256(source) != result["source_sha256"]:
                return {**result, "reason": "source_changed_during_conversion"}
            stage = "publish_failed"
            output_hash = file_sha256(staged)
            # Windows rename refuses an existing file. On POSIX, link gives
            # the same no-overwrite guarantee that rename lacks.
            if os.name == "nt":
                staged.rename(output)
            else:
                os.link(staged, output)
            return {**result, "published": True, "status": "READABLE_DXF",
                    "output_sha256": output_hash, "insunits": doc.units,
                    "reason": "conversion_fidelity_requires_review"}
    except subprocess.TimeoutExpired:
        return {**result, "reason": "converter_timeout"}
    except FileExistsError:
        return {**result, "reason": "output_already_exists" if stage == "publish_failed" else stage}
    except OSError as exc:
        return {**result, "reason": stage, "error_type": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--converter", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    result = convert(args.source, args.output, args.converter, args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["published"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
