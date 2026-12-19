"""Venice image-editing API, revision history, and command-line interface."""

import argparse
import base64
import io
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import requests
from PIL import Image, ImageOps, UnidentifiedImageError

from modules.tts import get_venice_api_key
from modules.venice_pricing import model_pricing, usd_amount


API_BASE_URL = "https://api.venice.ai/api/v1"
DEFAULT_MODEL = "firered-image-edit"
HTTP_TIMEOUT = (30, 240)
MAX_IMAGE_BYTES = 25_000_000
MIN_IMAGE_PIXELS = 16_384
MAX_IMAGE_PIXELS = 33_177_600
MAX_PROMPT_LENGTH = 32_768
IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


class ImageEditError(RuntimeError):
    """Raised when a Venice image-editing request fails."""


@dataclass(frozen=True)
class EditModel:
    """An image-editing model with the constraints and prices Venice advertises."""

    model_id: str
    name: str
    pricing: dict = field(default_factory=dict)
    constraints: dict = field(default_factory=dict)
    privacy: str = ""

    @property
    def resolutions(self):
        """Return the supported output resolution tiers."""
        return tuple(self.constraints.get("resolutions") or ())

    @property
    def aspect_ratios(self):
        """Return selectable aspect ratios for a single-image edit."""
        if self.constraints.get("singleImageAspectRatio") is False:
            return ()
        return tuple(self.constraints.get("aspectRatios") or ())

    @property
    def prompt_limit(self):
        """Return the maximum edit prompt length."""
        return self.constraints.get("promptCharacterLimit") or MAX_PROMPT_LENGTH

    def base_price(self, resolution=None):
        """Return the base USD edit price before optional input or enhancement charges."""
        resolution = resolution or self.constraints.get("defaultResolution")
        if resolution:
            quality = self.constraints.get("defaultQuality")
            if quality:
                tiers = self.pricing.get("quality", {}).get(resolution, {})
                amount = usd_amount(tiers.get(quality))
                if amount is not None:
                    return amount
            amount = usd_amount(self.pricing.get("resolutions", {}).get(resolution))
            if amount is not None:
                return amount
        return usd_amount(self.pricing.get("inpaint"))


def _headers(api_key):
    key = get_venice_api_key(api_key)
    if not key:
        raise ImageEditError("Set VENICE_API_KEY or enter your Venice API key.")
    return {"Authorization": f"Bearer {key}"}


def _check_response(response):
    if not response.ok:
        raise ImageEditError(f"Venice returned HTTP {response.status_code}: {response.text[:1500]}")


