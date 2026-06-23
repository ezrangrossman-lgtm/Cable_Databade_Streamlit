from pathlib import Path

import streamlit as st

import visual_review_report as review


APP_DIR = Path(__file__).resolve().parent
DEFAULT_METADATA = APP_DIR / "data" / "Cable_JSON_100_rows.json"
DEFAULT_PREDICTIONS = APP_DIR / "data" / "eval_predictions.xlsx"
DEFAULT_PHOTO_ROOT = APP_DIR / "images" / "CablePictures3"
DEFAULT_QUERY_IMAGE_ROOT = APP_DIR / "images" / "EvaluationImages" / "EvaluationImages"


ANNOTATION_FIELDS = [
    ("cu_percent", "Cu %"),
    ("cable_diameter_mm", "Diameter mm"),
    ("cable_type", "Cable type"),
    ("conductor_count", "Conductor count"),
    ("conductor_type", "Conductor material"),
    ("shielding", "Shielding"),
    ("core_geometry", "Core geometry"),
    ("outer_sleeve_color_side_view", "Side color"),
    ("outer_ring_color_cross_section", "Cross-section ring"),
    ("outer_protection", "Outer protection"),
    ("source_construction_type", "Source construction"),
    ("flagged", "Flagged"),
    ("notes", "Notes"),
]


def clean(value):
    if value is None:
        return ""
    value = str(value).strip()
    if value.lower() in ("", "none", "null", "nan"):
        return ""
    return value


def display_value(value, fallback="Unknown"):
    value = clean(value)
    return value if value else fallback


def first_present(*values):
    for value in values:
        value = clean(value)
        if value:
            return value
    return ""


def file_signature(path):
    if not path.exists():
        return ""
    stat = path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


@st.cache_data(show_spinner=False)
def load_metadata(path, signature):
    return review.load_metadata(path)


@st.cache_data(show_spinner=False)
def load_predictions(path, signature):
    return review.read_predictions(path)


def normalize_cases(raw_predictions, metadata, max_rank):
    normalized, skipped_missing, skipped_rank = review.normalize_prediction_rows(
        raw_predictions,
        metadata,
        max_rank=max_rank,
    )
    query_image_cases = review.group_prediction_rows(normalized)
    individual_cases = review.collapse_to_individual_cables(query_image_cases)
    return normalized, query_image_cases, individual_cases, skipped_missing, skipped_rank


def case_is_top3_correct(case):
    return any(
        candidate["query_id"] == candidate["predicted_id"]
        for candidate in case.get("candidates", [])
    )


def candidate_summary(case, rank1_only=False):
    candidates = case.get("candidates", [])
    if rank1_only:
        candidates = candidates[:1]

    parts = []
    for candidate in candidates:
        label = "correct" if candidate["query_id"] == candidate["predicted_id"] else "review"
        score = display_value(candidate.get("confidence"), "no score")
        parts.append(
            f"Rank {candidate.get('rank')}: {candidate['predicted_id']} ({score}, {label})"
        )
    return " · ".join(parts)


def image_path_for(root, cable_id, record, view):
    path = review.image_path(root, cable_id, record, view)
    return APP_DIR / path if path else None


def query_image_path(query_root, case):
    path = review.display_image_path(
        case.get("source"),
        query_id=case["query_id"],
        query_image_root=query_root,
    )
    return APP_DIR / path if path else None


def annotation_grid(record):
    sections = [
        ("Identity", ["cu_percent", "cable_diameter_mm", "flagged"]),
        ("Construction", ["cable_type", "conductor_count", "conductor_type", "shielding", "core_geometry"]),
        ("Appearance", ["outer_sleeve_color_side_view", "outer_ring_color_cross_section", "outer_protection"]),
        ("Source", ["source_construction_type", "notes"]),
    ]
    labels = dict(ANNOTATION_FIELDS)

    for title, fields in sections:
        st.markdown(f"**{title}**")
        columns = st.columns(2)
        for index, field in enumerate(fields):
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
                        <div style="font-size: 0.76rem; color: #5d6965;">{labels.get(field, field)}</div>
                        <div style="font-weight: 700; color: #17201d;">{display_value(record.get(field), "Not filled")}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


def render_case_card(case, metadata, photo_root, query_root, show_full_context=False, rank1_only=True):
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

        st.write(candidate_summary(case, rank1_only=rank1_only))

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


