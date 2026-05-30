"""Convert a DICOM directory tree to PNGs, preserving subfolder structure,
and write accounting CSVs (converted vs skipped/failed).

Input layout:
  dicom_dir/
    <exam_id_1>/*.dcm
    <exam_id_2>/*.dcm
    ...

Output layout:
  png_dir/
    <exam_id_1>/*.png
    <exam_id_2>/*.png
    conversion_converted.csv
    conversion_skipped_failed.csv
"""

import argparse
import csv
import json
import os
import sys
from datetime import datetime
from functools import partial

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))

from p_tqdm import p_umap

from oncodata.dicom_to_png.dicom_to_png import (
    dicom_to_png_dcmtk,
    dicom_to_png_imagemagick,
    dicom_to_png_matlab,
    is_selected_dicom,
    has_one_slice,
)

# Optional strict criteria (leave --dicom_types empty to convert everything readable)
MAMMOGRAM_SELECTION_CRITERIA = {
    "SOPClassUID": (
        "1.2.840.10008.5.1.4.1.1.1.2",    # For Presentation
        "1.2.840.10008.5.1.4.1.1.1.2.1",  # For Processing
    )
}
BPE_MRI_SELECTION_CRITERIA = {
    "Modality": "MR",
    "SeriesNumber": "2000",
    "InstanceNumber": "8",
}

DICOM_TYPES = {"bpe_mri": BPE_MRI_SELECTION_CRITERIA, "mammo": MAMMOGRAM_SELECTION_CRITERIA}


def dicom_path_to_png_path(dicom_path: str, dicom_dir: str, png_dir: str, dicom_ext: str) -> str:
    """Map input DICOM path -> output PNG path, preserving relative subfolders."""
    rel = os.path.relpath(dicom_path, start=dicom_dir).replace("\\", "/")
    if dicom_ext and rel.endswith(dicom_ext):
        rel = rel[: -len(dicom_ext)]
    return os.path.join(png_dir, rel + ".png")


def collect_dicom_paths(dicom_dir: str, dicom_ext: str) -> list:
    dicom_paths = []
    for root, _, files in os.walk(dicom_dir):
        for f in files:
            if f.startswith("."):
                continue
            if dicom_ext and not f.endswith(dicom_ext):
                continue
            dicom_paths.append(os.path.join(root, f))
    return dicom_paths


