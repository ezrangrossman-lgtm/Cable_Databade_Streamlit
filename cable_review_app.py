from pathlib import Path

import streamlit as st
from openpyxl import load_workbook

import visual_review_report as review


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_EXCEL = PROJECT_DIR / "Cable_excel_100_rows.xlsx"
DEFAULT_METADATA = PROJECT_DIR / "Cable_JSON_100_rows.json"
DEFAULT_PREDICTIONS = PROJECT_DIR / "eval_predictions.xlsx"
DEFAULT_PHOTO_ROOT = PROJECT_DIR / "CablePictures3"
DEFAULT_QUERY_IMAGE_ROOT = PROJECT_DIR / "EvaluationImages" / "EvaluationImages"


ANNOTATION_COLUMNS = [
    "cable_id",
    "Cu%",
    "Cable_type",
    "Conductor_count",
    "Conductor_Type(Cu/Al)",
    "Shielding",
    "Core_geometry",
    "Outer_sleeve_color_side_view",
    "Outer_ring_color_cross_section",
    "Outer_protection",
    "Cable_diameter_mm",
    "Reviewed",
    "Notes",
]


def clean(value):
    if value is None:
        return ""
    value = str(value).strip()
    if value.lower() in ("", "none", "null", "nan"):
        return ""
    return value


def file_signature(path):
    path = Path(path)
    if not path.exists():
        return ""
    stat = path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


@st.cache_data(show_spinner=False)
def load_annotations(excel_path, signature):
    workbook = load_workbook(excel_path, read_only=True, data_only=True)
    worksheet = workbook["Image_Labels"]
    headers = [clean(cell.value) for cell in worksheet[1]]
    rows = []

    for row in worksheet.iter_rows(min_row=2, values_only=True):
        row_dict = {
            headers[index]: clean(value)
            for index, value in enumerate(row)
            if index < len(headers)
        }
        rows.append(row_dict)

    return rows


@st.cache_data(show_spinner=False)
def load_metadata(metadata_path, signature):
    return review.load_metadata(metadata_path)


@st.cache_data(show_spinner=False)
def load_predictions(predictions_path, signature):
    return review.read_predictions(predictions_path)


def normalize_cases(raw_predictions, metadata, max_rank):
    normalized, skipped_missing, skipped_rank = review.normalize_prediction_rows(
        raw_predictions,
        metadata,
        max_rank=max_rank,
    )
    query_image_cases = review.group_prediction_rows(normalized)
    individual_cases = review.collapse_to_individual_cables(query_image_cases)

    return normalized, query_image_cases, individual_cases, skipped_missing, skipped_rank


def display_value(value, fallback="Unknown"):
    value = clean(value)
    return value if value else fallback


def first_present(*values):
    for value in values:
        value = clean(value)
        if value:
            return value
    return ""


def case_is_top3_correct(case):
    return any(
        candidate["query_id"] == candidate["predicted_id"]
        for candidate in case.get("candidates", [])
    )


def candidate_summary(case):
    parts = []
    for candidate in case.get("candidates", []):
        label = "correct" if candidate["query_id"] == candidate["predicted_id"] else "review"
        score = display_value(candidate.get("confidence"), "no score")
        parts.append(
            f"Rank {candidate.get('rank')}: {candidate['predicted_id']} ({score}, {label})"
        )
    return parts


def rank1_summary(case):
    score = display_value(case.get("confidence"), "no score")
    label = "correct" if case["query_id"] == case["predicted_id"] else "review"
    return f"Rank 1: {case['predicted_id']} ({score}, {label})"


