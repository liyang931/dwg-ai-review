# Title-block inventory: first field-driven increment

Reuse ezdxf layouts, INSERT.attribs, block references and MTEXT plain text.
No proprietary drawing or private template included.

- Groups are layout + ordered INSERT instance path. Only recognized explicit
  labels or tags produce observations. Unreferenced definitions are excluded.
- Candidate fields: title, drawing number, scale. Evidence includes original
  text, handle, layer, layout, instance path, extraction method.
- Multiple candidate groups stay separate. Repeated loose labels are ambiguous.
  Partial groups never borrow fields from neighboring blocks.
- UNKNOWN means no supported candidate or unresolved extraction, not a defect.
  Same-number complete candidates with differing fields are a difference to
  review, not established conflict across revisions or disciplines.
- Candidate field slots are not actual drawing coverage; inventory_complete
  remains false. No spatial association of label and adjacent value, title
  template matching, frame boundary detection, dynamic visibility, or native
  custom objects yet. Some ordinary note blocks may produce false candidates.
- Local manual validation should use an independently annotated sheet/frame
  inventory, each field's expected value and original source handle; measure
  field recall, false matches and group attribution separately.
- Next increment: explicitly supplied frame boundaries and project-specific
  label/value cell templates with coordinate transforms. Do not infer a sheet
  by collecting the first three labels in a whole drawing package.

General engineering review logic distilled from field feedback: completeness,
cross-view consistency, spatial association, connectivity, recalculation,
functional coverage, cross-discipline dependencies, performance validation,
and rule applicability. These are distinct check families; no private source
annotations or project data are published. This iteration only implements the
title inventory foundation, not all families.

Second increment: optional calibrated spatial cells, with explicit frame declarations and label/value region pairs. See docs/title-cell-calibration.md. The original uncalibrated candidate extractor remains available.
