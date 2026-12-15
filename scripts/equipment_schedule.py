"""Read horizontal equipment schedules as evidence, never as measured quantities."""
from collections import Counter, defaultdict
import re

from engineering_graph import entity_ref, normalized

ID_HEADER = re.compile(r"设备编号|设备位号|equipment(?:id|no\.?)|tagno\.?", re.I)
SIZE_HEADER = re.compile(r"(?:外形尺寸|尺寸|dimensions)?(?:L[X×*]W[X×*]H|\(L[X×*]W[X×*]H\))(?:MM|\(MM\))", re.I)
SIZE = re.compile(r"([1-9]\d{0,5})[X×*]([1-9]\d{0,5})[X×*]([1-9]\d{0,5})(?:MM)?", re.I)
TAG = re.compile(r"[A-Z][A-Z0-9_.-]{0,29}[-_][A-Z0-9]{1,16}", re.I)


def schedules(captions, placements, details=False, *, keep_rows=False):
    """Pair explicit ID and L/W/H columns. Ambiguity must not assign a size."""
    headers, units, tags, sizes = [], [], [], []
    legend_headers = []
    result = {"status": "UNKNOWN", "row_count": 0, "rows": [], "unresolved": {}}
    issues = Counter()
    for e, value, p, h in captions:
        if len(value) > 80 or e.dxf.rotation % 360 or e.dxf.extrusion != (0, 0, 1):
            continue
        if e.dxftype() == "MTEXT" and e.dxf.hasattr("text_direction"):
            if e.dxf.text_direction != (1, 0, 0):
                continue
        compact = "".join(value.split())
        cell = (e, p.x, p.y, h)
        if ID_HEADER.fullmatch(compact):
            headers.append(cell)
        elif SIZE_HEADER.fullmatch(compact):
            units.append(cell)
        elif compact.casefold() in {"图例", "symbol", "legend"}:
            legend_headers.append(cell)
        elif TAG.fullmatch(value):
            tags.append((*cell, value.upper()))
        elif match := SIZE.fullmatch(compact):
            sizes.append((*cell, tuple(map(int, match.groups()))))
    if not headers or not units:
        return result
    if len(headers) * (len(units) + len(tags) + len(sizes) + len(legend_headers)) > 500000:
        return {**result, "reason": "schedule_budget_exceeded"}
    symbols = [(e, bounds) for e, view, bounds in placements
               if view and view["kind"] == "legend" and bounds is not None]
    rows = []
    cost = 0
    for head, x, y, h in headers:
        columns = [(e, u, v) for e, u, v, height in units
                   if 2*h < u-x <= 60*h and abs(v-y) <= 4*h and .5*h <= height <= 2*h]
        if len(columns) != 1:
            issues["size_header_missing_or_ambiguous"] += 1
            continue
        unit, u, v = columns[0]
        def below(a, b, height, col):
            return abs(a-col) <= 2*h and h <= min(y,v)-b <= 80*h and .5*h <= height <= 2*h

        left = [t for t in tags if below(*t[1:4], x)]
        right = [s for s in sizes if below(*s[1:4], u)]
        cost += len(left) * len(right)
        if cost > 250000:
            return {**result, "reason": "schedule_budget_exceeded"}
        pairs = [(t, s) for t in left for s in right if abs(t[2]-s[2]) <= .55*min(t[3],s[3])]
        degree = Counter(cell[0].dxf.handle for pair in pairs for cell in pair)
        unique = [(t,s) for t,s in pairs if degree[t[0].dxf.handle] == degree[s[0].dxf.handle] == 1]
        if len(left) != len(unique):
            issues["unpaired_or_ambiguous_tags"] += len(left)-len(unique)
        if len(unique) < 2:
            issues["insufficient_table_rows"] += 1
            continue
        legends = [(e, a) for e, a, b, height in legend_headers
                   if x < a < u and abs(b-y) <= 2*h and .5*h <= height <= 2*h]
        cost += len(unique) * len(symbols)
        if cost > 250000:
            return {**result, "reason": "schedule_budget_exceeded"}
        for tag, size in sorted(unique, key=lambda pair: -pair[0][2]):
            rows.append({"code": tag[4], "label_lwh_mm": list(size[4]),
                         "source": {key: entity_ref(e) for key, e in
                                    zip(("id_header", "size_header", "code", "size"),
                                        (head, unit, tag[0], size[0]))}})
            if len(legends) != 1:
                continue
            header, col = legends[0]
            matches = []
            for symbol, bounds in symbols:
                a, b, c, top = bounds.bounds
                if (x < a < c < u and abs((a+c)/2-col) <= 1.5*h
                        and abs((b+top)/2-tag[2]) <= .55*tag[3]
                        and top-b <= 3*tag[3]):
                    matches.append((symbol, bounds))
            if len(matches) == 1:
                symbol, bounds = matches[0]
                rows[-1]["legend"] = {"header": entity_ref(header), "symbol": entity_ref(symbol),
                                      "bounds_xy": list(bounds.bounds),
                                      "block_name": normalized(symbol.dxf.name).upper()}
            elif matches:
                rows[-1]["legend_ambiguous"] = True
    repeated = Counter(row["code"] for row in rows)
    cells = Counter(row["source"]["size"]["handle"] for row in rows)
    hits = defaultdict(list)
    owners = defaultdict(set)
    uses = Counter()
    for row in rows:
        if "legend" in row:
            owners[row["legend"]["block_name"]].add(row["code"])
            uses[row["legend"]["symbol"]["handle"]] += 1
    conflicts = set()
    for name, codes in owners.items():
        if len(codes) > 1 or (name in repeated and codes != {name}):
            conflicts.update(codes)
            if name in repeated:
                conflicts.add(name)
    for entity, view, bounds in placements:
        if view and view["kind"] == "legend":
            continue
        code = normalized(entity.dxf.name).upper()
        if code in repeated or code in owners:
            hits[code].append({"insert": entity_ref(entity),
                               "view_id": view["view_id"] if view else None,
                               "view_kind": view["kind"] if view else "unresolved"})
    for row in rows:
        code = row["code"]
        legend = row.get("legend")
        if row.get("legend_ambiguous") or (legend and uses[legend["symbol"]["handle"]] > 1):
            row["link"] = "ambiguous_legend"
            issues["ambiguous_legend"] += 1
            continue
        if repeated[code] > 1 or cells[row["source"]["size"]["handle"]] > 1:
            row["link"] = "ambiguous_schedule"
            issues["ambiguous_schedule"] += 1
            continue
        if legend:
            refs = [item for item in hits[legend["block_name"]] if item["view_kind"] == "plan"]
            legend["plan_representations"] = dict(Counter(item["view_id"] for item in refs))
            legend["examples"] = refs if details else refs[:3]
        if code in conflicts or (legend and hits[code] and legend["block_name"] != code):
            row.update(link="legend_code_conflict", exact_name_references=len(hits[code]),
                       competing_rows=sorted(owners.get(code, set()) - {code}))
            issues["legend_code_conflict"] += 1
            continue
        matches = sorted(hits[code], key=lambda item: item["view_kind"] != "plan")
        row.update(link="exact_block_name_candidate" if matches else
                   "legend_definition_candidate" if legend else "unresolved",
                   representation_count=len(matches),
                   by_view_kind=dict(Counter(m["view_kind"] for m in matches)),
                   examples=matches if details else matches[:3])
    return {"status": "CANDIDATES_ONLY" if rows else "UNKNOWN",
            "row_count": len(rows), "rows": rows if details or keep_rows else rows[:8],
            "unresolved": dict(issues)}
