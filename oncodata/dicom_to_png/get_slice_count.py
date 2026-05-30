import pydicom

def get_slice_count(dicom_path):
    """
    Robust slice/frame count.

    Prefer NumberOfFrames (0028,0008) when present (multi-frame DICOM).
    Otherwise treat as single-frame (common for mammography projections).
    Never raises due to missing tags or parsing external tool output.
    """
    try:
        ds = pydicom.dcmread(dicom_path, stop_before_pixels=True, force=True)
    except Exception:
        # If it can't be read reliably, be conservative and return 1
        return 1

    nframes = ds.get("NumberOfFrames", None)
    if nframes is None:
        return 1

    try:
        # Sometimes it's stored as a string
        return int(nframes)
    except Exception:
        return 1


def get_slice_count_from_metadata(dicom_path):
    """
    Backwards-compatible alias (kept for existing imports).
    """
    return get_slice_count(dicom_path)