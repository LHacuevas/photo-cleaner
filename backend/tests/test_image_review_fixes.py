"""
Regressions from the 2026-11 review of image processing: lossless JPEG rotation keeps every
other byte, derivatives keep metadata, odd EXIF values don't wipe the rest, TIFF/16-bit/PNG
edge cases, and FFmpeg with unusual file names.
"""

import piexif
import pytest
from PIL import Image, ImageOps
from PIL.TiffImagePlugin import ImageFileDirectory_v2

from conftest import full_exif, make_scene
from utils.image_processing import ROTATIONS, ImageProcessor

requires_ffmpeg = pytest.mark.skipif(not ImageProcessor.check_ffmpeg(), reason="FFmpeg not available")


def little_endian_exif(orientation: int = 1) -> bytes:
    """EXIF written by hand in Intel (II) byte order, as Canon/Sony/Android do; piexif writes MM"""
    import struct
    entries = [(0x010F, 2, 4, b"Cam\x00"), (0x0112, 3, 1, struct.pack("<HH", orientation, 0))]
    ifd = struct.pack("<H", len(entries))
    for tag, value_type, count, value in entries:
        ifd += struct.pack("<HHI", tag, value_type, count) + value
    ifd += struct.pack("<I", 0)
    return b"Exif\x00\x00" + b"II*\x00" + struct.pack("<I", 8) + ifd


def test_jpeg_rotation_only_changes_the_orientation_value(tmp_path):
    path = tmp_path / "le.jpg"
    make_scene().save(path, exif=little_endian_exif(1), quality=92)
    before = path.read_bytes()

    assert ImageProcessor.transform_original(path, ROTATIONS[90])

    after = path.read_bytes()
    assert len(after) == len(before)
    assert sum(a != b for a, b in zip(before, after)) == 1  # one byte of the SHORT value: 1 -> 6
    assert b"II*\x00" in after  # byte order kept
    with Image.open(path) as img:
        assert img.getexif()[0x0112] == 6
    assert not list(tmp_path.glob(".tmp-*"))


def test_jpeg_without_exif_can_still_be_rotated(tmp_path):
    path = tmp_path / "plain.jpg"
    make_scene().save(path, quality=92)

    assert ImageProcessor.transform_original(path, ROTATIONS[90])

    with Image.open(path) as img:
        assert img.getexif()[0x0112] == 6


def test_failed_rotation_leaves_no_temp_file(tmp_path):
    path = tmp_path / "ro.jpg"
    make_scene().save(path, exif=full_exif(), quality=92)
    path.chmod(0o444)
    try:
        assert not ImageProcessor.transform_original(path, ROTATIONS[90])
    finally:
        path.chmod(0o644)
    assert [p.name for p in tmp_path.iterdir()] == ["ro.jpg"]


def test_rotating_a_derivative_keeps_its_metadata(tmp_path):
    path = tmp_path / "web.jpg"
    make_scene().save(path, exif=full_exif(), quality=92)

    assert ImageProcessor.transform_derivative(path, ROTATIONS[90])

    exif = ImageProcessor.extract_exif(path)
    assert exif["date_taken"] is not None
    assert exif["gps_latitude"] == pytest.approx(41.3833, abs=1e-3)
    assert Image.open(path).size == (400, 600)


def test_zero_rationals_do_not_wipe_the_rest_of_the_exif(tmp_path):
    path = tmp_path / "nofix.jpg"
    exif = piexif.dump({
        "0th": {piexif.ImageIFD.Make: b"TestCam"},
        "Exif": {
            piexif.ExifIFD.DateTimeOriginal: b"2024:05:01 10:00:00",
            piexif.ExifIFD.FNumber: (0, 0),
        },
        "GPS": {
            piexif.GPSIFD.GPSLatitudeRef: b"N", piexif.GPSIFD.GPSLatitude: ((0, 0), (0, 0), (0, 0)),
            piexif.GPSIFD.GPSLongitudeRef: b"E", piexif.GPSIFD.GPSLongitude: ((0, 0), (0, 0), (0, 0)),
        },
    })
    make_scene().save(path, exif=exif)

    result = ImageProcessor.extract_exif(path)

    assert result["camera_make"] == "TestCam"
    assert result["date_taken"] is not None
    assert result["aperture"] is None
    assert result["gps_latitude"] is None


def make_tiff(path, orientation: int = 1):
    info = ImageFileDirectory_v2()
    info[270] = "description"
    info[315] = "artist"
    info[271] = "TiffCam"
    info[274] = orientation
    make_scene().save(path, tiffinfo=info)


def test_tiff_metadata_is_extracted(tmp_path):
    path = tmp_path / "scan.tif"
    make_tiff(path)

    assert ImageProcessor.extract_exif(path)["camera_make"] == "TiffCam"


def test_tiff_rotation_keeps_its_tags(tmp_path):
    path = tmp_path / "scan.tif"
    make_tiff(path)

    assert ImageProcessor.transform_lossless(path, ROTATIONS[90])

    with Image.open(path) as img:
        tags = img.getexif()
        assert img.size == (400, 600)
        assert (tags.get(270), tags.get(315), tags.get(271)) == ("description", "artist", "TiffCam")
        assert tags.get(274) in (None, 1)


def test_16_bit_tiff_thumbnail_is_not_white(tmp_path):
    path = tmp_path / "deep.tif"
    gradient = Image.linear_gradient("L").resize((400, 300)).convert("I").point(lambda v: v * 257)
    gradient.convert("I;16").save(path)

    assert ImageProcessor.generate_thumbnail(path, tmp_path / "thumbs" / "deep.tif")

    with Image.open(tmp_path / "thumbs" / "deep.tif") as thumb:
        pixels = list(thumb.convert("L").get_flattened_data())
    assert 100 < sum(pixels) / len(pixels) < 160


@pytest.mark.parametrize("extension", [".png", ".webp"])
def test_non_jpeg_thumbnail_follows_exif_orientation(tmp_path, extension):
    path = tmp_path / f"turned{extension}"
    params = {"lossless": True} if extension == ".webp" else {}
    make_scene().save(path, exif=piexif.dump({"0th": {piexif.ImageIFD.Orientation: 6}}), **params)

    assert ImageProcessor.generate_thumbnail(path, tmp_path / "thumbs" / path.name)

    with Image.open(tmp_path / "thumbs" / path.name) as thumb:
        assert ImageOps.exif_transpose(thumb).size == (200, 300)


@requires_ffmpeg
@pytest.mark.parametrize("name", ["img%03d.jpg", "Ávila Íñigo.jpg"])
def test_thumbnail_with_unusual_file_names(tmp_path, name):
    path = tmp_path / name
    make_scene().save(path, quality=92)

    assert ImageProcessor.generate_thumbnail(path, tmp_path / "thumbs" / name)

    with Image.open(tmp_path / "thumbs" / name) as thumb:
        assert thumb.size == (300, 200)
    assert not list((tmp_path / "thumbs").glob(".tmp-*"))
