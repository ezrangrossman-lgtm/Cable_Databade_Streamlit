import argparse
import csv
import html
import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_METADATA = PROJECT_DIR / "Cable_JSON_75_rows.json"
DEFAULT_PHOTO_ROOT = PROJECT_DIR / "reference_photos"
DEFAULT_QUERY_IMAGE_ROOT = PROJECT_DIR / "EvaluationImages" / "EvaluationImages"
DEFAULT_OUTPUT = PROJECT_DIR / "visual_match_review_report.html"


MATCH_FIELDS = [
    ("cu_percent", "Cu %"),
    ("cable_type", "Cable type"),
    ("conductor_count", "Conductors"),
    ("conductor_type", "Material"),
    ("shielding", "Shielding"),
    ("core_geometry", "Geometry"),
    ("outer_sleeve_color_side_view", "Side color"),
    ("outer_ring_color_cross_section", "Cross-section ring"),
    ("outer_protection", "Outer protection"),
    ("cable_diameter_mm", "Diameter mm"),
]


def clean(value):
    if value is None:
        return ""
    value = str(value).strip()
    if value.lower() in ("", "none", "null", "nan"):
        return ""
    return value


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_metadata(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def read_predictions(path):
    if not path:
        return []

    path = Path(path)
    if path.suffix.lower() == ".json":
        with open(path, "r", encoding="utf-8") as f:
            rows = json.load(f)
        if isinstance(rows, dict):
            rows = rows.get("predictions", [])
        return rows

    if path.suffix.lower() == ".xlsx":
        return read_xlsx_rows(path)

    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_xlsx_rows(path):
    ns = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    with zipfile.ZipFile(path) as workbook:
        names = set(workbook.namelist())
        shared_strings = []

        if "xl/sharedStrings.xml" in names:
            shared_root = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
            for item in shared_root.findall("a:si", ns):
                shared_strings.append(
                    "".join(text.text or "" for text in item.findall(".//a:t", ns))
                )

        sheet_root = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        rows = []

        for row in sheet_root.findall(".//a:sheetData/a:row", ns):
            values = []
            for cell in row.findall("a:c", ns):
                column_index = column_number(cell.attrib.get("r", "A1")) - 1
                while len(values) < column_index:
                    values.append("")

                value_node = cell.find("a:v", ns)
                value = "" if value_node is None else value_node.text or ""
                if cell.attrib.get("t") == "s" and value:
                    value = shared_strings[int(value)]

                values.append(value)

            rows.append(values)

    if not rows:
        return []

    headers = [clean(header) for header in rows[0]]
    records = []

    for row in rows[1:]:
        padded = row + [""] * (len(headers) - len(row))
        records.append(dict(zip(headers, padded)))

    return records


def column_number(cell_reference):
    letters = re.sub(r"[^A-Z]", "", cell_reference.upper())
    number = 0

    for letter in letters:
        number = number * 26 + ord(letter) - ord("A") + 1

    return number


def first_filename(record, preferred_key, all_key):
    preferred = clean(record.get(preferred_key))
    if preferred:
        return preferred

    all_names = clean(record.get(all_key))
    if not all_names:
        return ""

    return clean(all_names.split(";")[0])


def image_path(photo_root, cable_id, record, view):
    if view == "side":
        filename = first_filename(record, "side_view_filename", "side_view_all_filenames")
    else:
        filename = first_filename(record, "cross_section_filename", "cross_section_all_filenames")

    folder = clean(record.get("photo_folder")) or cable_id
    if not filename:
        return ""

    path = Path(photo_root) / folder / filename
    if path.exists():
        return os.path.relpath(path, PROJECT_DIR).replace("\\", "/")

    return ""


def image_tag(src, label):
    if not src:
        return f'<div class="missing">{html.escape(label)} missing</div>'

    return (
        f'<img src="{html.escape(src)}" alt="{html.escape(label)}" '
        f'loading="lazy">'
    )


def display_image_path(path, query_id="", query_image_root=DEFAULT_QUERY_IMAGE_ROOT):
    path = clean(path)
    if not path:
        return ""

    raw_path = Path(path)
    candidates = []

    if raw_path.is_absolute():
        candidates.append(raw_path)
    else:
        candidates.append(PROJECT_DIR / raw_path)
        if query_id:
            candidates.append(Path(query_image_root) / query_id / raw_path.name)
        candidates.append(Path(query_image_root) / raw_path)

    for image in candidates:
        if image.exists():
            return os.path.relpath(image, PROJECT_DIR).replace("\\", "/")

    return ""


def compare_field(query_record, match_record, field):
    query_value = query_record.get(field)
    match_value = match_record.get(field)

    if field in ("cu_percent", "cable_diameter_mm"):
        q_num = as_float(query_value)
        m_num = as_float(match_value)
        if q_num is None or m_num is None:
            return "unknown", ""
        delta = abs(q_num - m_num)
        if field == "cu_percent":
            status = "same" if delta <= 1.0 else "close" if delta <= 3.0 else "different"
            return status, f"{delta:.2f}"
        status = "same" if delta <= 2.0 else "close" if delta <= 5.0 else "different"
        return status, f"{delta:.1f}"

    q_text = clean(query_value).lower()
    m_text = clean(match_value).lower()
    if not q_text or not m_text:
        return "unknown", ""
    return ("same" if q_text == m_text else "different"), ""


def evidence_rows(query_record, match_record):
    rows = []

    for field, label in MATCH_FIELDS:
        status, delta = compare_field(query_record, match_record, field)
        query_value = clean(query_record.get(field)) or "Unknown"
        match_value = clean(match_record.get(field)) or "Unknown"
        delta_text = f"Delta: {delta}" if delta else ""
        rows.append(
            "<tr>"
            f'<th>{html.escape(label)}</th>'
            f'<td>{html.escape(query_value)}</td>'
            f'<td>{html.escape(match_value)}</td>'
            f'<td><span class="pill {status}">{status}</span></td>'
            f"<td>{html.escape(delta_text)}</td>"
            "</tr>"
        )

    return "\n".join(rows)


def warning_list(query_record, match_record):
    warnings = []
    cu_status, cu_delta = compare_field(query_record, match_record, "cu_percent")
    if cu_status == "different":
        warnings.append(f"Copper percentage differs by {cu_delta} points.")

    for field, label in [
        ("core_geometry", "core geometry"),
        ("shielding", "shielding"),
        ("outer_ring_color_cross_section", "cross-section outer ring color"),
        ("outer_sleeve_color_side_view", "side-view sleeve color"),
    ]:
        status, _ = compare_field(query_record, match_record, field)
        if status == "different":
            warnings.append(f"Different {label}.")

    if not warnings:
        warnings.append("No major metadata conflicts found.")

    return "".join(f"<li>{html.escape(item)}</li>" for item in warnings)


def metadata_block(record):
    items = []
    for field, label in MATCH_FIELDS:
        value = clean(record.get(field)) or "Unknown"
        items.append(f"<dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd>")

    notes = clean(record.get("notes")) or clean(record.get("source_notes"))
    if notes:
        items.append(f"<dt>Notes</dt><dd>{html.escape(notes)}</dd>")

    return "<dl>" + "\n".join(items) + "</dl>"


def normalize_prediction_rows(rows, metadata, max_rank=None):
    normalized = []
    skipped_missing_metadata = 0
    skipped_rank = 0

    for row in rows:
        query_id = clean(
            row.get("query_cable_id")
            or row.get("expected_cable_id")
            or row.get("actual_cable_id")
            or row.get("cable_id")
        )
        predicted_id = clean(
            row.get("predicted_cable_id")
            or row.get("match_cable_id")
            or row.get("candidate_cable_id")
        )

        if not query_id or not predicted_id:
            continue

        if query_id not in metadata or predicted_id not in metadata:
            skipped_missing_metadata += 1
            continue

        rank = clean(row.get("rank")) or "1"
        rank_number = as_float(rank)
        if max_rank is not None and rank_number is not None and rank_number > max_rank:
            skipped_rank += 1
            continue

        normalized.append({
            "query_id": query_id,
            "predicted_id": predicted_id,
            "rank": rank,
            "confidence": clean(
                row.get("confidence")
                or row.get("score")
                or row.get("combined_value")
                or row.get("image_match_value")
            ),
            "source": clean(row.get("query_image") or row.get("source_image")),
        })

    return normalized, skipped_missing_metadata, skipped_rank


def demo_predictions(metadata, limit=8):
    ids = list(metadata.keys())
    rows = []

    for index, query_id in enumerate(ids[:limit]):
        query = metadata[query_id]
        query_cu = as_float(query.get("cu_percent"))

        candidates = []
        for match_id, match in metadata.items():
            if match_id == query_id:
                continue
            match_cu = as_float(match.get("cu_percent"))
            if query_cu is None or match_cu is None:
                continue
            candidates.append((abs(query_cu - match_cu), match_id))

        if not candidates:
            continue

        candidates.sort()
        predicted_id = query_id if index % 3 != 2 else candidates[0][1]
        rows.append({
            "query_id": query_id,
            "predicted_id": predicted_id,
            "rank": "1",
            "confidence": "demo",
            "source": "",
        })

    return rows


def rank_value(row):
    rank = as_float(row.get("rank"))
    return rank if rank is not None else 999999


def group_prediction_rows(rows):
    groups = {}

    for row in rows:
        key = (row["query_id"], clean(row.get("source")))
        groups.setdefault(key, []).append(row)

    cases = []
    for group_rows in groups.values():
        group_rows.sort(key=rank_value)
        if clean(group_rows[0].get("rank")) != "1":
            continue
        rank1 = group_rows[0]
        rank1["candidates"] = group_rows[:3]
        cases.append(rank1)

    cases.sort(key=lambda row: (row["query_id"], clean(row.get("source"))))
    return cases


def collapse_repeated_comparisons(cases):
    grouped = {}

    for row in cases:
        key = (row["query_id"], row["predicted_id"])
        grouped.setdefault(key, []).append(row)

    collapsed = []
    for group_rows in grouped.values():
        group_rows.sort(
            key=lambda row: (
                -(as_float(row.get("confidence")) or -1),
                clean(row.get("source")),
            )
        )
        representative = group_rows[0]
        representative["case_count"] = len(group_rows)
        representative["sources"] = [clean(row.get("source")) for row in group_rows]
        collapsed.append(representative)

    collapsed.sort(key=lambda row: (row["query_id"], row["predicted_id"]))
    return collapsed


def collapse_to_individual_cables(cases):
    grouped = {}

    for row in cases:
        grouped.setdefault(row["query_id"], []).append(row)

    collapsed = []
    for query_id, group_rows in grouped.items():
        group_rows.sort(
            key=lambda row: (
                row["query_id"] != row["predicted_id"],
                -(as_float(row.get("confidence")) or -1),
                clean(row.get("source")),
            )
        )
        representative = group_rows[0]
        representative["case_count"] = len(group_rows)
        representative["sources"] = [
            clean(row.get("source"))
            for row in group_rows
            if clean(row.get("source"))
        ]
        representative["rank1_outcomes"] = sorted({
            row["predicted_id"]
            for row in group_rows
        })
        collapsed.append(representative)

    collapsed.sort(key=lambda row: row["query_id"])
    return collapsed


def top_candidates_block(row, metadata, photo_root, show_candidate_images=False):
    candidates = row.get("candidates") or [row]
    items = []

    for candidate in candidates:
        is_correct = candidate["query_id"] == candidate["predicted_id"]
        status = "same" if is_correct else "different"
        label = "correct" if is_correct else "review"
        score = candidate.get("confidence") or "Not provided"
        candidate_image = ""
        if show_candidate_images:
            candidate_record = metadata.get(candidate["predicted_id"], {})
            candidate_image = image_path(
                photo_root,
                candidate["predicted_id"],
                candidate_record,
                "cross",
            )
        image_markup = (
            image_tag(candidate_image, "rank " + str(candidate.get("rank", "")) + " candidate cross section")
            if show_candidate_images
            else ""
        )
        candidate_class = "candidate with-image" if show_candidate_images else "candidate"
        items.append(
            f'<div class="{candidate_class}">'
            f"{image_markup}"
            '<div class="candidate-meta">'
            f'<span class="rank">Rank {html.escape(str(candidate.get("rank", "")))}</span>'
            f'<span class="candidate-id">{html.escape(candidate["predicted_id"])}</span>'
            f'<span class="candidate-score">Score: {html.escape(str(score))}</span>'
            f'<span class="pill {status}">{label}</span>'
            "</div>"
            "</div>"
        )

    return "\n".join(items)


def render_case(row, metadata, photo_root, query_image_root):
    query_id = row["query_id"]
    predicted_id = row["predicted_id"]
    query_record = metadata[query_id]
    match_record = metadata[predicted_id]
    is_correct = query_id == predicted_id
    result_class = "correct" if is_correct else "review"
    result_text = "Correct ID" if is_correct else "Needs Review"

    query_input = display_image_path(
        row.get("source"),
        query_id=query_id,
        query_image_root=query_image_root,
    )
    query_side = query_input or image_path(photo_root, query_id, query_record, "side")
    query_cross = image_path(photo_root, query_id, query_record, "cross")
    query_side_label = "Query Input" if query_input else "Query Side"

    confidence = row.get("confidence") or "Not provided"
    query_source = clean(row.get("source")) or "reference photo"
    sources = [source for source in row.get("sources", []) if source]
    case_count = row.get("case_count", 1)
    source_summary = (
        f"{case_count} eval images: " + ", ".join(sources)
        if case_count > 1
        else f"Eval image: {query_source}"
    )

    return f"""
    <section class="case">
      <header class="case-header">
        <div>
          <p class="eyebrow">Query {html.escape(query_id)} / {html.escape(query_source)} -> Match {html.escape(predicted_id)}</p>
          <h2>{html.escape(query_id)} compared with {html.escape(predicted_id)}</h2>
        </div>
        <div class="status {result_class}">{result_text}</div>
      </header>

      <div class="summary">
        <span>Rank: {html.escape(str(row.get("rank", "1")))}</span>
        <span>Confidence: {html.escape(str(confidence))}</span>
        <span>{html.escape(source_summary)}</span>
        <span>Cu query: {html.escape(clean(query_record.get("cu_percent")) or "Unknown")}</span>
        <span>Cu match: {html.escape(clean(match_record.get("cu_percent")) or "Unknown")}</span>
      </div>

      <div class="top-candidates">
        {top_candidates_block(row, metadata, photo_root, show_candidate_images=False)}
      </div>

      <div class="visual-grid query-grid">
        <article>
          <h3>{query_side_label}</h3>
          {image_tag(query_side, query_side_label)}
        </article>
        <article>
          <h3>Query Cross Section</h3>
          {image_tag(query_cross, "query cross section")}
        </article>
      </div>

      <div class="details-grid">
        <article>
          <h3>Query Metadata</h3>
          {metadata_block(query_record)}
        </article>
        <article>
          <h3>Matched Metadata</h3>
          {metadata_block(match_record)}
        </article>
        <article class="warnings">
          <h3>Review Flags</h3>
          <ul>{warning_list(query_record, match_record)}</ul>
        </article>
      </div>

      <table>
        <thead>
          <tr>
            <th>Field</th>
            <th>Query</th>
            <th>Match</th>
            <th>Status</th>
            <th>Difference</th>
          </tr>
        </thead>
        <tbody>
          {evidence_rows(query_record, match_record)}
        </tbody>
      </table>
    </section>
    """


def correct_candidate(row):
    for candidate in row.get("candidates", []):
        if candidate["query_id"] == candidate["predicted_id"]:
            return candidate

    return None


def rescue_case_block(row, metadata, photo_root, query_image_root):
    query_id = row["query_id"]
    rank1_id = row["predicted_id"]
    rescued = correct_candidate(row)
    rescued_rank = rescued.get("rank") if rescued else ""
    rescued_score = rescued.get("confidence") if rescued else ""
    query_record = metadata[query_id]
    rank1_record = metadata[rank1_id]

    query_input = display_image_path(
        row.get("source"),
        query_id=query_id,
        query_image_root=query_image_root,
    )
    query_image = query_input or image_path(photo_root, query_id, query_record, "cross")
    rank1_cross = image_path(photo_root, rank1_id, rank1_record, "cross")
    correct_cross = image_path(photo_root, query_id, query_record, "cross")

    return f"""
    <section class="case">
      <header class="case-header">
        <div>
          <p class="eyebrow">Rescued by rank {html.escape(str(rescued_rank))}</p>
          <h2>{html.escape(query_id)}: rank 1 was {html.escape(rank1_id)}</h2>
        </div>
        <div class="status correct">Top-3 Rescue</div>
      </header>

      <div class="summary">
        <span>Correct cable: {html.escape(query_id)}</span>
        <span>Rank-1 score: {html.escape(str(row.get("confidence") or "Not provided"))}</span>
        <span>Rescue score: {html.escape(str(rescued_score or "Not provided"))}</span>
      </div>

      <div class="top-candidates">
        {top_candidates_block(row, metadata, photo_root, show_candidate_images=True)}
      </div>

      <div class="visual-grid rescue-grid">
        <article>
          <h3>Query Input</h3>
          {image_tag(query_image, "query input")}
        </article>
        <article>
          <h3>Wrong Rank 1</h3>
          {image_tag(rank1_cross, "wrong rank 1 cross section")}
        </article>
        <article>
          <h3>Correct in Top 3</h3>
          {image_tag(correct_cross, "correct cross section")}
        </article>
      </div>

      <table>
        <thead>
          <tr>
            <th>Field</th>
            <th>Correct Cable</th>
            <th>Wrong Rank 1</th>
            <th>Status</th>
            <th>Difference</th>
          </tr>
        </thead>
        <tbody>
          {evidence_rows(query_record, rank1_record)}
        </tbody>
      </table>
    </section>
    """


def not_rescued_rows(rows):
    table_rows = []

    for row in rows:
        candidates = row.get("candidates", [])
        candidate_text = ", ".join(
            f'Rank {clean(candidate.get("rank"))}: {candidate["predicted_id"]}'
            for candidate in candidates
        )
        table_rows.append(
            "<tr>"
            f'<td>{html.escape(row["query_id"])}</td>'
            f'<td>{html.escape(clean(row.get("source")) or "Unknown")}</td>'
            f'<td>{html.escape(row["predicted_id"])}</td>'
            f"<td>{html.escape(candidate_text)}</td>"
            "</tr>"
        )

    if not table_rows:
        return '<tr><td colspan="4">Every renderable rank-1 miss was rescued in the top 3.</td></tr>'

    return "\n".join(table_rows)


def report_styles():
    return """
    :root {
      --ink: #17201d;
      --muted: #5d6965;
      --line: #d9ded9;
      --panel: #f7f8f5;
      --accent: #1b6f7a;
      --good: #1f7a4a;
      --warn: #b85618;
      --bad: #b32d3a;
      --unknown: #707780;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      color: var(--ink);
      background: #ffffff;
      font-family: Arial, Helvetica, sans-serif;
      line-height: 1.4;
    }

    header.report-header {
      padding: 28px 32px 20px;
      border-bottom: 1px solid var(--line);
      background: #eef3f0;
    }

    h1, h2, h3, p { margin-top: 0; }

    h1 {
      margin-bottom: 8px;
      font-size: 30px;
      letter-spacing: 0;
    }

    .report-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      color: var(--muted);
      font-size: 14px;
    }

    .report-meta a {
      color: var(--accent);
      font-weight: 700;
      text-decoration: none;
    }

    .metrics {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 12px;
      padding: 18px 32px;
      border-bottom: 1px solid var(--line);
    }

    .metric {
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 14px;
      background: #fff;
    }

    .metric b {
      display: block;
      font-size: 24px;
      margin-bottom: 3px;
    }

    main { padding: 22px 32px 36px; }

    .case {
      border: 1px solid var(--line);
      border-radius: 8px;
      margin-bottom: 22px;
      overflow: hidden;
    }

    .case-header {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      padding: 18px;
      background: var(--panel);
      border-bottom: 1px solid var(--line);
    }

    .case-header h2 {
      margin-bottom: 0;
      font-size: 21px;
      letter-spacing: 0;
    }

    .eyebrow {
      margin-bottom: 4px;
      color: var(--muted);
      font-size: 13px;
      text-transform: uppercase;
    }

    .status {
      align-self: flex-start;
      border-radius: 999px;
      padding: 7px 10px;
      color: #fff;
      font-weight: 700;
      white-space: nowrap;
    }

    .status.correct { background: var(--good); }
    .status.review { background: var(--warn); }

    .summary {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      padding: 12px 18px;
      border-bottom: 1px solid var(--line);
      color: var(--muted);
      font-size: 14px;
    }

    .summary span {
      border: 1px solid var(--line);
      border-radius: 999px;
      padding: 4px 9px;
      background: #fff;
    }

    .top-candidates {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 10px;
      padding: 14px 18px;
      border-bottom: 1px solid var(--line);
      background: #fbfcfa;
    }

    .candidate {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      align-items: stretch;
      gap: 8px;
      min-width: 0;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 8px 10px;
      background: #fff;
      font-size: 14px;
    }

    .candidate.with-image {
      grid-template-columns: 112px minmax(0, 1fr);
    }

    .candidate img,
    .candidate .missing {
      width: 112px;
      height: 86px;
      border-radius: 6px;
    }

    .candidate img + .candidate-meta,
    .candidate .missing + .candidate-meta {
      min-height: 86px;
    }

    .candidate-meta {
      display: flex;
      flex-wrap: wrap;
      align-content: center;
      align-items: center;
      gap: 7px;
      min-width: 0;
    }

    .rank {
      color: var(--muted);
      white-space: nowrap;
    }

    .candidate-id {
      font-weight: 700;
      white-space: nowrap;
    }

    .candidate-score {
      min-width: 0;
      overflow: hidden;
      color: var(--muted);
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .visual-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      padding: 18px;
    }

    .rescue-grid {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }

    .query-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .visual-grid article,
    .details-grid article {
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      background: #fff;
    }

    .visual-grid h3,
    .details-grid h3 {
      margin-bottom: 9px;
      font-size: 15px;
    }

    img {
      display: block;
      width: 100%;
      height: 220px;
      object-fit: contain;
      background: #f1f3ef;
      border-radius: 6px;
    }

    .missing {
      display: grid;
      place-items: center;
      height: 220px;
      color: var(--unknown);
      background: #f1f3ef;
      border-radius: 6px;
      text-align: center;
      padding: 10px;
    }

    .details-grid {
      display: grid;
      grid-template-columns: 1fr 1fr 1fr;
      gap: 12px;
      padding: 0 18px 18px;
    }

    dl {
      display: grid;
      grid-template-columns: minmax(120px, 45%) 1fr;
      gap: 6px 10px;
      margin: 0;
      font-size: 14px;
    }

    dt { color: var(--muted); }
    dd { margin: 0; font-weight: 700; }

    .warnings ul {
      margin: 0;
      padding-left: 18px;
    }

    .warnings li { margin-bottom: 8px; }

    table {
      width: calc(100% - 36px);
      margin: 0 18px 18px;
      border-collapse: collapse;
      font-size: 14px;
    }

    th, td {
      border-top: 1px solid var(--line);
      padding: 9px;
      text-align: left;
      vertical-align: top;
    }

    th {
      color: var(--muted);
      font-weight: 700;
    }

    .pill {
      display: inline-block;
      border-radius: 999px;
      padding: 3px 8px;
      color: #fff;
      font-size: 12px;
      font-weight: 700;
    }

    .pill.same { background: var(--good); }
    .pill.close { background: var(--accent); }
    .pill.different { background: var(--bad); }
    .pill.unknown { background: var(--unknown); }

    @media (max-width: 1000px) {
      .top-candidates { grid-template-columns: 1fr; }
      .visual-grid,
      .rescue-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .details-grid { grid-template-columns: 1fr; }
    }

    @media (max-width: 640px) {
      header.report-header,
      .metrics,
      main { padding-left: 16px; padding-right: 16px; }

      .case-header { flex-direction: column; }
      .visual-grid,
      .rescue-grid { grid-template-columns: 1fr; }
      .candidate img,
      .candidate .missing {
        width: 96px;
        height: 78px;
      }
      .candidate.with-image {
        grid-template-columns: 96px minmax(0, 1fr);
      }
      img, .missing { height: 190px; }
      table { display: block; overflow-x: auto; }
    }
    """


def rescue_output_path(output_path):
    output_path = Path(output_path)
    return output_path.with_name(f"{output_path.stem}_rescue.html")


def render_rescue_report(
    cases_for_render,
    metadata,
    photo_root,
    query_image_root,
    output_path,
    main_output_path,
    predictions_path,
    metadata_path,
):
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    rank1_misses = [
        row for row in cases_for_render
        if row["query_id"] != row["predicted_id"]
    ]
    rescued = [row for row in rank1_misses if correct_candidate(row)]
    not_rescued = [row for row in rank1_misses if not correct_candidate(row)]
    rescue_rate = (len(rescued) / len(rank1_misses) * 100) if rank1_misses else 0
    source_text = predictions_path or "Demo predictions generated from nearest copper percentages"
    rescue_cases = "\n".join(
        rescue_case_block(row, metadata, photo_root, query_image_root)
        for row in rescued
    )
    not_rescued_cases = "\n".join(
        render_case(row, metadata, photo_root, query_image_root)
        for row in not_rescued
    )
    rescue_section = (
        '<p class="eyebrow">Rescued cases</p>'
        + rescue_cases
        if rescue_cases
        else '<section class="case"><header class="case-header"><div><p class="eyebrow">Rescued cases</p><h2>No rank-1 misses were rescued by ranks 2-3</h2></div></header></section>'
    )
    not_rescued_section = (
        '<p class="eyebrow">Not rescued cases</p>'
        + not_rescued_cases
        if not_rescued_cases
        else ""
    )
    main_href = html.escape(os.path.relpath(main_output_path, Path(output_path).parent).replace("\\", "/"))

    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Cable Top-3 Rescue Report</title>
  <style>{report_styles()}</style>
</head>
<body>
  <header class="report-header">
    <h1>Cable Top-3 Rescue Report</h1>
    <div class="report-meta">
      <span>Generated: {html.escape(generated)}</span>
      <span>Metadata: {html.escape(str(Path(metadata_path).name))}</span>
      <span>Predictions: {html.escape(str(source_text))}</span>
      <span><a href="{main_href}">Back to main report</a></span>
    </div>
  </header>

  <section class="metrics">
    <div class="metric"><b>{len(rank1_misses)}</b><span>rank-1 misses</span></div>
    <div class="metric"><b>{len(rescued)}</b><span>rescued by ranks 2-3</span></div>
    <div class="metric"><b>{len(not_rescued)}</b><span>not rescued</span></div>
    <div class="metric"><b>{rescue_rate:.1f}%</b><span>rescue rate among misses</span></div>
  </section>

  <main>
    {rescue_section}
    {not_rescued_section}
    <section class="case">
      <header class="case-header">
        <div>
          <p class="eyebrow">Still unresolved</p>
          <h2>Rank-1 misses not found in top 3</h2>
        </div>
        <div class="status review">Needs Review</div>
      </header>
      <table>
        <thead>
          <tr>
            <th>Query cable</th>
            <th>Query image</th>
            <th>Rank-1 prediction</th>
            <th>Top-3 candidates</th>
          </tr>
        </thead>
        <tbody>
          {not_rescued_rows(not_rescued)}
        </tbody>
      </table>
    </section>
  </main>
</body>
</html>
"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(document)


def render_report(
    rows,
    metadata,
    photo_root,
    query_image_root,
    output_path,
    predictions_path,
    metadata_path,
    skipped_missing_metadata=0,
    skipped_rank=0,
):
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    all_query_image_cases = group_prediction_rows(rows)
    cases_for_render = collapse_to_individual_cables(all_query_image_cases)
    rank1_correct = sum(
        1 for row in all_query_image_cases if row["query_id"] == row["predicted_id"]
    )
    rank1_incorrect = len(all_query_image_cases) - rank1_correct
    rank1_accuracy = (
        rank1_correct / len(all_query_image_cases) * 100
        if all_query_image_cases else 0
    )
    top3_correct = sum(
        1
        for row in all_query_image_cases
        if any(
            candidate["query_id"] == candidate["predicted_id"]
            for candidate in row.get("candidates", [])
        )
    )
    top3_accuracy = (
        top3_correct / len(all_query_image_cases) * 100
        if all_query_image_cases else 0
    )

    correct_rank1_cases = [
        row for row in cases_for_render
        if row["query_id"] == row["predicted_id"]
    ]

    cases = "\n".join(
        render_case(row, metadata, photo_root, query_image_root)
        for row in correct_rank1_cases
    )
    source_text = predictions_path or "Demo predictions generated from nearest copper percentages"
    rescue_path = rescue_output_path(output_path)
    rescue_href = html.escape(
        os.path.relpath(rescue_path, Path(output_path).parent).replace("\\", "/")
    )

    document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Cable Correct Rank-1 Review</title>
  <style>
    :root {{
      --ink: #17201d;
      --muted: #5d6965;
      --line: #d9ded9;
      --panel: #f7f8f5;
      --accent: #1b6f7a;
      --good: #1f7a4a;
      --warn: #b85618;
      --bad: #b32d3a;
      --unknown: #707780;
    }}

    * {{ box-sizing: border-box; }}

    body {{
      margin: 0;
      color: var(--ink);
      background: #ffffff;
      font-family: Arial, Helvetica, sans-serif;
      line-height: 1.4;
    }}

    header.report-header {{
      padding: 28px 32px 20px;
      border-bottom: 1px solid var(--line);
      background: #eef3f0;
    }}

    h1, h2, h3, p {{ margin-top: 0; }}

    h1 {{
      margin-bottom: 8px;
      font-size: 30px;
      letter-spacing: 0;
    }}

    .report-meta {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      color: var(--muted);
      font-size: 14px;
    }}

    .metrics {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 12px;
      padding: 18px 32px;
      border-bottom: 1px solid var(--line);
    }}

    .metric {{
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 14px;
      background: #fff;
    }}

    .metric b {{
      display: block;
      font-size: 24px;
      margin-bottom: 3px;
    }}

    main {{ padding: 22px 32px 36px; }}

    .case {{
      border: 1px solid var(--line);
      border-radius: 8px;
      margin-bottom: 22px;
      overflow: hidden;
    }}

    .case-header {{
      display: flex;
      justify-content: space-between;
      gap: 16px;
      padding: 18px;
      background: var(--panel);
      border-bottom: 1px solid var(--line);
    }}

    .case-header h2 {{
      margin-bottom: 0;
      font-size: 21px;
      letter-spacing: 0;
    }}

    .eyebrow {{
      margin-bottom: 4px;
      color: var(--muted);
      font-size: 13px;
      text-transform: uppercase;
    }}

    .status {{
      align-self: flex-start;
      border-radius: 999px;
      padding: 7px 10px;
      color: #fff;
      font-weight: 700;
      white-space: nowrap;
    }}

    .status.correct {{ background: var(--good); }}
    .status.review {{ background: var(--warn); }}

    .summary {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      padding: 12px 18px;
      border-bottom: 1px solid var(--line);
      color: var(--muted);
      font-size: 14px;
    }}

    .summary span {{
      border: 1px solid var(--line);
      border-radius: 999px;
      padding: 4px 9px;
      background: #fff;
    }}

    .top-candidates {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 10px;
      padding: 14px 18px;
      border-bottom: 1px solid var(--line);
      background: #fbfcfa;
    }}

    .candidate {{
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      align-items: stretch;
      gap: 8px;
      min-width: 0;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 8px 10px;
      background: #fff;
      font-size: 14px;
    }}

    .candidate.with-image {{
      grid-template-columns: 112px minmax(0, 1fr);
    }}

    .candidate img,
    .candidate .missing {{
      width: 112px;
      height: 86px;
      border-radius: 6px;
    }}

    .candidate-meta {{
      display: flex;
      flex-wrap: wrap;
      align-content: center;
      align-items: center;
      gap: 7px;
      min-width: 0;
    }}

    .rank {{
      color: var(--muted);
      white-space: nowrap;
    }}

    .candidate-id {{
      font-weight: 700;
      white-space: nowrap;
    }}

    .candidate-score {{
      min-width: 0;
      overflow: hidden;
      color: var(--muted);
      text-overflow: ellipsis;
      white-space: nowrap;
    }}

    .visual-grid {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      padding: 18px;
    }}

    .visual-grid article,
    .details-grid article {{
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      background: #fff;
    }}

    .visual-grid h3,
    .details-grid h3 {{
      margin-bottom: 9px;
      font-size: 15px;
    }}

    img {{
      display: block;
      width: 100%;
      height: 220px;
      object-fit: contain;
      background: #f1f3ef;
      border-radius: 6px;
    }}

    .missing {{
      display: grid;
      place-items: center;
      height: 220px;
      color: var(--unknown);
      background: #f1f3ef;
      border-radius: 6px;
      text-align: center;
      padding: 10px;
    }}

    .details-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr 1fr;
      gap: 12px;
      padding: 0 18px 18px;
    }}

    dl {{
      display: grid;
      grid-template-columns: minmax(120px, 45%) 1fr;
      gap: 6px 10px;
      margin: 0;
      font-size: 14px;
    }}

    dt {{ color: var(--muted); }}
    dd {{ margin: 0; font-weight: 700; }}

    .warnings ul {{
      margin: 0;
      padding-left: 18px;
    }}

    .warnings li {{ margin-bottom: 8px; }}

    table {{
      width: calc(100% - 36px);
      margin: 0 18px 18px;
      border-collapse: collapse;
      font-size: 14px;
    }}

    th, td {{
      border-top: 1px solid var(--line);
      padding: 9px;
      text-align: left;
      vertical-align: top;
    }}

    th {{
      color: var(--muted);
      font-weight: 700;
    }}

    .pill {{
      display: inline-block;
      border-radius: 999px;
      padding: 3px 8px;
      color: #fff;
      font-size: 12px;
      font-weight: 700;
    }}

    .pill.same {{ background: var(--good); }}
    .pill.close {{ background: var(--accent); }}
    .pill.different {{ background: var(--bad); }}
    .pill.unknown {{ background: var(--unknown); }}

    @media (max-width: 1000px) {{
      .top-candidates {{ grid-template-columns: 1fr; }}
      .visual-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .details-grid {{ grid-template-columns: 1fr; }}
    }}

    @media (max-width: 640px) {{
      header.report-header,
      .metrics,
      main {{ padding-left: 16px; padding-right: 16px; }}

      .case-header {{ flex-direction: column; }}
      .visual-grid {{ grid-template-columns: 1fr; }}
      img, .missing {{ height: 190px; }}
      table {{ display: block; overflow-x: auto; }}
    }}
  </style>