def fetch_edit_models(*, api_key=None, api_base_url=API_BASE_URL, timeout=HTTP_TIMEOUT):
    """Fetch current image-to-image models, including their prices and constraints."""
    try:
        response = requests.get(
            f"{api_base_url.rstrip('/')}/models",
            headers=_headers(api_key),
            params={"type": "inpaint"},
            timeout=timeout,
        )
        _check_response(response)
        data = response.json()["data"]
        if isinstance(data, dict):
            data = data.values()
        models = []
        for item in data:
            if not item.get("id") or item.get("type", "inpaint") != "inpaint":
                continue
            spec = item.get("model_spec") or {}
            models.append(EditModel(
                item["id"], spec.get("name") or item["id"],
                model_pricing(item) or {}, spec.get("constraints") or {},
                spec.get("privacy") or "",
            ))
    except (requests.RequestException, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ImageEditError(f"Unable to load Venice editing models: {exc}") from exc
    if not models:
        raise ImageEditError("Venice returned no image-editing models.")
    return sorted(models, key=lambda model: model.name.casefold())


@dataclass(frozen=True)
class EditImage:
    """A validated, immutable image snapshot suitable for editing and exporting."""

    data: bytes
    format: str
    width: int
    height: int

    @classmethod
    def from_bytes(cls, data):
        """Decode image metadata and verify that the complete image is readable."""
        data = bytes(data)
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in IMAGE_FORMATS.values():
                    raise ValueError("Choose a PNG, JPEG, or WebP image.")
                image.load()
                return cls(data, image.format, *image.size)
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise ValueError(f"Cannot decode image: {exc}") from exc

    @classmethod
    def from_file(cls, path):
        """Read an image into memory so revisions survive changes to its source file."""
        return cls.from_bytes(Path(path).read_bytes())

    def validate_input(self):
        """Check Venice's documented per-image upload and pixel limits."""
        if len(self.data) >= MAX_IMAGE_BYTES:
            raise ValueError("The source image must be smaller than 25 MB.")
        if not MIN_IMAGE_PIXELS <= self.width * self.height <= MAX_IMAGE_PIXELS:
            raise ValueError(f"The source image must contain {MIN_IMAGE_PIXELS:,} to {MAX_IMAGE_PIXELS:,} pixels.")

    def save(self, path):
        """Export using the filename's image format and atomically replace the destination."""
        path = Path(path)
        output_format = IMAGE_FORMATS.get(path.suffix.lower())
        if not output_format:
            raise ValueError("The output filename must end in .png, .jpg, .jpeg, or .webp.")
        data = self.data
        if output_format != self.format:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                if output_format == "JPEG":
                    rgba = image.convert("RGBA")
                    image = Image.new("RGB", rgba.size, "white")
                    image.paste(rgba, mask=rgba.getchannel("A"))
                elif image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")
                output = io.BytesIO()
                image.save(output, format=output_format)
                data = output.getvalue()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
                temp_path = Path(temporary.name)
                temporary.write(data)
            os.replace(temp_path, path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return path


def edit_image(
    source, prompt, *, model=DEFAULT_MODEL, api_key=None, resolution=None,
    aspect_ratio=None, enhance_prompt=False, safe_mode=None,
    api_base_url=API_BASE_URL, timeout=HTTP_TIMEOUT,
):
    """Apply one prompt to an EditImage (or image path) and return the edited image.

    Use an EditModel for model-specific validation, or supply its model ID.
    Each request returns a PNG, which can be fed directly into the next edit.
    """
    if not isinstance(source, EditImage):
        source = EditImage.from_file(source)
    source.validate_input()
    option = model if isinstance(model, EditModel) else EditModel(model, model)
    prompt = prompt.strip()
    if not prompt or len(prompt) > option.prompt_limit:
        raise ValueError(f"Enter an edit prompt of 1 to {option.prompt_limit:,} characters.")
    if not option.model_id:
        raise ValueError("Choose an image-editing model.")
    if resolution and option.resolutions and resolution not in option.resolutions:
        raise ValueError(f"Unsupported resolution: {resolution}")
    if aspect_ratio and option.aspect_ratios and aspect_ratio not in option.aspect_ratios:
        raise ValueError(f"Unsupported aspect ratio: {aspect_ratio}")

    payload = {
        "model": option.model_id,
        "prompt": prompt,
        "image": base64.b64encode(source.data).decode("ascii"),
        "output_format": "png",
    }
    if resolution:
        payload["resolution"] = resolution
    if aspect_ratio:
        payload["aspect_ratio"] = aspect_ratio
    if enhance_prompt:
        payload["enhance_prompt"] = True
    if safe_mode is not None:
        payload["safe_mode"] = safe_mode

    try:
        response = requests.post(
            f"{api_base_url.rstrip('/')}/image/edit",
            headers={**_headers(api_key), "Accept": "image/png"},
            json=payload,
            timeout=timeout,
        )
        _check_response(response)
        return EditImage.from_bytes(response.content)
    except (requests.RequestException, ValueError) as exc:
        raise ImageEditError(f"Venice image edit failed: {exc}") from exc


@dataclass(frozen=True)
class EditRevision:
    """An original image or one successful edit and its source revision."""

    image: EditImage
    parent: int | None = None
    prompt: str = ""
    model: str = ""


class EditSession:
    """Keep the original and every successful edit, including alternate revisions."""

    def __init__(self, original):
        self.revisions = [EditRevision(original)]
        self.current_index = 0
        self._redo = []

    @property
    def current(self):
        """Return the selected revision, which supplies the input to the next edit."""
        return self.revisions[self.current_index]

    @property
    def can_redo(self):
        """Return whether a previously undone revision can be restored."""
        return bool(self._redo)

    def add(self, image, prompt, model):
        """Append a successful edit of the current revision and select it."""
        self.revisions.append(EditRevision(image, self.current_index, prompt, model))
        self.select(len(self.revisions) - 1)

    def select(self, index):
        """Select any revision as the base for subsequent edits."""
        if not 0 <= index < len(self.revisions):
            raise IndexError("Invalid image revision.")
        self.current_index = index
        self._redo.clear()

    def undo(self):
        """Return to the current revision's parent, enabling redo."""
        if self.current.parent is not None:
            self._redo.append(self.current_index)
            self.current_index = self.current.parent

    def redo(self):
        """Restore the most recently undone revision."""
        if self._redo:
            self.current_index = self._redo.pop()


def main(argv=None):
    """Run model discovery or one or more sequential edits from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-models", action="store_true", help="List current edit models and base prices.")
    parser.add_argument("--input", type=Path, help="Source PNG, JPEG, or WebP file.")
    parser.add_argument("--output", type=Path, help="Destination PNG, JPEG, or WebP file.")
    parser.add_argument("--prompt", action="append", help="Edit instruction; repeat for sequential edits.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Editing model ID (default: {DEFAULT_MODEL}).")
    parser.add_argument("--resolution", help="Model-supported output resolution tier, e.g. 2K.")
    parser.add_argument("--aspect-ratio", help="Model-supported aspect ratio, e.g. 16:9 or auto.")
    parser.add_argument("--enhance-prompt", action="store_true", help="Use Venice's paid prompt enhancement.")
    parser.add_argument("--safe-mode", action=argparse.BooleanOptionalAction, default=None,
                        help="Override the API key's safe-mode setting.")
    args = parser.parse_args(argv)
    if not args.list_models and not (args.input and args.output and args.prompt):
        parser.error("Provide --input, --output and --prompt, or use --list-models.")
    try:
        if args.list_models:
            for model in fetch_edit_models():
                price = model.base_price()
                price_text = f"${price:.4g}" if price is not None else "price unavailable"
                print(f"{model.model_id}\t{model.name}\t{price_text}\t{model.privacy}")
            return 0
        if args.input.resolve() == args.output.resolve():
            raise ValueError("Choose an output filename different from the original image.")
        if args.output.suffix.lower() not in IMAGE_FORMATS:
            raise ValueError("Choose a PNG, JPEG, or WebP output filename.")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.output.is_dir():
            raise ValueError("The output must be an image file, not a directory.")
        image = EditImage.from_file(args.input)
        for number, prompt in enumerate(args.prompt, start=1):
            image = edit_image(
                image, prompt, model=args.model, resolution=args.resolution,
                aspect_ratio=args.aspect_ratio, enhance_prompt=args.enhance_prompt,
                safe_mode=args.safe_mode,
            )
            image.save(args.output)
            print(f"Edit {number} saved to {args.output}", flush=True)
    except (OSError, ValueError, ImageEditError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
