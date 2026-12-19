"""Turn a song idea into Suno-ready lyrics and a style prompt using Venice AI."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import requests

from modules.suno_music_project import LYRICS_LIMIT, STYLE_LIMIT
from modules.tts import API_BASE_URL, get_venice_api_key


@dataclass(frozen=True)
class SongwritingModel:
    """An available Venice text model and its structured output capability."""

    id: str
    label: str
    supports_schema: bool = False


def _headers(api_key):
    key = get_venice_api_key(api_key)
    if not key:
        raise ValueError("Set VENICE_API_KEY or enter your Venice API key.")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


def _check_response(response):
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        detail = response.text
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            detail = data.get("error") or data.get("message") or detail
        raise RuntimeError(f"Venice returned HTTP {response.status_code}: {str(detail)[:1500]}") from exc


def fetch_songwriting_models(api_key):
    """Retrieve the live Venice text model catalog and prefer its default model."""
    response = requests.get(f"{API_BASE_URL}/models", headers=_headers(api_key),
                            params={"type": "text"}, timeout=30)
    _check_response(response)
    models = response.json()["data"]
    if isinstance(models, dict):
        models = models.values()
    options = []
    for model in models:
        if model.get("type", "text") != "text" or not model.get("id"):
            continue
        spec = model.get("model_spec") or {}
        if spec.get("offline"):
            continue
        model_id = model["id"]
        name = spec.get("name") or model_id
        label = model_id if name == model_id else f"{name} ({model_id})"
        option = SongwritingModel(model_id, label, bool((spec.get("capabilities") or {}).get("supportsResponseSchema")))
        options.append(("default" not in (spec.get("traits") or []), option))
    if not options:
        raise RuntimeError("Venice returned no available text models.")
    return [option for _, option in sorted(options, key=lambda item: (item[0], item[1].label.casefold()))]


def parse_songwriting(content, instrumental=False):
    """Validate both generated text fields before they replace any project content."""
    if not isinstance(content, str):
        raise ValueError("Venice returned no song text. Try generating again.")
    content = re.sub(r"^\s*<think>.*?</think>\s*", "", content, flags=re.DOTALL).strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        content = fenced.group(1)
    try:
        result = json.loads(content)
    except ValueError as exc:
        raise ValueError("Venice returned invalid song JSON. Try again or choose another text model.") from exc
    if not isinstance(result, dict):
        raise ValueError("Venice returned an invalid song draft.")
    fields = {}
    for key, label, limit in (("lyrics", "Lyrics", LYRICS_LIMIT), ("style", "Music style", STYLE_LIMIT)):
        value = result.get(key)
        if not isinstance(value, str) or (not value.strip() and (key != "lyrics" or not instrumental)):
            raise ValueError(f"Venice did not generate {label.lower()}. Try again.")
        value = value.strip()
        if len(value) > limit:
            raise ValueError(f"Generated {label.lower()} exceeds Suno's {limit:,}-character limit. Try again.")
        fields[key] = value
    if instrumental:
        fields["lyrics"] = ""
    return fields


def generate_songwriting(api_key, model, draft):
    """Generate lyrics and music style in a single request using the chosen model."""
    prompt = draft.get("description", "").strip()
    if not prompt:
        raise ValueError("Enter a song prompt first.")
    instrumental = bool(draft.get("instrumental"))
    instructions = (
        "You are a songwriter preparing a custom song for Suno. Follow the user's song idea. "
        "Write original, singable lyrics with line breaks and section tags such as [Verse], [Chorus], and [Bridge]. "
        f"Keep lyrics within {LYRICS_LIMIT} characters. Write a separate music style prompt within "
        f"{STYLE_LIMIT} characters describing genre, mood, tempo, instrumentation, arrangement, production, "
        "and vocal style as appropriate. Return one JSON object with two string fields: lyrics and style. "
        "Use no explanatory text outside the JSON object."
    )
    if instrumental:
        instructions += " This is an instrumental song. Return an empty lyrics string and specify an instrumental arrangement."
    if draft.get("title"):
        prompt += f"\n\nSong title: {draft['title']}"
    if draft.get("duration"):
        prompt += f"\nTarget duration: {draft['duration']} seconds"
    payload = {
        "model": model.id,
        "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": prompt}],
        "max_completion_tokens": 8192,
        "venice_parameters": {"include_venice_system_prompt": False, "strip_thinking_response": True},
    }
    if model.supports_schema:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "song_draft",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"lyrics": {"type": "string"}, "style": {"type": "string"}},
                    "required": ["lyrics", "style"],
                    "additionalProperties": False,
                },
            },
        }
    response = requests.post(f"{API_BASE_URL}/chat/completions", headers=_headers(api_key),
                             json=payload, timeout=(15, 180))
    _check_response(response)
    choice = response.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("Venice ran out of response tokens. Try a shorter song prompt or another model.")
    return parse_songwriting(choice["message"].get("content"), instrumental)
