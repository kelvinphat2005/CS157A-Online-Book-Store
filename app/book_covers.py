#validate cover uploads and serve image bytes from mysql
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from flask import Response, abort, current_app, request, url_for

from .db import get_db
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


#locate uploads from the older file-based cover system
def folder():
    return Path(current_app.config["BOOK_COVER_FOLDER"])


#check the actual image content before resizing and storing a cover
def prepare(file):
    if not file or not file.filename:
        return None
    extension = file.filename.rsplit(".", 1)[-1].lower()
    if extension not in {"jpg", "jpeg", "png", "webp"}:
        raise CoverError("Choose a JPG, PNG, or WebP image.")
    #read one byte past the limit so oversized uploads are rejected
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
        #reopen verified image data before normalizing orientation and transparency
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
            #save a new jpeg without the original metadata
            normalized.save(output, format="JPEG", quality=88, optimize=True)
    except CoverError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise CoverError("That file could not be read as a valid JPG, PNG, or WebP image.") from None
    return CoverUpload(uuid4().hex + ".jpg", output.getvalue())


#reject missing oversized or corrupt jpeg data before export
def validate_stored(data):
    if not data or len(data) > MAX_BYTES:
        raise CoverError("The stored cover is empty or exceeds the 5 MB limit.")
    try:
        with Image.open(BytesIO(data), formats=["JPEG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise CoverError("The stored cover exceeds the pixel limit.")
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise CoverError("A stored cover is not a valid JPEG image.") from None


def legacy_image(filename):
    """Read a cover saved by the older file-based version during an upgrade."""
    if not NAME_PATTERN.fullmatch(filename):
        return None
    try:
        with (folder() / filename).open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError:
        raise CoverError("A legacy cover could not be read. Check BOOK_COVER_FOLDER and its permissions.") from None
    validate_stored(data)
    return data


#build a cover url only when valid stored image data is available
def cover_url(filename, has_cover=False):
    if has_cover and filename and NAME_PATTERN.fullmatch(filename):
        return url_for("book_cover", filename=filename)
    return None


#register cover urls and the route that reads image bytes from mysql
def init_app(app):
    #this location is read only when importing covers from the older version
    app.config["BOOK_COVER_FOLDER"] = app.config.get("BOOK_COVER_FOLDER") or str(Path(app.instance_path) / "book-covers")
    app.jinja_env.globals["book_cover_url"] = cover_url

    #load one stored cover and attach caching and content-type headers
    @app.get("/book-covers/<filename>")
    def book_cover(filename):
        if not NAME_PATTERN.fullmatch(filename):
            abort(404)
        cursor = get_db().cursor(dictionary=True)
        try:
            cursor.execute("SELECT cover_data FROM Books WHERE cover_filename = %s AND LENGTH(cover_data) > 0 LIMIT 1", (filename,))
            book = cursor.fetchone()
        finally:
            cursor.close()
        if not book:
            abort(404)
        response = Response(bytes(book["cover_data"]), mimetype="image/jpeg")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        response.set_etag(filename[:-4])
        return response.make_conditional(request)
