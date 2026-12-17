"""Read USD image prices from Venice model metadata."""


def model_pricing(model):
    """Return image generation pricing metadata from a model object."""
    if not isinstance(model, dict):
        return None
    model_spec = model.get("model_spec")
    if isinstance(model_spec, dict) and model_spec.get("pricing"):
        return model_spec["pricing"]
    return model.get("pricing")


def usd_amount(value):
    """Return a USD float from Venice pricing metadata."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().lstrip("$"))
        except ValueError:
            return None
    if isinstance(value, dict):
        for key in ("usd", "USD", "amount", "price", "cost"):
            amount = usd_amount(value.get(key))
            if amount is not None:
                return amount
    return None


def image_unit_price(pricing, payload):
    """Return a per-image USD price and label for a generation payload."""
    if not isinstance(pricing, dict):
        return None, "No pricing metadata loaded for this model."

    resolution = str(payload.get("resolution", "")).strip()
    quality = str(payload.get("quality") or "high").strip().lower()

    quality_prices = pricing.get("quality")
    if isinstance(quality_prices, dict):
        if not resolution:
            return None, "Choose a resolution tier to estimate this model."

        resolution_prices = quality_prices.get(resolution)
        if isinstance(resolution_prices, dict):
            amount = usd_amount(resolution_prices.get(quality))
            if amount is not None:
                return amount, f"{resolution} {quality}"

            available = ", ".join(sorted(str(key) for key in resolution_prices))
            return None, f"Quality {quality!r} is not priced. Available: {available}."

        return None, f"Resolution {resolution!r} is not priced for this model."

    resolution_prices = pricing.get("resolutions")
    if isinstance(resolution_prices, dict):
        if not resolution:
            return None, "Choose a resolution tier to estimate this model."

        amount = usd_amount(resolution_prices.get(resolution))
        if amount is not None:
            return amount, resolution
        return None, f"Resolution {resolution!r} is not priced for this model."

    amount = usd_amount(pricing.get("generation"))
    if amount is not None:
        return amount, "per image"

    amount = usd_amount(pricing)
    if amount is not None:
        return amount, "per image"

    return None, "No generation price found in model metadata."
