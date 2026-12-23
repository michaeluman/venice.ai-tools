"""Built-in graphic equalizer curves and a persistent user preset library."""

from __future__ import annotations

import json

from PySide6.QtCore import QSettings

from modules.audio_post_processing import TrackSettings


# Moderate starting points, in the frequency order of TrackSettings.graphic_eq.
BUILTIN_EQ_PRESETS = {
    "Flat": TrackSettings().graphic_eq,
    "Vocals": (-6, -4, -2, -1, 0, 1, 3, 2, 1, 0),
    "Drums": (0, 3, 2, -1, -2, 0, 2, 3, 2, 0),
    "Bass": (0, 4, 3, 1, 0, -1, 1, 0, -1, -2),
    "Guitar": (-4, -3, -1, 1, 1, 2, 3, 1, 0, -1),
    "Piano": (-2, 0, 1, 1, 0, 1, 2, 1, 1, 0),
    "Spoken Voice": (-6, -5, -3, -1, 0, 1, 3, 2, 0, -1),
    "Full Mix": (1, 2, 1, -1, -1, 0, 1, 2, 1, 1),
}

_PRESET_GROUP = "graphic_eq_presets"


class EQPresetLibrary:
    """Store named ten-band curves in application-wide Qt user preferences."""

    def __init__(self, settings=None):
        self.settings = settings if settings is not None else QSettings("VeniceAI", "AudioPostProcessing")

    @staticmethod
    def _custom_name(name):
        if not isinstance(name, str) or not name.strip() or not name.strip().isprintable():
            raise ValueError("Enter a non-empty preset name.")
        name = name.strip()
        if name.casefold() in {preset.casefold() for preset in BUILTIN_EQ_PRESETS}:
            raise ValueError("Choose a name different from the built-in presets.")
        return name

    @staticmethod
    def _key(name):
        # Encoding avoids QSettings path separators and makes collisions case-insensitive.
        return f"{_PRESET_GROUP}/{name.casefold().encode('utf-8').hex()}"

    def _sync(self):
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            raise OSError("Could not access the custom EQ preset preferences.")

    def custom_presets(self):
        """Return saved custom names and validated immutable gain tuples."""
        self._sync()
        presets = {}
        prefix = f"{_PRESET_GROUP}/"
        for key in self.settings.allKeys():
            if not key.startswith(prefix):
                continue
            try:
                payload = json.loads(self.settings.value(key, "", type=str))
                name = self._custom_name(payload["name"])
                if key != self._key(name):
                    continue
                presets[name] = TrackSettings(graphic_eq=payload["gains"]).graphic_eq
            except (KeyError, TypeError, ValueError):
                # Leave damaged entries in the store and keep valid presets usable.
                continue
        return dict(sorted(presets.items(), key=lambda item: item[0].casefold()))

    def save(self, name, gains, *, overwrite=False):
        """Save a custom curve, requiring explicit overwrite of an existing name."""
        name = self._custom_name(name)
        gains = TrackSettings(graphic_eq=gains).graphic_eq
        self._sync()
        key = self._key(name)
        if self.settings.contains(key) and not overwrite:
            raise ValueError(f"A custom preset named {name!r} already exists.")
        self.settings.setValue(key, json.dumps({"name": name, "gains": gains}, ensure_ascii=False))
        self._sync()
        return name

    def delete(self, name):
        """Remove a custom preset without changing any project track settings."""
        name = self._custom_name(name)
        self._sync()
        key = self._key(name)
        if not self.settings.contains(key):
            raise ValueError(f"Custom preset {name!r} no longer exists.")
        self.settings.remove(key)
        self._sync()
