"""DICOM validation and conversion helpers."""

import os
from subprocess import Popen, CalledProcessError, check_output
from tempfile import NamedTemporaryFile
from subprocess import DEVNULL

import numpy as np
import pydicom
import imageio.v2 as imageio

from p_tqdm import p_map, p_umap
from oncodata.dicom_to_png.get_slice_count import get_slice_count

DEFAULT_WINDOW_LEVEL = "540"
DEFAULT_WINDOW_WIDTH = "580"


def has_one_slice(dicom_path):
    try:
        return get_slice_count(dicom_path) == 1
    except Exception as e:
        print(f"{dicom_path}: slice check failed: {e}")
        return False


def is_selected_dicom(dicom_path, selection_criteria):
    try:
        ds = pydicom.dcmread(dicom_path, stop_before_pixels=True, force=True)
    except Exception as e:
        print(f"{dicom_path}: header read failed: {e}")
        return False

    if not selection_criteria:
        return True

    for criteria in selection_criteria:
        ok = True
        for key, target in criteria.items():
            val = ds.get(key, None)
            if val is None:
                ok = False
                break

            # Allow "target" to be a set/list/tuple of acceptable values
            if isinstance(target, (list, tuple, set)):
                if str(val) not in {str(x) for x in target}:
                    ok = False
                    break
            else:
                if str(val) != str(target):
                    ok = False
                    break

        if ok:
            return True

    return False

def create_directory_if_necessary(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)


def dicom_to_png_pydicom(dicom_path, image_path):
    ds = pydicom.dcmread(dicom_path, force=True)
    arr = ds.pixel_array

    if arr.ndim == 3 and arr.shape[0] == 1:
        arr = arr[0]

    photo = str(ds.get("PhotometricInterpretation", "")).upper()
    if photo == "MONOCHROME1":
        arr = arr.max() - arr

    arr = arr.astype(np.float32)
    arr -= arr.min()
    mx = arr.max()
    if mx <= 0:
        out = np.zeros(arr.shape, dtype=np.uint16)
    else:
        out = (arr / mx * 65535.0).astype(np.uint16)

    imageio.imwrite(image_path, out)

def dicom_to_png_dcmtk(dicom_path, image_path, selection_criteria=(), skip_existing=True):
    """
    Convert DICOM -> PNG via DCMTK (dcmj2pnm). If DCMTK fails (e.g., JPEG2000 codec),
    fall back to pydicom-based conversion.

    DCMTK stdout/stderr is suppressed to avoid terminal/log spam.
    NOTE: Ensure you have `from subprocess import DEVNULL` imported at the top of the file.
    """
    if skip_existing and os.path.exists(image_path):
        return

    if not (is_selected_dicom(dicom_path, selection_criteria) and has_one_slice(dicom_path)):
        return

    create_directory_if_necessary(image_path)

    try:
        hdr = pydicom.dcmread(dicom_path, stop_before_pixels=True, force=True)
    except Exception as e:
        print(f"{dicom_path}: header read failed: {e}")
        return

    manufacturer = str(hdr.get("Manufacturer", "") or "")
    series_desc = str(hdr.get("SeriesDescription", "") or "")
    tsuid = str(hdr.file_meta.get("TransferSyntaxUID", "") or "")

    def run(cmd):
        try:
            rc = Popen(cmd, stdout=DEVNULL, stderr=DEVNULL).wait()
            return rc == 0 and os.path.exists(image_path) and os.path.getsize(image_path) > 0
        except Exception:
            return False

    ok = False

    if "GE" in manufacturer:
        try:
            check_output(
                ["dcmj2pnm", "+on2", "--use-voi-lut", "1", dicom_path, image_path],
                stderr=DEVNULL,
            )
            ok = os.path.exists(image_path) and os.path.getsize(image_path) > 0
        except CalledProcessError:
            ok = run(
                [
                    "dcmj2pnm",
                    "+on2",
                    "--sigmoid-function",
                    "--use-window",
                    "1",
                    dicom_path,
                    image_path,
                ]
            )

    elif "C-View" in series_desc:
        ok = run(
            [
                "dcmj2pnm",
                "+on2",
                "+Ww",
                DEFAULT_WINDOW_LEVEL,
                DEFAULT_WINDOW_WIDTH,
                dicom_path,
                image_path,
            ]
        )
    else:
        ok = run(["dcmj2pnm", "+on2", "--min-max-window", dicom_path, image_path])

    if not ok:
        # Keep this one line: it's the only useful signal that DCMTK couldn't decode (e.g., JPEG2000)
        print(f"{dicom_path}: DCMTK failed ({tsuid}), using pydicom fallback")
        dicom_to_png_pydicom(dicom_path, image_path)

def dicom_to_png_imagemagick(dicom_path, image_path, selection_criteria, skip_existing=True):
    if skip_existing and os.path.exists(image_path):
        return

    if not (is_selected_dicom(dicom_path, selection_criteria) and has_one_slice(dicom_path)):
        return

    create_directory_if_necessary(image_path)
    Popen(["convert", dicom_path, image_path]).wait()


def dicom_to_png_matlab(dicom_paths, image_paths, selection_criteria, skip_existing=True):
    if len(dicom_paths) != len(image_paths):
        raise ValueError("DICOM and image path lengths differ")

    dicom_paths = np.array(dicom_paths)
    image_paths = np.array(image_paths)

    if skip_existing:
        keep = p_map(lambda p: not os.path.exists(p), image_paths)
        dicom_paths = dicom_paths[keep]
        image_paths = image_paths[keep]

    keep = p_map(
        lambda p: is_selected_dicom(p, selection_criteria) and has_one_slice(p),
        dicom_paths,
    )
    dicom_paths = dicom_paths[keep]
    image_paths = image_paths[keep]

    if len(dicom_paths) == 0:
        return

    p_umap(create_directory_if_necessary, image_paths)

    with NamedTemporaryFile(suffix=".txt") as df, NamedTemporaryFile(suffix=".txt") as of:
        np.savetxt(df.name, dicom_paths, fmt="%s")
        np.savetxt(of.name, image_paths, fmt="%s")

        Popen([
            "matlab", "-nodisplay", "-nodesktop", "-nojvm",
            "-r", f"dicomToPng('{df.name}','{of.name}'); exit;"
        ]).wait()