</head>
<body>
  <header class="report-header">
    <h1>Cable Correct Rank-1 Review</h1>
    <div class="report-meta">
      <span>Generated: {html.escape(generated)}</span>
      <span>Metadata: {html.escape(str(Path(metadata_path).name))}</span>
      <span>Predictions: {html.escape(str(source_text))}</span>
      <span><a href="{rescue_href}" target="_blank" rel="noopener">Open rank-1 misses report</a></span>
    </div>
  </header>

  <section class="metrics">
    <div class="metric"><b>{len(all_query_image_cases)}</b><span>query cases</span></div>
    <div class="metric"><b>{len(cases_for_render)}</b><span>individual cable displays</span></div>
    <div class="metric"><b>{rank1_correct}</b><span>correct rank-1 matches</span></div>
    <div class="metric"><b>{rank1_incorrect}</b><span>incorrect rank-1 matches</span></div>
    <div class="metric"><b>{rank1_accuracy:.1f}%</b><span>rank-1 accuracy</span></div>
    <div class="metric"><b>{top3_correct}</b><span>correct within top 3</span></div>
    <div class="metric"><b>{top3_accuracy:.1f}%</b><span>top-3 accuracy</span></div>
    <div class="metric"><b>{skipped_missing_metadata}</b><span>skipped missing metadata</span></div>
    <div class="metric"><b>{skipped_rank}</b><span>skipped outside rank filter</span></div>
  </section>

  <main>
    {cases}
  </main>
