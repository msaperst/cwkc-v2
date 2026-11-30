"""Generate a public gallery from explicitly approved private Drive uploads."""
import hashlib
import io
import json
from pathlib import Path
import tempfile

import gspread
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from PIL import Image, ImageOps, UnidentifiedImageError

from .getGoogleFormData import SEASON_CONFIG
from .photo_approvals import approved_photos

MAX_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_SIDE = 1600
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly",
          "https://www.googleapis.com/auth/drive.readonly"]


class PhotoRejected(ValueError):
    """A rejection with a fixed, safe-to-log reason."""


def rejection_reason(error: Exception) -> str:
    if isinstance(error, PhotoRejected):
        return str(error)
    if isinstance(error, HttpError):
        status = error.resp.status
        return f"Drive HTTP {status}" if type(status) is int and 100 <= status <= 599 else "Drive HTTP error"
    if isinstance(error, Image.DecompressionBombError):
        return "Pillow decompression safety limit"
    if isinstance(error, UnidentifiedImageError):
        return "unrecognized image content"
    if isinstance(error, OSError):
        return "image or I/O error"
    return "unexpected error"


def download_photo(drive, file_id: str) -> bytes:
    resource = drive.files()
    metadata = resource.get(fileId=file_id, fields="size,mimeType,trashed",
                            supportsAllDrives=True).execute()
    if metadata.get("trashed") or metadata.get("mimeType") not in {
        "image/jpeg", "image/png", "image/webp"
    }:
        raise PhotoRejected("Unsupported Drive photo type or trashed file")
    size = int(metadata.get("size", 0))
    if not 0 < size <= MAX_BYTES:
        raise PhotoRejected("Drive photo exceeds size limit or has no size")
    payload = resource.get_media(fileId=file_id, supportsAllDrives=True).execute()
    if not 0 < len(payload) <= MAX_BYTES or len(payload) != size:
        raise PhotoRejected("Drive photo size mismatch")
    return payload


def optimize(payload: bytes) -> bytes:
    """Decode only supported raster formats, rotate, resize and discard metadata."""
    if not 0 < len(payload) <= MAX_BYTES:
        raise PhotoRejected("Invalid photo size")
    with Image.open(io.BytesIO(payload), formats=["JPEG", "PNG", "WEBP"]) as source:
        if source.width * source.height > MAX_PIXELS:
            raise PhotoRejected(f"Photo exceeds {MAX_PIXELS} pixel limit")
        # Multi-picture JPEGs (MPO) expose is_animated even for still photos.
        # Publish only their primary frame, never the auxiliary frames.
        if getattr(source, "is_animated", False) and source.format != "MPO":
            raise PhotoRejected("Animated photo is unsupported")
        image = ImageOps.exif_transpose(source).convert("RGB")
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        clean = Image.new("RGB", image.size)
        clean.paste(image)
        output = io.BytesIO()
        clean.save(output, format="JPEG", quality=85, optimize=True)
        return output.getvalue()


def generate(photos, download, destination: Path, year: int) -> tuple[int, int]:
    """Build in staging; replace the public directory only after validation."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("Photo generation requires an empty output directory")
    manifest = []
    failures = 0
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        staging = Path(temporary) / "photos"
        staging.mkdir()
        for photo in photos:
            # Do not log source IDs, filenames, request URLs or exception payloads.
            stage = "download"
            try:
                payload = download(photo.file_id)
                stage = "optimization"
                image = optimize(payload)
            except Exception as error:
                # Omit unreadable photos, including previously published ones.
                # A failed file must not block removal of revoked approvals.
                failures += 1
                print(f"::warning::Approved photo rejected during {stage}: {rejection_reason(error)}")
                continue
            filename = hashlib.sha256(image).hexdigest() + ".jpg"
            (staging / filename).write_bytes(image)
            entry = {"school": photo.school, "category": photo.category,
                     "src": "assets/photos/" + filename, "alt": photo.alt}
            if entry not in manifest:
                manifest.append(entry)
        manifest.sort(key=lambda item: (item["category"], item["school"], item["src"]))
        (staging / "photos.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                            encoding="utf-8")
        (staging / "season.json").write_text(json.dumps({"year": year}) + "\n",
                                             encoding="utf-8")
        staging.replace(destination)
    return len(manifest), failures


def sync_photos(credentials_file: str, output: Path, response_rows=None) -> None:
    year = int(json.loads(SEASON_CONFIG.read_text(encoding="utf-8"))["year"])
    try:
        credentials = Credentials.from_service_account_file(credentials_file, scopes=SCOPES)
        client = gspread.authorize(credentials) if response_rows is None else None
        photos = approved_photos(client, year, response_rows)
        with build("drive", "v3", credentials=credentials, cache_discovery=False) as drive:
            count, failures = generate(photos, lambda file_id: download_photo(drive, file_id),
                                       output, year)
    except Exception:
        # If approvals cannot be verified, publish no photos rather than block
        # independently valid scores or retain possibly revoked images.
        print("::warning::Photo source unavailable or invalid; publishing empty gallery")
        count, failures = generate([], None, output, year)
    print(f"Prepared {count} approved gallery images")
    if failures:
        print(f"::warning::{failures} approved images were inaccessible or unsupported; omitted from gallery")