def annotation_grid(annotation):
    sections = [
        (
            "Identity",
            ["cable_id", "Cu%", "Cable_diameter_mm", "Reviewed"],
        ),
        (
            "Construction",
            [
                "Cable_type",
                "Conductor_count",
                "Conductor_Type(Cu/Al)",
                "Shielding",
                "Core_geometry",
            ],
        ),
        (
            "Appearance",
            [
                "Outer_sleeve_color_side_view",
                "Outer_ring_color_cross_section",
                "Outer_protection",
            ],
        ),
        (
            "Notes",
            ["Notes"],
        ),
    ]

    for title, fields in sections:
        st.markdown(f"**{title}**")
        columns = st.columns(2)
        for index, field in enumerate(fields):
            value = display_value(annotation.get(field), "Not filled")
            with columns[index % 2]:
                st.markdown(
                    f"""
                    <div style="
                        border: 1px solid #d9ded9;
                        border-radius: 8px;
                        padding: 0.55rem 0.7rem;
                        margin-bottom: 0.55rem;
                        background: #fbfcfa;
                    ">
                        <div style="font-size: 0.76rem; color: #5d6965;">{field}</div>
                        <div style="font-weight: 700; color: #17201d;">{value}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


def image_path_for(root, cable_id, record, view):
    path = review.image_path(root, cable_id, record, view)
    return PROJECT_DIR / path if path else None


def query_image_path(query_root, case):
    path = review.display_image_path(
        case.get("source"),
        query_id=case["query_id"],
        query_image_root=query_root,
    )
    return PROJECT_DIR / path if path else None


def render_case_card(
    case,
    metadata,
    photo_root,
    query_root,
    show_full_context=False,
    show_top3_summary=True,
):
    query_id = case["query_id"]
    predicted_id = case["predicted_id"]
    query_record = metadata.get(query_id, {})
    predicted_record = metadata.get(predicted_id, {})
    is_correct = query_id == predicted_id
    status = "Correct rank-1" if is_correct else "Rank-1 miss"
    case_count = case.get("case_count", 1)

    with st.container(border=True):
        header_left, header_right = st.columns([3, 1])
        with header_left:
            st.subheader(f"{query_id} -> {predicted_id}")
            st.caption(
                f"{status} | representative input: {display_value(case.get('source'))} | "
                f"{case_count} eval image{'s' if case_count != 1 else ''} represented"
            )
        with header_right:
            st.metric("Rank-1 score", display_value(case.get("confidence"), "n/a"))

        if show_top3_summary:
            st.write(" · ".join(candidate_summary(case)))
        else:
            st.write(rank1_summary(case))

        img_cols = st.columns(3 if show_full_context else 2)
        query_img = query_image_path(query_root, case)
        query_cross = image_path_for(photo_root, query_id, query_record, "cross")
        predicted_cross = image_path_for(photo_root, predicted_id, predicted_record, "cross")

        with img_cols[0]:
            st.caption("Query input")
            if query_img and query_img.exists():
                st.image(str(query_img), use_container_width=True)
            else:
                st.info("Query image not found")

        with img_cols[1]:
            st.caption("Reference cross-section")
            if query_cross and query_cross.exists():
                st.image(str(query_cross), use_container_width=True)
            else:
                st.info("Reference cross-section not found")

        if show_full_context:
            with img_cols[2]:
                st.caption("Rank-1 match cross-section")
                if predicted_cross and predicted_cross.exists():
                    st.image(str(predicted_cross), use_container_width=True)
                else:
                    st.info("Matched cross-section not found")

        if show_full_context:
            rows = []
            for field, label in review.MATCH_FIELDS:
                status_text, delta = review.compare_field(query_record, predicted_record, field)
                rows.append({
                    "Field": label,
                    "Query": display_value(query_record.get(field)),
                    "Rank-1 match": display_value(predicted_record.get(field)),
                    "Status": status_text,
                    "Difference": delta,
                })
            st.dataframe(rows, use_container_width=True, hide_index=True)


def annotation_table(rows):
    return [
        {column: row.get(column, "") for column in ANNOTATION_COLUMNS}
        for row in rows
    ]


def reviewed_counts(rows):
    yes = sum(1 for row in rows if clean(row.get("Reviewed")).lower() == "yes")
    no = len(rows) - yes
    return yes, no


def missing_photo_rows(rows, photo_root):
    missing = []
    for row in rows:
        cable_id = clean(row.get("cable_id"))
        folder = Path(photo_root) / cable_id
        side = clean(row.get("Side_view_filename"))
        cross = clean(row.get("Cross_section_filename"))
        problems = []

        if not folder.exists():
            problems.append("missing folder")
        if side and not (folder / side).exists():
            problems.append("missing side file")
        if cross and not (folder / cross).exists():
            problems.append("missing cross file")
        if not side:
            problems.append("blank side filename")
        if not cross:
            problems.append("blank cross filename")

        if problems:
            missing.append({
                "cable_id": cable_id,
                "photo_folder": str(folder),
                "problems": "; ".join(problems),
            })
    return missing


def flagged_quality_rows(rows):
    flagged = []
    for row in rows:
        if not clean(row.get("flagged")):
            continue

        flagged.append({
            "cable_id": row.get("cable_id", ""),
            "flagged": row.get("flagged", ""),
            "flag note": first_present(row.get("source_notes"), row.get("Notes")),
            "source notes": row.get("source_notes", ""),
            "notes": row.get("Notes", ""),
        })

    return flagged


def main():
    st.set_page_config(
        page_title="Cable Review App",
        page_icon="",
        layout="wide",
    )

    st.title("Cable Review App")

    with st.sidebar:
        st.header("Files")
        excel_path = Path(st.text_input("Annotation Excel", str(DEFAULT_EXCEL)))
        metadata_path = Path(st.text_input("Metadata JSON", str(DEFAULT_METADATA)))
        predictions_path = Path(st.text_input("Predictions", str(DEFAULT_PREDICTIONS)))
        photo_root = Path(st.text_input("Reference photo root", str(DEFAULT_PHOTO_ROOT)))
        query_root = Path(st.text_input("Query image root", str(DEFAULT_QUERY_IMAGE_ROOT)))
        max_rank = st.number_input("Max rank", min_value=0, value=3, step=1)

        if st.button("Reload data", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    missing_paths = [
        path for path in [excel_path, metadata_path, predictions_path, photo_root, query_root]
        if not path.exists()
    ]
    if missing_paths:
        st.error("Missing required paths: " + ", ".join(str(path) for path in missing_paths))
        return

    with st.spinner("Loading cable data..."):
        annotations = load_annotations(str(excel_path), file_signature(excel_path))
        metadata = load_metadata(str(metadata_path), file_signature(metadata_path))
        raw_predictions = load_predictions(str(predictions_path), file_signature(predictions_path))
        normalized, query_image_cases, individual_cases, skipped_missing, skipped_rank = normalize_cases(
            raw_predictions,
            metadata,
            max_rank=None if max_rank == 0 else max_rank,
        )

    rank1_correct = sum(1 for case in query_image_cases if case["query_id"] == case["predicted_id"])
    rank1_misses = len(query_image_cases) - rank1_correct
    top3_correct = sum(1 for case in query_image_cases if case_is_top3_correct(case))
    reviewed_yes, reviewed_no = reviewed_counts(annotations)

    metrics = st.columns(8)
    metrics[0].metric("Metadata cables", len(metadata))
    metrics[1].metric("Evaluated cables", len({case["query_id"] for case in query_image_cases}))
    metrics[2].metric("Query cases", len(query_image_cases))
    metrics[3].metric("Individual displays", len(individual_cases))
    metrics[4].metric("Rank-1 correct", rank1_correct)
    metrics[5].metric("Rank-1 misses", rank1_misses)
    metrics[6].metric("Top-3 correct", top3_correct)
    metrics[7].metric("Reviewed", f"{reviewed_yes}/{len(annotations)}")

    if skipped_missing or skipped_rank:
        st.caption(
            f"Skipped missing metadata: {skipped_missing} | "
            f"Skipped outside rank filter: {skipped_rank}"
        )

    tab_overview, tab_correct, tab_misses, tab_browser, tab_quality = st.tabs([
        "Overview",
        "Correct Rank-1",
        "Rank-1 Misses",
        "Cable Browser",
        "Data Quality",
    ])

    with tab_overview:
        st.subheader("Annotation Table")
        st.dataframe(annotation_table(annotations), use_container_width=True, hide_index=True)

    correct_cases = [
        case for case in individual_cases
        if case["query_id"] == case["predicted_id"]
    ]
    miss_cases = [
        case for case in individual_cases
        if case["query_id"] != case["predicted_id"]
    ]
    query_image_miss_cases = [
        case for case in query_image_cases
        if case["query_id"] != case["predicted_id"]
    ]

    with tab_correct:
        st.subheader("Correct Rank-1 Matches")
        filter_text = st.text_input("Filter correct cases", "", key="correct_filter")
        shown = [
            case for case in correct_cases
            if filter_text.lower() in case["query_id"].lower()
        ]
        for case in shown:
            render_case_card(
                case,
                metadata,
                photo_root,
                query_root,
                show_full_context=False,
                show_top3_summary=False,
            )

    with tab_misses:
        st.subheader("Rank-1 Misses")
        view_mode = st.radio(
            "Miss display mode",
            ["Individual cables", "All query-image cases"],
            horizontal=True,
        )
        active_miss_cases = (
            query_image_miss_cases
            if view_mode == "All query-image cases"
            else miss_cases
        )
        rescued = [case for case in active_miss_cases if case_is_top3_correct(case)]
        not_rescued = [case for case in active_miss_cases if not case_is_top3_correct(case)]

        miss_metrics = st.columns(3)
        miss_metrics[0].metric("Miss displays", len(active_miss_cases))
        miss_metrics[1].metric("Rescued in top 3", len(rescued))
        miss_metrics[2].metric("Not rescued", len(not_rescued))
        st.caption(
            f"Overall rank-1 misses across all query images: {rank1_misses}. "
            f"Current mode: {view_mode}."
        )

        rescue_mode = st.radio(
            "Miss type",
            ["All misses", "Rescued in top 3", "Not rescued"],
            horizontal=True,
        )
        if rescue_mode == "Rescued in top 3":
            shown = rescued
        elif rescue_mode == "Not rescued":
            shown = not_rescued
        else:
            shown = active_miss_cases

        for case in shown:
            render_case_card(case, metadata, photo_root, query_root, show_full_context=True)

    with tab_browser:
        st.subheader("Cable Browser")
        cable_ids = sorted(metadata)
        selected = st.selectbox("Cable ID", cable_ids)
        record = metadata[selected]
        matching_annotation = next(
            (row for row in annotations if row.get("cable_id") == selected),
            {},
        )

        col_a, col_b, col_c = st.columns([1, 1, 1])
        with col_a:
            st.caption("Side view")
            side = image_path_for(photo_root, selected, record, "side")
            if side and side.exists():
                st.image(str(side), use_container_width=True)
            else:
                st.info("No side-view image")
        with col_b:
            st.caption("Cross section")
            cross = image_path_for(photo_root, selected, record, "cross")
            if cross and cross.exists():
                st.image(str(cross), use_container_width=True)
            else:
                st.info("No cross-section image")
        with col_c:
            st.caption("Annotation")
            annotation_grid({
                column: matching_annotation.get(column, "")
                for column in ANNOTATION_COLUMNS
            })

    with tab_quality:
        st.subheader("Data Quality")
        unreviewed = [
            row for row in annotations
            if clean(row.get("Reviewed")).lower() != "yes"
        ]
        flagged = flagged_quality_rows(annotations)
        missing_photos = missing_photo_rows(annotations, photo_root)

        q1, q2, q3 = st.columns(3)
        q1.metric("Unreviewed rows", len(unreviewed))
        q2.metric("Flagged rows", len(flagged))
        q3.metric("Photo issues", len(missing_photos))

        st.caption("Unreviewed rows")
        st.dataframe(annotation_table(unreviewed), use_container_width=True, hide_index=True)

        st.caption("Flagged rows")
        st.dataframe(flagged, use_container_width=True, hide_index=True)

        st.caption("Photo issues")
        st.dataframe(missing_photos, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