def missing_photo_rows(metadata, photo_root):
    missing = []
    for cable_id, record in metadata.items():
        folder = Path(photo_root) / cable_id
        side = clean(record.get("side_view_filename"))
        cross = clean(record.get("cross_section_filename"))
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
                "problems": "; ".join(problems),
            })
    return missing


def flagged_quality_rows(metadata):
    flagged = []
    for cable_id, record in metadata.items():
        if not clean(record.get("flagged")):
            continue

        flagged.append({
            "cable_id": cable_id,
            "flagged": record.get("flagged"),
            "flag note": first_present(record.get("source_notes"), record.get("notes")),
            "source notes": record.get("source_notes"),
            "notes": record.get("notes"),
        })

    return flagged


def main():
    st.set_page_config(page_title="Cable Review App", layout="wide")
    st.title("Cable Review App")

    with st.sidebar:
        st.header("Data")
        metadata_path = Path(st.text_input("Metadata JSON", str(DEFAULT_METADATA)))
        predictions_path = Path(st.text_input("Predictions", str(DEFAULT_PREDICTIONS)))
        photo_root = Path(st.text_input("Reference photo root", str(DEFAULT_PHOTO_ROOT)))
        query_root = Path(st.text_input("Query image root", str(DEFAULT_QUERY_IMAGE_ROOT)))
        max_rank = st.number_input("Max rank", min_value=0, value=3, step=1)
        if st.button("Reload data", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    missing_paths = [
        path for path in [metadata_path, predictions_path, photo_root, query_root]
        if not path.exists()
    ]
    if missing_paths:
        st.error("Missing required paths: " + ", ".join(str(path) for path in missing_paths))
        return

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

    metrics = st.columns(7)
    metrics[0].metric("Metadata cables", len(metadata))
    metrics[1].metric("Evaluated cables", len({case["query_id"] for case in query_image_cases}))
    metrics[2].metric("Query cases", len(query_image_cases))
    metrics[3].metric("Individual displays", len(individual_cases))
    metrics[4].metric("Rank-1 correct", rank1_correct)
    metrics[5].metric("Rank-1 misses", rank1_misses)
    metrics[6].metric("Top-3 correct", top3_correct)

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

    correct_cases = [case for case in individual_cases if case["query_id"] == case["predicted_id"]]
    miss_cases = [case for case in individual_cases if case["query_id"] != case["predicted_id"]]
    query_image_miss_cases = [case for case in query_image_cases if case["query_id"] != case["predicted_id"]]

    with tab_overview:
        st.subheader("Dataset")
        rows = []
        for cable_id, record in metadata.items():
            rows.append({
                "cable_id": cable_id,
                "Cu %": record.get("cu_percent"),
                "Cable type": record.get("cable_type"),
                "Conductor count": record.get("conductor_count"),
                "Shielding": record.get("shielding"),
                "Geometry": record.get("core_geometry"),
                "Diameter mm": record.get("cable_diameter_mm"),
            })
        st.dataframe(rows, use_container_width=True, hide_index=True)

    with tab_correct:
        st.subheader("Correct Rank-1 Matches")
        filter_text = st.text_input("Filter correct cases", "", key="correct_filter")
        shown = [case for case in correct_cases if filter_text.lower() in case["query_id"].lower()]
        for case in shown:
            render_case_card(case, metadata, photo_root, query_root, show_full_context=False, rank1_only=True)

    with tab_misses:
        st.subheader("Rank-1 Misses")
        view_mode = st.radio(
            "Miss display mode",
            ["Individual cables", "All query-image cases"],
            horizontal=True,
        )
        active_miss_cases = query_image_miss_cases if view_mode == "All query-image cases" else miss_cases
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
            render_case_card(case, metadata, photo_root, query_root, show_full_context=True, rank1_only=False)

    with tab_browser:
        st.subheader("Cable Browser")
        selected = st.selectbox("Cable ID", sorted(metadata))
        record = metadata[selected]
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
            annotation_grid(record)

    with tab_quality:
        st.subheader("Data Quality")
        flagged = flagged_quality_rows(metadata)
        photo_issues = missing_photo_rows(metadata, photo_root)
        q1, q2 = st.columns(2)
        q1.metric("Flagged rows", len(flagged))
        q2.metric("Photo issues", len(photo_issues))
        st.caption("Flagged rows")
        st.dataframe(flagged, use_container_width=True, hide_index=True)
        st.caption("Photo issues")
        st.dataframe(photo_issues, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
