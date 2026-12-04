"""Validated cover files; MySQL stores only their generated filenames."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from flask import abort, current_app, send_from_directory, url_for
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 12_000_000
NAME_PATTERN = re.compile(r"[0-9a-f]{32}\.jpg")


class CoverError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


@dataclass(frozen=True)
class CoverUpload:
    filename: str
    data: bytes


def folder():
    return Path(current_app.config["BOOK_COVER_FOLDER"])


def prepare(file):
    if not file or not file.filename:
        return None
    extension = file.filename.rsplit(".", 1)[-1].lower()
    if extension not in {"jpg", "jpeg", "png", "webp"}:
        raise CoverError("Choose a JPG, PNG, or WebP image.")
    data = file.stream.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise CoverError("Choose a nonempty image no larger than 5 MB.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise CoverError("Choose an image with no more than 12 million pixels.")
            if getattr(image, "n_frames", 1) != 1:
                raise CoverError("Choose a still image rather than an animation.")
            image.verify()
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1200, 1800), Image.Resampling.LANCZOS)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                normalized = Image.new("RGB", rgba.size, "white")
                normalized.paste(rgba, mask=rgba.getchannel("A"))
            else:
                normalized = image.convert("RGB")
            output = BytesIO()
            # Re-encoding strips the original filename, EXIF, and embedded payloads.
            normalized.save(output, format="JPEG", quality=88, optimize=True)
    except CoverError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise CoverError("That file could not be read as a valid JPG, PNG, or WebP image.") from None
    return CoverUpload(uuid4().hex + ".jpg", output.getvalue())


def save(upload):
    directory = folder()
    created = False
    if not NAME_PATTERN.fullmatch(upload.filename):
        raise CoverError("The cover could not be saved. Please try again shortly.", 503)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / upload.filename
        with target.open("xb") as stream:
            created = True
            stream.write(upload.data)
    except OSError:
        if created:
            discard(upload.filename)
        raise CoverError("The cover could not be saved. Please try again shortly.", 503) from None
    return upload.filename


def discard(filename):
    if filename and NAME_PATTERN.fullmatch(filename):
        try:
            (folder() / filename).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("An unused book cover could not be removed")


def cover_url(filename):
    if filename and NAME_PATTERN.fullmatch(filename) and (folder() / filename).is_file():
        return url_for("book_cover", filename=filename)
    return None


def init_app(app):
    app.config["BOOK_COVER_FOLDER"] = app.config.get("BOOK_COVER_FOLDER") or str(Path(app.instance_path) / "book-covers")
    app.jinja_env.globals["book_cover_url"] = cover_url

    @app.get("/book-covers/<filename>")
    def book_cover(filename):
        if not NAME_PATTERN.fullmatch(filename):
            abort(404)
        response = send_from_directory(folder(), filename, mimetype="image/jpeg", max_age=31536000)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
