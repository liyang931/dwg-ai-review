"""Generate a synthetic frozen-review input in a new folder and print its pin."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from convert_dwg import file_sha256
from review_snapshot import case_pin
from test_component_views import model_with_legend

GOALS = ("cross_view_count", "cross_view_identity")


def make_case(root: Path, *, goal="cross_view_count", crowded=False) -> str:
    if goal not in GOALS:
        raise ValueError("unsupported goal")
    if any(root.iterdir()):
        raise FileExistsError("expected an empty case directory")

    doc = model_with_legend()
    model = doc.modelspace()
    # Use the original fixture's construction order, independent of recognition.
    _, plan, _ = model.query("LWPOLYLINE")
    ffu_plan, ffu_section = model.query('INSERT[name=="X-91"]')
    if crowded:
        doc.layers.new("equipment")
        doc.blocks.new("SYNTHETIC").add_circle((0, 0), 5)
        for i in range(8):
            for x in (1080, 2080):
                point = (x + i * 80, 280)
                ref = model.add_blockref("SYNTHETIC", point, dxfattribs={"layer": "equipment"})
                ref.add_attrib("equipment_id", f"AC-{i}", point)
        # Keep the same handles but put the target beyond the eight-link preview.
        for entity in (ffu_plan, ffu_section):
            model.unlink_entity(entity)
            model.add_entity(entity)

    drawing = root / "drawing.dxf"
    with drawing.open("x", encoding=doc.output_encoding, errors="dxfreplace") as stream:
        doc.write(stream)
    common = {"drawing_id": "H-01", "revision": "A", "drawing_sha256": file_sha256(drawing),
              "rule": "explicit_tag_v1", "plan_view": plan.dxf.handle, "kind": "fan_filter_unit"}
    scope = {**common, "goal": goal, "tags": ["FFU-15"], "source_status": "native_checked"}
    reference = {**common, "locator": "synthetic schedule!A3",
                 "items": [{"tag": "FFU-15", "plan_handle": ffu_plan.dxf.handle,
                            "other_handle": ffu_section.dxf.handle}]}
    for name, data in (("scope.json", scope), ("reference.json", reference)):
        with (root / name).open("x", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
    return case_pin(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--goal", choices=GOALS, default=GOALS[0])
    parser.add_argument("--crowded", action="store_true", help="put FFU-15 beyond the preview")
    args = parser.parse_args()
    try:
        args.folder.mkdir()
        print(make_case(args.folder, goal=args.goal, crowded=args.crowded))
    except OSError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
