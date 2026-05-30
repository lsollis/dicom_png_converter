# DICOM PNG Converter

Standalone DICOM-to-PNG converter based on the working OncoData conversion files.

## Features

- Recursively searches an input DICOM directory
- Preserves original subfolder/exam structure in the PNG output directory
- Uses DCMTK first
- Suppresses DCMTK stdout/stderr spam
- Falls back to pydicom + pylibjpeg for JPEG2000 DICOMs
- Normalizes fallback PNG output to full uint16 range `[0, 65535]`
- Writes accounting CSVs:
  - `conversion_converted_YYYYMMDD_HHMMSS.csv`
  - `conversion_skipped_failed_YYYYMMDD_HHMMSS.csv`

## Install

```bash
conda env create -f environment.yml
conda activate dicom-png
```

If the environment already exists:

```bash
conda env update -f environment.yml --prune
conda activate dicom-png
```

## Run

Convert all `.dcm` files under a parent folder while preserving subfolder structure:

```bash
python scripts/dicom_to_png/dicom_to_png.py \
  --dicom_dir "/path/to/dicom_parent_folder" \
  --png_dir "/path/to/output_png_parent_folder" \
  --dcmtk \
  --dicom_ext ".dcm"
```

Overwrite existing PNGs:

```bash
python scripts/dicom_to_png/dicom_to_png.py \
  --dicom_dir "/path/to/dicom_parent_folder" \
  --png_dir "/path/to/output_png_parent_folder" \
  --dcmtk \
  --dicom_ext ".dcm" \
  --overwrite
```

For RSNA-style datasets with stripped metadata, leave `--dicom_types` empty, which is the default.

Optional strict filters:

```bash
python scripts/dicom_to_png/dicom_to_png.py \
  --dicom_dir "/path/to/dicom_parent_folder" \
  --png_dir "/path/to/output_png_parent_folder" \
  --dcmtk \
  --dicom_ext ".dcm" \
  --dicom_types mammo
```

## Verify output

```bash
find "/path/to/output_png_parent_folder" -name "*.png" | head
```

Check intensity range:

```bash
python - <<'PY'
import glob, os
import imageio.v2 as imageio

for p in sorted(glob.glob("/path/to/output_png_parent_folder/**/*.png", recursive=True))[:10]:
    img = imageio.imread(p)
    print(os.path.basename(p), img.shape, img.dtype, img.min(), img.max())
PY
```

Expected fallback output is usually:

```text
uint16 0 65535
```