</body>
</html>
"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(document)

    render_rescue_report(
        cases_for_render=cases_for_render,
        metadata=metadata,
        photo_root=photo_root,
        query_image_root=query_image_root,
        output_path=rescue_path,
        main_output_path=Path(output_path),
        predictions_path=predictions_path,
        metadata_path=metadata_path,
    )


def write_sample_predictions(path):
    rows = [
        {
            "query_cable_id": "cable_0001",
            "predicted_cable_id": "cable_0001",
            "rank": "1",
            "confidence": "0.94",
            "query_image": "reference_photos/cable_0001/cs1.jpg",
        },
        {
            "query_cable_id": "cable_0041",
            "predicted_cable_id": "cable_0040",
            "rank": "1",
            "confidence": "0.61",
            "query_image": "reference_photos/cable_0041/cs1.jpg",
        },
        {
            "query_cable_id": "cable_0034",
            "predicted_cable_id": "cable_0035",
            "rank": "1",
            "confidence": "0.57",
            "query_image": "reference_photos/cable_0034/sl1.jpg",
        },
    ]

    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "query_cable_id",
                "predicted_cable_id",
                "rank",
                "confidence",
                "query_image",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate an HTML visual review report for cable match predictions."
    )
    parser.add_argument(
        "--metadata",
        default=str(DEFAULT_METADATA),
        help="Cable metadata JSON path.",
    )
    parser.add_argument(
        "--predictions",
        default="",
        help="Optional predictions CSV, JSON, or XLSX from comparison software.",
    )
    parser.add_argument(
        "--photo-root",
        default=str(DEFAULT_PHOTO_ROOT),
        help="Root folder containing cable photo folders.",
    )
    parser.add_argument(
        "--query-image-root",
        default=str(DEFAULT_QUERY_IMAGE_ROOT),
        help="Root folder containing evaluation query image folders.",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Output HTML report path.",
    )
    parser.add_argument(
        "--demo-limit",
        type=int,
        default=8,
        help="Number of demo comparisons if no predictions file is supplied.",
    )
    parser.add_argument(
        "--max-rank",
        type=int,
        default=3,
        help="Keep only predictions with rank <= this value. Use 0 for all ranks.",
    )
    parser.add_argument(
        "--write-sample-predictions",
        action="store_true",
        help="Write sample_match_predictions.csv and exit.",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    if args.write_sample_predictions:
        sample_path = PROJECT_DIR / "sample_match_predictions.csv"
        write_sample_predictions(sample_path)
        print(f"Wrote sample predictions: {sample_path}")
        return

    metadata = load_metadata(args.metadata)
    raw_rows = read_predictions(args.predictions)
    max_rank = None if args.max_rank == 0 else args.max_rank
    rows, skipped_missing_metadata, skipped_rank = normalize_prediction_rows(
        raw_rows,
        metadata,
        max_rank=max_rank,
    )

    if not rows:
        rows = demo_predictions(metadata, limit=args.demo_limit)
        skipped_missing_metadata = 0
        skipped_rank = 0

    render_report(
        rows=rows,
        metadata=metadata,
        photo_root=args.photo_root,
        query_image_root=args.query_image_root,
        output_path=args.output,
        predictions_path=args.predictions,
        metadata_path=args.metadata,
        skipped_missing_metadata=skipped_missing_metadata,
        skipped_rank=skipped_rank,
    )

    print(f"Created visual review report: {args.output}")
    print(f"Comparisons included: {len(rows)}")
    print(f"Skipped missing metadata: {skipped_missing_metadata}")
    print(f"Skipped outside rank filter: {skipped_rank}")


if __name__ == "__main__":
    main()
