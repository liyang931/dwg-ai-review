"""Bounded, operator-pinned inputs for read-only cross-view screening."""
import hashlib
import json
from io import BytesIO, TextIOWrapper
import stat

import ezdxf
from ezdxf.filemanagement import dxf_stream_info
from ezdxf.lldxf.tagger import binary_tags_loader

from review_engine import digest
from review_trust import canonical_hash

JSON_LIMIT = 1024 * 1024
FILES = {"drawing.dxf": 50 * JSON_LIMIT, "scope.json": JSON_LIMIT, "reference.json": JSON_LIMIT}


class Gap(ValueError):
    """A stable diagnostic code safe to return through the local adapter."""


def limited_bytes(path, limit=JSON_LIMIT):
    # Reject links, special files and Windows reparse points before opening.
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Gap("unsafe_or_oversized_input")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) != info.st_size:
        raise Gap("input_changed_during_read")
    return data


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Gap("duplicate_json_key")
    return result


def document(data):
    value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise Gap("expected_json_object")
    canonical_hash(value)  # also rejects non-finite numbers and invalid Unicode
    return value


def _inputs(root):
    data = {}
    for name, limit in FILES.items():
        try:
            data[name] = limited_bytes(root / name, limit)
        except OSError:
            raise Gap(name.split(".")[0] + "_unavailable") from None
    return data


def _hashes(data):
    return {name: hashlib.sha256(content).hexdigest() for name, content in data.items()}


def case_pin(root):
    """For operator freeze and synthetic cases only. Never derive trust at verification."""
    return canonical_hash(_hashes(_inputs(root)))


def freeze(root, destination):
    data = _inputs(root)
    hashes = _hashes(data)
    destination.mkdir()
    for name, content in data.items():
        with (destination / name).open("xb") as stream:
            stream.write(content)
    pin = canonical_hash(hashes)
    if case_pin(destination) != pin:
        raise Gap("snapshot_copy_changed")
    return {"status": "FROZEN", "pin": pin, "hashes": hashes, "compliance_status": "UNKNOWN"}


def snapshot(root, pin):
    if not digest(pin):
        raise Gap("external_pin_required")
    data = _inputs(root)
    hashes = _hashes(data)
    if canonical_hash(hashes) != pin:
        raise Gap("snapshot_pin_mismatch")
    return (data["drawing.dxf"], document(data["scope.json"]),
            document(data["reference.json"]), hashes)


def drawing(data):
    # Same encoding selection as ezdxf.readfile, on the verified bytes. No
    # temporary project copy, second path lookup or lossy recovery parser.
    if data.startswith(b"AutoCAD Binary DXF"):
        return ezdxf.document.Drawing.load(binary_tags_loader(data, errors="strict"))
    with TextIOWrapper(BytesIO(data), encoding="utf-8", errors="ignore") as header:
        encoding = dxf_stream_info(header).encoding
    with TextIOWrapper(BytesIO(data), encoding=encoding, errors="strict") as stream:
        return ezdxf.read(stream)
