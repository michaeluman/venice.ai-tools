"""Character turnaround generation and project-library discovery for the desktop editor."""

import json
from pathlib import Path

from modules.image_edit import edit_image
from modules.music_video import ProjectPaths
from modules.slideshow_project import generate_text_image
from modules.video_project import project_document_root


VIEWS = {
    "Front": "image_path",
    "Side": "side_image_path",
    "Back": "back_image_path",
}
VIEW_DIRECTIONS = {
    "Front": "straight-on front view, face and torso facing the camera",
    "Side": "strict 90-degree side profile, the entire body facing left",
    "Back": "straight-on rear view, the entire body facing away from the camera",
}


def character_project_paths(project_file):
    """Resolve a video, slideshow or Suno project document to its character-library root."""
    file = Path(project_file).expanduser().resolve(strict=True)
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Choose an existing Venice or Suno project JSON file.")
    if isinstance(data.get("scenes"), list) and ("project_name" in data or "video_model" in data):
        return ProjectPaths(project_document_root(file, data))
    if data.get("project_type") in ("venice-slideshow", "suno-music"):
        return ProjectPaths(file.parent)
    raise ValueError("Choose an existing video, slideshow or Suno music project JSON file.")


def view_prompt(character, view, *, use_reference=None):
    """Combine identity, angle and optional reference-image continuity instructions."""
    if view not in VIEWS:
        raise ValueError(f"Choose one of the character views: {', '.join(VIEWS)}.")
    identity = "\n".join(part for part in (character.name, character.description, character.generation_prompt) if part)
    if use_reference is None:
        use_reference = view != "Front"
    reference = ("Match the supplied reference image exactly in identity, clothing, colors, proportions, "
                 "art style and lighting. Change the camera-facing direction as requested. " if use_reference else "")
    identity_prompt = f"Character design:\n{identity}\n\n" if identity else ""
    return (f"{identity_prompt}"
            f"Create one full-body character reference image: {VIEW_DIRECTIONS[view]}. "
            f"{reference}Show the entire character from head to feet, in a neutral standing pose, "
            "centered at the same scale on a plain neutral background. "
            "Show exactly one character and one view, without text, labels or watermarks.")


def generation_settings(model, aspect_ratio):
    """Choose model-aware text-image sizing and validate the requested framing."""
    constraints = model.constraints
    ratios = constraints.get("aspectRatios") or constraints.get("aspect_ratios") or ()
    if ratios and aspect_ratio not in ratios:
        raise ValueError(f"{model.model_id} does not support {aspect_ratio}. Choose a supported aspect ratio.")
    resolutions = constraints.get("resolutions") or model.pricing.get("resolutions") or model.pricing.get("quality") or ()
    resolution = constraints.get("defaultResolution") or next(iter(resolutions), "1K")
    return {"image_sizing": "auto", "image_resolution": resolution, "aspect_ratio": aspect_ratio}


def _edit_character_view(reference, prompt, edit_model, api_key, aspect_ratio):
    ratio = aspect_ratio if aspect_ratio in edit_model.aspect_ratios else None
    return edit_image(reference, prompt, model=edit_model, api_key=api_key, aspect_ratio=ratio)


def generate_character_view(character, view, reference, edit_model, api_key, *, aspect_ratio="9:16"):
    """Generate one front, side or back view from a decoded reference image or image path.

    Character identity text is optional. The request includes the required viewing
    direction and instructions to preserve the supplied reference's appearance.
    Return the generated EditImage without modifying the character definition.
    """
    if not api_key:
        raise ValueError("Enter VENICE_API_KEY to generate character views.")
    prompt = view_prompt(character, view, use_reference=True)
    return _edit_character_view(reference, prompt, edit_model, api_key, aspect_ratio)


def generate_character_views(character, text_model, edit_model, api_key, *, aspect_ratio="9:16",
                             existing=None, on_view=None):
    """Generate a front, side and back view, using the same front reference for both edits.

    Existing decoded images can be supplied to complete an incomplete turnaround.
    A supplied front reference allows completion without identity text or a text model.
    The optional on_view(view, image) callback receives each newly completed view,
    allowing the caller to retain successful results even if a later request fails.
    Return a dictionary of the three view names and their decoded EditImage values.
    """
    images = {view: image for view, image in (existing or {}).items() if view in VIEWS}
    if "Front" not in images and (not character.name.strip() or not (
            character.description.strip() or character.generation_prompt.strip())):
        raise ValueError("Enter a character name and a description or generation prompt.")
    if not api_key:
        raise ValueError("Enter VENICE_API_KEY to generate character views.")
    settings = generation_settings(text_model, aspect_ratio) if "Front" not in images else None
    prompts = {view: view_prompt(character, view) for view in VIEWS}
    for view in ("Side", "Back"):
        if view not in images and (not edit_model.model_id or len(prompts[view]) > edit_model.prompt_limit):
            raise ValueError(f"Choose a view editing model and keep the {view.lower()} prompt within its limit.")
    for view in VIEWS:
        if view in images:
            continue
        if view == "Front":
            image = generate_text_image(settings, prompts[view], text_model, api_key)
        else:
            image = _edit_character_view(images["Front"], prompts[view], edit_model, api_key, aspect_ratio)
        images[view] = image
        if on_view:
            on_view(view, image)
    return images
