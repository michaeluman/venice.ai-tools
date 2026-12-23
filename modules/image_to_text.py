"""Describe local images with Venice vision models and estimate request costs."""

import argparse
import base64
from dataclasses import dataclass
import math
from pathlib import Path
import sys

import requests

from modules.image_edit import EditImage, MAX_IMAGE_BYTES
from modules.tts import API_BASE_URL, get_venice_api_key
from modules.venice_pricing import model_pricing, usd_amount


DEFAULT_MODEL = "venice-uncensored-1-2"
DEFAULT_MODEL_NAME = "Venice Uncensored 1.2"
DEFAULT_PROMPT = (
    "Describe this image in plain text. Include the main subjects, setting, "
    "composition, lighting, and any clearly readable text. Stick to what is visible."
)
DEFAULT_MAX_TOKENS = 1024
IMAGE_MIME_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


class ImageToTextError(RuntimeError):
    """Report a failed Venice model lookup or image-to-text request."""


@dataclass(frozen=True)
class VisionModel:
    """A vision chat model and its USD prices per million tokens, when published."""

    model_id: str
    name: str
    input_price: float | None = None
    output_price: float | None = None


@dataclass(frozen=True)
class ImageDescription:
    """Text returned by Venice, its completion status, and any reported charges."""

    text: str
    truncated: bool
    billed_usd: float | None = None
    billed_diem: float | None = None

    def billing_summary(self):
        """Format the charge in the currencies reported by Venice."""
        charges = []
        if self.billed_usd is not None and (self.billed_usd or not self.billed_diem):
            charges.append(f"${self.billed_usd:.6f} USD")
        if self.billed_diem:
            charges.append(f"{self.billed_diem:.6f} DIEM")
        if self.billed_diem == 0 and self.billed_usd is None:
            charges.append("0 DIEM")
        return f"Venice reported: {' + '.join(charges)}" if charges else ""


def _get_key(api_key):
    key = (get_venice_api_key(api_key) or "").strip()
    if not key:
        raise ImageToTextError("Set VENICE_API_KEY or enter your Venice API key.")
    return key


def _request_json(method, endpoint, key, timeout, **kwargs):
    try:
        response = method(
            f"{API_BASE_URL}/{endpoint}", headers={"Authorization": f"Bearer {key}"},
            timeout=timeout, allow_redirects=False, **kwargs,
        )
    except requests.RequestException as exc:
        raise ImageToTextError(f"Could not reach Venice: {exc}") from exc
    if not 200 <= response.status_code < 300:
        try:
            error = response.json().get("error")
        except (ValueError, AttributeError):
            error = None
        detail = f" — {error.replace(key, '[redacted]')[:350]}" if isinstance(error, str) else ""
        raise ImageToTextError(f"Venice returned HTTP {response.status_code}{detail}")
    try:
        data = response.json()
    except ValueError as exc:
        raise ImageToTextError("Venice returned invalid JSON.") from exc
    if not isinstance(data, dict):
        raise ImageToTextError("Venice returned an unexpected response.")
    return data


def _amount(value):
    amount = usd_amount(value)
    return amount if amount is not None and math.isfinite(amount) and amount >= 0 else None


def fetch_vision_models(*, api_key=None):
    """Return online Venice text models whose metadata advertises image input."""
    data = _request_json(requests.get, "models", _get_key(api_key), (10, 20),
                         params={"type": "text"}).get("data")
    if isinstance(data, dict):
        data = list(data.values())
    if not isinstance(data, list):
        raise ImageToTextError("Venice returned an invalid model list.")
    models = {}
    for item in data:
        if not isinstance(item, dict) or item.get("type", "text") != "text":
            continue
        model_id = item.get("id")
        spec = item.get("model_spec") or {}
        capabilities = spec.get("capabilities") or {}
        if not isinstance(model_id, str) or not model_id or spec.get("offline"):
            continue
        if capabilities.get("supportsVision") is not True:
            continue
        pricing = model_pricing(item)
        if not isinstance(pricing, dict):
            pricing = {}
        models[model_id] = VisionModel(
            model_id, spec.get("name") or model_id,
            _amount(pricing.get("input")), _amount(pricing.get("output")),
        )
    return sorted(models.values(), key=lambda model: model.name.casefold())


def load_image(path):
    """Load a local PNG, JPEG, or WebP image up to 25 MB into an EditImage."""
    with Path(path).open("rb") as source:
        data = source.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Choose an image no larger than 25 MB.")
    return EditImage.from_bytes(data)