def write_csv(path: str, rows: list, fieldnames: list) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def main(args):
    print("Extracting DICOM paths")

    if args.dicom_list_json is not None:
        with open(args.dicom_list_json, "r") as f:
            dicom_paths = json.load(f)
    else:
        dicom_paths = collect_dicom_paths(args.dicom_dir, args.dicom_ext)

    if not dicom_paths:
        print("No DICOMs found. Check --dicom_dir and --dicom_ext.")
        return

    image_paths = [dicom_path_to_png_path(p, args.dicom_dir, args.png_dir, args.dicom_ext) for p in dicom_paths]

    # Build selection criteria (empty => convert everything readable)
    selection_criteria = []
    for dicom_type in args.dicom_types:
        crit = DICOM_TYPES.get(dicom_type)
        if crit is None:
            raise ValueError(f"Unsupported dicom_type: {dicom_type}")
        selection_criteria.append(crit)
    selection_criteria = tuple(selection_criteria)

    # Choose backend callable
    if args.dcmtk:
        backend_name = "dcmtk"
        backend_fn = partial(dicom_to_png_dcmtk, selection_criteria=selection_criteria)
    elif args.imagemagick:
        backend_name = "imagemagick"
        backend_fn = partial(dicom_to_png_imagemagick, selection_criteria=selection_criteria)
    else:
        backend_name = "matlab"
        backend_fn = None  # handled separately below

    overwrite = bool(args.overwrite)

    def process_one(dicom_path: str, image_path: str) -> dict:
        """Return a record with status and optional detail."""
        record = {
            "dicom_path": dicom_path,
            "png_path": image_path,
            "backend": backend_name,
            "status": "",
            "detail": "",
        }

        try:
            # Overwrite/skip logic
            if (not overwrite) and os.path.exists(image_path) and os.path.getsize(image_path) > 0:
                record["status"] = "skipped_existing"
                return record

            # Classification of skips (only meaningful when selection criteria is non-empty)
            if selection_criteria and (not is_selected_dicom(dicom_path, selection_criteria)):
                record["status"] = "skipped_selection"
                return record

            if not has_one_slice(dicom_path):
                record["status"] = "skipped_not_one_slice"
                return record

            # Convert
            if backend_name == "matlab":
                # Matlab backend is batch-oriented; we won't use per-file processing here
                record["status"] = "failed"
                record["detail"] = "matlab_backend_not_supported_in_per_file_mode"
                return record

            # Ensure parent folder exists (converter also does this, but harmless)
            os.makedirs(os.path.dirname(image_path), exist_ok=True)

            # Run conversion. Converter handles dcmtk->pydicom fallback internally.
            backend_fn(dicom_path, image_path, skip_existing=False)

            # Verify output
            if os.path.exists(image_path) and os.path.getsize(image_path) > 0:
                record["status"] = "converted"
            else:
                record["status"] = "failed"
                record["detail"] = "no_output_written"
            return record

        except Exception as e:
            record["status"] = "failed"
            record["detail"] = f"{type(e).__name__}: {e}"
            return record

    # Matlab backend is batch-based; handle separately (still write accounting)
    if backend_name == "matlab":
        print("Converting to PNG (Matlab)")

        # Build a skip mask first (selection + one-slice + overwrite/skip_existing)
        selected = []
        for d, out in zip(dicom_paths, image_paths):
            if (not overwrite) and os.path.exists(out) and os.path.getsize(out) > 0:
                selected.append(("skipped_existing", d, out))
                continue
            if selection_criteria and (not is_selected_dicom(d, selection_criteria)):
                selected.append(("skipped_selection", d, out))
                continue
            if not has_one_slice(d):
                selected.append(("skipped_not_one_slice", d, out))
                continue
            selected.append(("to_convert", d, out))

        to_convert = [(d, out) for status, d, out in selected if status == "to_convert"]
        skipped = [dict(dicom_path=d, png_path=out, backend=backend_name, status=status, detail="") for status, d, out in selected if status != "to_convert"]

        if to_convert:
            dicoms_batch = [d for d, _ in to_convert]
            outs_batch = [o for _, o in to_convert]
            dicom_to_png_matlab(dicoms_batch, outs_batch, selection_criteria, skip_existing=False)

        # Post-check converted vs failed
        converted = []
        failed = []
        for d, out in to_convert:
            if os.path.exists(out) and os.path.getsize(out) > 0:
                converted.append(dict(dicom_path=d, png_path=out, backend=backend_name, status="converted", detail=""))
            else:
                failed.append(dict(dicom_path=d, png_path=out, backend=backend_name, status="failed", detail="no_output_written"))

        # Write CSVs
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        converted_csv = os.path.join(args.png_dir, f"conversion_converted_{ts}.csv")
        other_csv = os.path.join(args.png_dir, f"conversion_skipped_failed_{ts}.csv")

        fields = ["dicom_path", "png_path", "backend", "status", "detail"]
        write_csv(converted_csv, converted, fields)
        write_csv(other_csv, skipped + failed, fields)

        print(f"Wrote: {converted_csv}")
        print(f"Wrote: {other_csv}")
        print(f"Summary: converted={len(converted)} skipped={len(skipped)} failed={len(failed)}")
        return

    # Non-matlab: parallel per-file processing
    print(f"Converting to PNG ({backend_name})")
    records = p_umap(process_one, dicom_paths, image_paths)

    converted = [r for r in records if r["status"] == "converted"]
    other = [r for r in records if r["status"] != "converted"]

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    converted_csv = os.path.join(args.png_dir, f"conversion_converted_{ts}.csv")
    other_csv = os.path.join(args.png_dir, f"conversion_skipped_failed_{ts}.csv")

    fields = ["dicom_path", "png_path", "backend", "status", "detail"]
    write_csv(converted_csv, converted, fields)
    write_csv(other_csv, other, fields)

    print(f"Wrote: {converted_csv}")
    print(f"Wrote: {other_csv}")
    print(f"Summary: converted={len(converted)} skipped_failed={len(other)} (total={len(records)})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dicom_dir", required=True, help="Root directory containing exam subfolders of DICOMs.")
    parser.add_argument("--dicom_list_json", default=None, help="Optional JSON list of explicit DICOM paths.")
    parser.add_argument("--png_dir", required=True, help="Root output directory; mirrors input structure.")

    parser.add_argument("--dcmtk", action="store_true")
    parser.add_argument("--imagemagick", action="store_true")
    parser.add_argument("--matlab", action="store_true")

    parser.add_argument(
        "--dicom_ext",
        default=".dcm",
        help='DICOM extension filter (e.g., ".dcm"). Use "" to include all files.',
    )
    parser.add_argument(
        "--dicom_types",
        nargs="*",
        default=[],
        help="Optional filters (e.g., mammo bpe_mri). Empty converts all readable DICOMs.",
    )
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing PNGs.")

    args = parser.parse_args()

    if sum([args.dcmtk, args.imagemagick, args.matlab]) != 1:
        raise SystemExit("Specify exactly one conversion backend")

    os.makedirs(args.png_dir, exist_ok=True)
    main(args)