def estimate_cost(model, image, prompt=DEFAULT_PROMPT, *, max_tokens=DEFAULT_MAX_TOKENS):
    """Return (approximate USD cost, approximate input tokens), or None without prices.

    Estimate text at four UTF-8 bytes per token and vision at one token per
    32×32 pixel patch. Use the full completion limit for the output component.
    Venice's model-specific image preprocessing and tokenization can differ.
    """
    if model.input_price is None or model.output_price is None:
        return None
    prompt_tokens = 6 + math.ceil(len(prompt.strip().encode("utf-8")) / 4)
    image_tokens = math.ceil(image.width / 32) * math.ceil(image.height / 32)
    input_tokens = prompt_tokens + image_tokens
    cost = (input_tokens * model.input_price + max_tokens * model.output_price) / 1_000_000
    return cost, input_tokens


def format_estimate(estimate, max_tokens):
    """Format the estimate for display, including its main assumptions."""
    if estimate is None:
        return "Estimated cost unavailable. Venice pricing is missing for this model."
    cost, input_tokens = estimate
    return (
        f"Estimated cost ≈ ${cost:.6f} USD "
        f"(~{input_tokens:,} input tokens, {max_tokens:,} completion token limit)"
    )


def describe_image(image, prompt=DEFAULT_PROMPT, *, model=DEFAULT_MODEL, api_key=None,
                   max_tokens=DEFAULT_MAX_TOKENS):
    """Send one EditImage to a Venice chat model and return an ImageDescription."""
    prompt = prompt.strip()
    model = model.strip()
    if not model or not prompt:
        raise ValueError("Choose a model and enter an instruction.")
    if max_tokens < 1:
        raise ValueError("The completion token limit must be positive.")
    mime_type = IMAGE_MIME_TYPES.get(image.format)
    if not mime_type or len(image.data) > MAX_IMAGE_BYTES:
        raise ValueError("Choose a PNG, JPEG, or WebP image no larger than 25 MB.")
    key = _get_key(api_key)
    encoded_image = base64.b64encode(image.data).decode("ascii")
    data = _request_json(
        requests.post, "chat/completions", key, (10, 120),
        json={
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{encoded_image}"}},
                ],
            }],
            "max_completion_tokens": max_tokens,
            "venice_parameters": {"enable_web_search": "off", "strip_thinking_response": True},
        },
    )
    try:
        choice = data["choices"][0]
        content = choice["message"]["content"]
    except (IndexError, KeyError, TypeError) as exc:
        raise ImageToTextError("Venice returned no image description.") from exc
    truncated = choice.get("finish_reason") == "length"
    if not isinstance(content, str) or not content.strip():
        if truncated:
            raise ImageToTextError("The completion limit was reached before Venice returned text. Increase Max tokens.")
        raise ImageToTextError("Venice returned an empty image description.")
    billing = data.get("cost")
    if not isinstance(billing, dict):
        billing = {}
    return ImageDescription(content.strip(), truncated, _amount(billing.get("usd")), _amount(billing.get("diem")))


def main(argv=None):
    """Run model discovery, a cost-only estimate, or an image-to-text request."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", type=Path, help="local PNG, JPEG, or WebP")
    parser.add_argument("--list-models", action="store_true", help="show the available vision models and their rates")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Venice model ID (default: {DEFAULT_MODEL})")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="instruction or question about the image")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                        help=f"completion token limit (default: {DEFAULT_MAX_TOKENS})")
    parser.add_argument("--estimate-only", action="store_true", help="show the estimated cost without uploading the image")
    args = parser.parse_args(argv)
    if not args.list_models and args.image is None:
        parser.error("provide an image or use --list-models")
    if args.max_tokens < 1 or not args.prompt.strip() or not args.model.strip():
        parser.error("provide a model, a non-empty prompt, and a positive token limit")
    try:
        image = None if args.list_models else load_image(args.image)
        key = _get_key(None)
        try:
            models = fetch_vision_models(api_key=key)
        except ImageToTextError as exc:
            if args.list_models or args.estimate_only:
                raise
            print(f"Could not load model pricing: {exc}", file=sys.stderr)
            models = []
        if args.list_models:
            for model in models:
                rates = "pricing unavailable"
                if model.input_price is not None and model.output_price is not None:
                    rates = f"${model.input_price:g} input / ${model.output_price:g} output per 1M tokens"
                print(f"{model.model_id}\t{model.name}\t{rates}")
            return 0
        model_id = args.model.strip()
        model = next((model for model in models if model.model_id == model_id), VisionModel(model_id, model_id))
        estimate = estimate_cost(model, image, args.prompt, max_tokens=args.max_tokens)
        print(format_estimate(estimate, args.max_tokens), file=sys.stdout if args.estimate_only else sys.stderr)
        if args.estimate_only:
            return 0 if estimate is not None else 1
        result = describe_image(image, args.prompt, model=model_id, api_key=key, max_tokens=args.max_tokens)
        if result.truncated:
            print("Venice reached the completion token limit. The returned text may be incomplete.", file=sys.stderr)
        if billing := result.billing_summary():
            print(billing, file=sys.stderr)
        print(result.text)
        return 0
    except (ImageToTextError, OSError, ValueError) as exc:
        print(f"Image to text: {exc}", file=sys.stderr)
        return 1
