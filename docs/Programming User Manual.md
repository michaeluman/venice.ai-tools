# Programming User Manual

Venice.ai Tools and Suno Music Project

Programmer reference for the shared Python modules

## Contents

- [1. Development environment](#1-development-environment)
- [2. Application architecture](#2-application-architecture)
- [3. Image editing](#3-image-editing)
- [4. Image editor GUI](#4-image-editor-gui)
- [5. Venice image pricing](#5-venice-image-pricing)
- [6. Text-to-speech](#6-text-to-speech)
- [7. HTML text extraction](#7-html-text-extraction)
- [8. Music-video and subtitle processing](#8-music-video-and-subtitle-processing)
- [9. Video project management](#9-video-project-management)
- [10. Video project wizard](#10-video-project-wizard)
- [11. Still-title preview](#11-still-title-preview)
- [12. Slideshow projects](#12-slideshow-projects)
- [13. Suno authorization and MCP](#13-suno-authorization-and-mcp)
- [14. Suno music projects](#14-suno-music-projects)
- [15. Venice songwriting](#15-venice-songwriting)
- [16. Qt themes](#16-qt-themes)
- [17. Integration, testing and maintenance](#17-integration-testing-and-maintenance)
- [18. Audio post-processing](#18-audio-post-processing)
- [19. Non-linear video editing](#19-non-linear-video-editing)
- [20. Production projects](#20-production-projects)
- [21. Image to Text](#21-image-to-text)

## 1. Development environment

This manual documents the shared `modules` package, its locally implemented functions and classes, their method signatures, return values, relevant side effects and example integrations. The desktop entry points are covered in the architecture overview. The task-specific application code and end-user instructions remain available in their respective source files and manuals.

The repository requires Python 3.10 or later. The examples in this manual run
from a source checkout. For desktop shortcuts and commands on `PATH`, see the
[Linux installer](../README.md#install-for-the-current-linux-user).
Run these development setup commands from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Install FFmpeg and FFprobe for video, subtitles, and audio duration probing. FFmpeg must include the libass subtitles filter for caption rendering. Demucs and faster-whisper support local stem separation and transcription, and their first use may download model weights. PySide6 provides the desktop interfaces. Requests, Pillow, Beautiful Soup and Markdown handle Venice API calls, image data and text extraction. Suno connectivity uses the MCP client, httpx2 and Pydantic.

### Linux installation and packaging

`install.py` provides the per-user installation and upgrade workflow.
`default_destination()` returns a `Path` under the absolute `XDG_DATA_HOME`
directory, or under `~/.local/share` when that variable is unset or relative.
`main()` parses `--destination` and `--gui` and returns a process status.
`install_gui.run_gui(destination)` starts the Tkinter interface with the given
directory pre-filled and returns a process status when the window closes.
Its `InstallerWindow(root, destination)` runs `install.py --destination` in
a background subprocess, forwarding its combined output through a queue to
the Tk event loop. Tkinter is provided by the OS `python3-tk` package on
Ubuntu and Debian.

The `build-deb.py` script stages the application sources, resources, desktop
entries and maintainer scripts and invokes `dpkg-deb` to create the
architecture-independent `venice-ai-tools` package. Use `--version` and
`--output-dir` to control the archive name and destination. APT owns the
application files under `/usr/share/venice-ai-tools` and commands in `/usr/bin`.
The package's `postinst` calls `configure_runtime(destination)` in
`packaging/debian/configure_runtime.py` to install `requirements.txt` in a
versioned private environment under `/var/lib/venice-ai-tools`. The runtime
helper shares the environment creation and atomic release publication logic
with `install.py`. It reuses a compatible environment when the Python ABI and
requirements remain the same and only publishes a new environment after
dependency installation and `pip check` succeed. The system launcher holds a
shared release lock while an application is running. The package's `postrm`
removes the package-managed runtime when the package is uninstalled.
See the [Linux installer user manual](linux-installer-user-manual.md).

Run Python from the repository root so that `modules` is importable. Use the normal Python import statements in this manual, including when developing a separate command-line script.

### Credentials and network operations

Use `VENICE_API_KEY` in the environment for Venice API examples, or supply an explicit key where a function accepts it. Modules that call `get_venice_api_key()` also support a local `.env` or `venice.env` file. Suno uses a separate OAuth authorization flow. Its tokens are stored in the account's private data directory.

```bash
export VENICE_API_KEY="your-api-key"
python venice-ai-image-edit.py --list-models
python -m modules.suno_mcp
```

Model discovery and Suno tool discovery are read-only service calls. Image generation, image descriptions, speech, songwriting and song-generation requests can consume service credits. Examples that invoke generation are identified in the text. Local media examples require the referenced input files. Keep credential files outside source control and generated project documents.

### Common conventions

All desktop windows use [modules.qt_menus](../modules/qt_menus.py) for
standard menu actions. `add_quit_action(window, file_menu=None)` returns a
`QAction` that invokes the window's existing `close()` handler and creates a
File menu when none is supplied. It assigns Qt's `QKeySequence.StandardKey.Quit`
so the shortcut follows the host platform. `add_full_screen_menu(window)`
returns an `F11` action in a View menu that switches the window between normal
and full-screen modes. `add_about_menu(window, name, purpose)`
returns the About action in a Help menu, displays the application's name and
purpose, and credits Michael Uman. Project actions use their native create,
open and save handlers, including their existing validation and unsaved-work
checks.

- Paths are usually strings or `pathlib.Path` values. Functions that use path methods directly require a `Path` object as documented.
- Resource paths stored in modern project documents are relative to the project root when the asset is owned by the project. Global and project-local character references are resolved through their respective libraries. Legacy paths may be absolute or relative to the project document.
- Quantities such as subtitle positions, media durations, delays and slide durations use seconds. The slideshow renderer converts seconds to frame counts at 30 fps.
- Synchronous API and media functions can take considerable time. Call them from a worker thread when integrating with PySide6. Suno MCP requests use `asyncio`.
- Many media functions accept a `threading.Event` as a cancellation flag. Set the flag to request cancellation. The media helpers generally report cancellation through `OperationCancelled`. Suno generation records the paused status in the project.
- Use separate output paths for source and resulting media. Several low-level FFmpeg and TTS functions replace their destination. Creating or saving project documents and importing media have their own collision and publication behavior.

The package initializer, [modules/__init__.py](../modules/__init__.py), identifies the shared helper package and declares no functions or classes. Import from an individual module.

The code also exposes inline documentation through Python's help system.

```bash
python -m pydoc modules.image_edit
python -m pydoc modules.music_video
python -m pydoc modules.suno_music_project
```

The reference below omits inherited library methods and lists locally defined APIs. Constructor signatures are shown alongside the class descriptions, computed properties are labeled as properties, and underscore-prefixed implementation routines are described for maintenance.

## 2. Application architecture

The top-level Python scripts provide user interfaces and coordinate operations. The shared modules expose data models, service clients, file operations, rendering and reusable Qt components. A headless script can import the required data or service module without starting a desktop event loop.

| Application or utility | Entry point | Principal shared dependencies |
| --- | --- | --- |
| Story Writer | [venice-ai-story-writer.py](../venice-ai-story-writer.py) | `tts` for narration. Venice chat and prompt management are implemented in the script. |
| Image Generator | [venice-ai-image.py](../venice-ai-image.py) | `venice_pricing`, `tts` (credentials), `video_project` (character library). |
| Image Editor | [venice-ai-image-edit.py](../venice-ai-image-edit.py) | `image_edit`, `image_edit_gui`. The executable dispatches to the CLI when arguments are supplied. |
| Image to Text | [venice-ai-image-to-text.py](../venice-ai-image-to-text.py) | `image_to_text`, `image_to_text_gui`, `image_to_text_project`, `image_catalog`, `image_catalog_gui`, `image_edit` for image decoding. Arguments select CLI mode. |
| Character Editor | [venice-ai-character-editor.py](../venice-ai-character-editor.py) | `character_editor`, `character_editor_gui`, `video_project`, `slideshow_project`, `image_edit`, `image_edit_gui`, `qt_theme`. |
| Video Generator | [venice-ai-video.py](../venice-ai-video.py) | `music_video` for cancellation and subprocess execution. The script contains the video-model, quote, generation and stitching worker used by the Project Builder. |
| Video Project Builder | [venice-ai-video-project.py](../venice-ai-video-project.py) | `video_project`, `music_video`, `project_wizard`, `title_preview`, `venice_pricing`. The script loads the Video Generator to reuse its video models and generation worker. |
| Music Slideshow | [venice-ai-slideshow-project.py](../venice-ai-slideshow-project.py) | `slideshow_project`, `image_edit`, `music_video`, `video_project`, `project_wizard`, `title_preview`, `tts`, `qt_theme`. |
| Suno Library CLI | [suno-library.py](../suno-library.py) | `suno_mcp`, SQLite, CSV, JSON. |
| Production Project | [venice-ai-production.py](../venice-ai-production.py) | `production_project`, `production_project_gui`, `suno_music_project`, `audio_post_processing`, `video_editor`. |
| Non-linear Video Editor | [venice-ai-nlve.py](../venice-ai-nlve.py) | `video_editor`, `video_editor_preview`, `video_editor_gui`, `music_video`, `qt_theme`, `qt_window`. |
| Suno Music Project | [suno-ai-music-project.py](../suno-ai-music-project.py) | `suno_mcp`, `suno_music_project`, `venice_songwriting`, `tts`, `qt_theme`. |
| Audio Post-Processing | [venice-ai-audio-post-processing.py](../venice-ai-audio-post-processing.py) | `audio_post_processing`, `audio_timeline`, `audio_timeline_gui`, `audio_post_processing_gui`, `music_video`, `qt_theme`. |
| Classic Video Generator | [venice-ai-video-classic.py](../venice-ai-video-classic.py) | Contains its fixed-length video workflow and worker in the script. |
| Text to Speech | [venice-ai-tts.py](../venice-ai-tts.py) | `tts` and `html_text_extractor`. |
| Model Listing Helper | [list-models.py](../list-models.py) | Queries Venice models and prints metadata matching Wan 2.7. |

The diagram shows the principal module relationships.

```mermaid
flowchart TD
    Editor["Image Editor GUI / CLI"] --> Edit["image_edit"]
    ImageText["Image to Text GUI / CLI"] --> Vision["image_to_text"]
    ImageText --> Catalog["image_catalog"]
    Catalog --> Vision
    Vision --> Edit
    Character["Character Editor"] --> Edit
    Character --> Slide
    Character --> Video
    Edit --> Pricing["venice_pricing"]
    Edit --> TTS["tts (credentials and speech)"]
    Slide["Slideshow project"] --> Edit
    Slide --> Video["video_project"]
    Slide --> Media["music_video"]
    Wizard["project_wizard"] --> Video
    Video --> Media
    Preview["title_preview"] --> Media
    Song["suno_music_project"] --> Video
    Song --> MCP["suno_mcp"]
    MCP --> Media
    Writer["venice_songwriting"] --> Song
    Writer --> TTS
```

### Where to begin

| Programming task | Start with |
| --- | --- |
| Edit an image or keep revisions | `EditImage`, `edit_image()`, `EditSession` |
| Generate or manage character views | `generate_character_views()`, `load_characters()`, `load_project_characters()`, `update_character()` |
| Obtain current image pricing | `fetch_edit_models()`, `EditModel.base_price()`, `image_unit_price()` |
| Synthesize narration | `text_to_mp3()`, `text_file_to_mp3()` |
| Create portable media projects | `ProjectPaths`, `new_project_paths()`, `SlideshowProject`, `MusicProject` |
| Align lyrics and generate SRT | `TimedWord`, `align_lyrics_to_words()`, `format_srt()` |
| Plan video or still durations | `plan_scene_durations()`, `plan_slides()`, `timeline_frames()` |
| Render a slideshow | `image_plan()`, `generate_still()`, `render_slideshow()` |
| Generate or resume Suno music | `MusicProject.new_generation()`, `run_generation()` |
| Add a Qt title preview or theme | `StillTitlePreview`, `theme_palette()` |

## 3. Image editing

Source file [modules/image_edit.py](../modules/image_edit.py).

This is the headless API and session implementation for instruction-driven image editing. It discovers model metadata, validates local images, submits edits to Venice, keeps immutable revisions and exports image data. It imports Pillow and Requests without importing Qt.

### Constants and errors

| Name | Meaning |
| --- | --- |
| `API_BASE_URL` | `https://api.venice.ai/api/v1` |
| `DEFAULT_MODEL` | `firered-image-edit` |
| `HTTP_TIMEOUT` | Connect and read timeouts of 30 and 240 seconds. |
| `MAX_IMAGE_BYTES` | 25,000,000 bytes. Uploads must be smaller than this value. |
| `MIN_IMAGE_PIXELS`, `MAX_IMAGE_PIXELS` | 16,384 and 33,177,600 total pixels for input validation. |
| `MAX_PROMPT_LENGTH` | Fallback prompt limit of 32,768 characters. Individual models may impose smaller limits. |
| `IMAGE_FORMATS` | Maps PNG, JPEG and WebP filename extensions to Pillow formats. |
| `ImageEditError` | A `RuntimeError` subclass for Venice request failures, missing credentials and malformed service results. |

### EditModel

`EditModel(model_id, name, pricing={}, constraints={}, privacy="")` is a frozen dataclass. The mapping defaults are independent dictionaries for each instance.

| Attribute or method | Behavior |
| --- | --- |
| `model_id`, `name` | Service model identifier and human-readable name. |
| `pricing`, `constraints` | Raw pricing and capability metadata returned by Venice. |
| `privacy` | Reported privacy tier. |
| `resolutions` (property) | Tuple of advertised resolution tiers, or an empty tuple. |
| `aspect_ratios` (property) | Tuple of single-image aspect ratios. Empty when the model explicitly disables that control. |
| `prompt_limit` (property) | Maximum prompt character count from metadata or fallback. |
| `base_price(resolution=None)` | Returns the base USD edit price as a float, or `None`. Uses the model's default resolution and quality when available, with a fallback to its inpainting price. Optional image-input and enhancement charges are excluded. |

### EditImage

`EditImage(data, format, width, height)` is a frozen dataclass representing an image snapshot. Prefer the factory methods so its metadata is verified.

| Attribute or method | Behavior |
| --- | --- |
| `data`, `format`, `width`, `height` | Encoded bytes, Pillow format name and pixel dimensions. |
| `from_bytes(data)` (class method) | Creates an immutable snapshot of a PNG, JPEG or WebP. Fully decodes the image and raises `ValueError` on invalid or unsupported data. |
| `from_file(path)` (class method) | Reads the file and calls `from_bytes()`. The snapshot retains its bytes when the source file moves or changes. |
| `validate_input()` | Raises `ValueError` when the encoded size or total pixel count falls outside the Venice upload constraints. |
| `save(path)` | Exports to the format indicated by the filename extension, atomically replaces the destination and returns a `Path`. Matching formats preserve the original bytes. Conversion to JPEG places transparency on a white background. |

### EditRevision and EditSession

`EditRevision(image, parent=None, prompt="", model="")` stores the image, parent revision index, edit instruction and model ID. The original revision has no parent.

`EditSession(original)` creates an in-memory history with index 0 referring to the original `EditImage`. The public `revisions` list contains all completed revisions. The `current_index` points to the active revision.

| Method or property | Behavior |
| --- | --- |
| `current` (property) | Returns the active `EditRevision`. |
| `can_redo` (property) | Indicates whether an undone revision can be restored. |
| `add(image, prompt, model)` | Appends a successful revision using the current index as its parent and selects the new revision. Clears redo navigation. |
| `select(index)` | Selects an existing revision and clears redo navigation. Raises `IndexError` for an invalid index. |
| `undo()` | Selects the current revision's immediate parent and records the undone child for redo. |
| `redo()` | Restores the most recently undone revision. |

Editing after undo or selecting an earlier revision creates a new branch. Previous branches remain in the revision list. The session stores images in memory. Save individual versions to retain them across process restarts.

### Functions

| Signature | Behavior |
| --- | --- |
| `fetch_edit_models(*, api_key=None, api_base_url=API_BASE_URL, timeout=HTTP_TIMEOUT)` | Calls `GET /models?type=inpaint`. Returns a list of `EditModel` values sorted by name. |
| `edit_image(source, prompt, *, model=DEFAULT_MODEL, api_key=None, resolution=None, aspect_ratio=None, enhance_prompt=False, safe_mode=None, api_base_url=API_BASE_URL, timeout=HTTP_TIMEOUT)` | Accepts an `EditImage` or a file path and a directional prompt. Validates the upload and known model constraints, sends a base64 JSON request to `POST /image/edit`, requests PNG and returns a decoded `EditImage`. |
| `main(argv=None)` | CLI entry point. Parses arguments, lists models or runs sequential edits. Returns 0 on success or 1 on an operational failure. Invalid arguments use the standard argparse error exit. |

Pass a discovered `EditModel` to `edit_image()` when local model-specific validation is needed. A string model ID is also accepted. Leaving `resolution`, `aspect_ratio` and `safe_mode` unset preserves the service defaults. The edit response is saved only after decoding. Service failures raise `ImageEditError`, while invalid local inputs can raise `ValueError` or `OSError`.

Internal routines `_headers(api_key)` and `_check_response(response)` resolve authentication and translate HTTP failures.

### Example — inspect models

This calls the model catalog without generating an image.

```python
from modules.image_edit import fetch_edit_models

for model in fetch_edit_models():
    print(model.model_id, model.privacy, model.base_price())
    print("  Resolutions:", model.resolutions)
    print("  Aspect ratios:", model.aspect_ratios)
```

### Example — sequential editing through the Python API

The example makes two billable image-edit requests. Supply a local `original.png` that satisfies the upload constraints.

```python
from modules.image_edit import EditImage, EditSession, edit_image

original = EditImage.from_file("original.png")
session = EditSession(original)
model = "firered-image-edit"

for prompt in (
    "Replace the cloudy sky with a warm sunset.",
    "Remove the sign near the road.",
):
    result = edit_image(session.current.image, prompt, model=model)
    session.add(result, prompt, model)
    result.save(f"revision-{session.current_index}.png")

session.undo()
session.current.image.save("previous.png")
session.redo()
session.current.image.save("final.png")
```

### Example — use the command-line interface

```bash
python venice-ai-image-edit.py
python venice-ai-image-edit.py --list-models
python venice-ai-image-edit.py --input original.png --output final.png --model firered-image-edit --prompt "Make the sky orange" --prompt "Remove the trees"
python -m modules.image_edit --help
```

The CLI applies repeated `--prompt` values in order and updates the destination after each successful edit. If a later request fails, the latest saved result remains available. Use `--resolution`, `--aspect-ratio`, `--enhance-prompt`, `--safe-mode` or `--no-safe-mode` as needed. Output format follows the filename extension. See the [Image Editor user manual](venice-ai-image-edit-user-manual.md) for desktop operation.

### Example — offline revision history

```python
# Offline example
from io import BytesIO
from PIL import Image
from modules.image_edit import EditImage, EditSession

def snapshot(color):
    buffer = BytesIO()
    Image.new("RGB", (128, 128), color).save(buffer, format="PNG")
    return EditImage.from_bytes(buffer.getvalue())

session = EditSession(snapshot("white"))
session.add(snapshot("red"), "Make it red", "example-model")
session.add(snapshot("blue"), "Make it blue", "example-model")
session.undo()
session.add(snapshot("green"), "Make it green", "example-model")

assert len(session.revisions) == 4
assert session.current.parent == 1
assert session.revisions[2].prompt == "Make it blue"
```

## 4. Image editor GUI

Source file [modules/image_edit_gui.py](../modules/image_edit_gui.py).

The Qt layer presents the reusable image session with two previews, model controls, history and a prompt editor. All widget mutations belong on the application's GUI thread. Synchronous network requests are performed by a `RequestWorker`.

### RequestWorker (QThread)

`RequestWorker(operation, parent=None)` receives a zero-argument callable, usually a partially bound API function.

| Method or signal | Behavior |
| --- | --- |
| `run()` | Executes the callable in the background and emits the result or failure. Use the inherited `start()` method to launch the worker off the GUI thread. |
| `result_ready(object)` | Signals a successful operation result. |
| `failed(str)` | Signals an error message for an exception raised by the operation. |

### ImagePreview (QLabel)

`ImagePreview(placeholder)` initializes an aspect-preserving preview widget.

| Method | Behavior |
| --- | --- |
| `set_image(image)` | Loads an `EditImage` or clears the preview when passed `None`. Uses Qt auto-transformation for image orientation. |
| `update_preview()` | Rescales the stored source pixmap to the available widget area. |
| `resizeEvent(event)` | Repeats the fit when the widget dimensions change. |

### ImageEditorWindow (QMainWindow)

`ImageEditorWindow(*, theme_settings=None, on_theme_change=None)` creates the model selector, API key field, preview widgets and active revision controls. Its principal state is `session` (an `EditSession` or `None`), `source_path`, `saved_revisions`, and the active `worker`. Its Qt settings namespace is `VeniceAI/ImageEditor`. An embedded editor can supply its parent application's `QSettings` and a theme-change callback to share the appearance preference.

| Method | Behavior |
| --- | --- |
| `selected_model()` | Returns the current catalog `EditModel` or an option created from a manually entered model ID. |
| `refresh_models()` | Launches model discovery when a key is present and no request is running. |
| `models_loaded(models)` | Fills the model selector, retaining the selected ID when available. |
| `model_changed(*_args)` | Rebuilds the resolution and aspect-ratio controls from the selected model. |
| `update_cost(*_args)` | Displays the base price and indicates optional enhancement charges. |
| `update_controls(*_args)` | Enables or disables controls according to the session, API key, prompt length and active request. |
| `confirm_discard()` | Returns whether it is acceptable to discard the current session after checking for unsaved revisions. |
| `open_image()` | Opens a file chooser and delegates loading to `load_image()`. |
| `load_image(filename)` | Reads and validates a source image, asks about unsaved edits, and initializes a new history. |
| `show_current_revision()` | Synchronizes the selected history list row, previews and controls. |
| `update_previews(*_args)` | Shows the active revision on the right and original or parent revision on the left. |
| `select_revision(index)` | Selects a revision from the history list. |
| `undo()`, `redo()` | Navigate the session's current branch and refresh the display. |
| `reset()` | Selects revision 0 while retaining the history. |
| `apply_edit()` | Starts an edit of the active image using the current model, prompt and settings. |
| `edit_finished(prompt, model, image)` | Adds the successful edit to the session and history list, then displays it. |
| `save_image()` | Prompts for a path and exports the selected revision. Tracks saved revision indices. |
| `start_request(operation, on_success, message)` | Starts the background worker, shows progress and disables conflicting actions. |
| `request_succeeded(result)` | Main-thread Qt slot that calls the registered success callback. |
| `request_failed(message)` | Qt slot that reports failure and preserves the current revision. |
| `request_finished()` | Qt slot that releases the completed thread, hides progress and updates controls. |
| `closeEvent(event)` | Defers closing during a request, checks unsaved edits and stores model/window preferences. |

The module's `main()` function creates a `QApplication`, shows the editor, starts the event loop and returns its exit status.

### Example — embed an image preview into a Qt window

```python
from PySide6.QtWidgets import QApplication
from modules.image_edit import EditImage
from modules.image_edit_gui import ImagePreview

app = QApplication([])
preview = ImagePreview("No image")
preview.set_image(EditImage.from_file("original.png"))
preview.resize(640, 480)
preview.show()
app.exec()
```

To use the full editor in an existing PySide6 application, create an `ImageEditorWindow()` after creating the `QApplication`, call `load_image(path)` if appropriate, and show the window. Retain a reference to the window for its lifetime.

## 5. Venice image pricing

Source file [modules/venice_pricing.py](../modules/venice_pricing.py).

These pure helpers normalize price metadata used by image-generation applications. They make no HTTP requests.

| Signature | Behavior |
| --- | --- |
| `model_pricing(model)` | Returns the nested `model_spec.pricing` or top-level `pricing` object, or `None` for an unsuitable input. |
| `usd_amount(value)` | Converts numeric values, dollar strings or nested price dictionaries to a USD float. Returns `None` if no amount can be parsed. |
| `image_unit_price(pricing, payload)` | Returns `(amount, label)`. Evaluates per-resolution quality prices first, then resolution-only prices, then flat generation pricing. Defaults to high quality when absent. The amount may be `None` and the label then explains the missing price. |

`image_unit_price()` computes a unit image-generation price. For single-image edit-model prices use `EditModel.base_price()`. Additional fees and variants can affect total request cost.

### Example — estimate a generation

```python
# Offline example
from modules.venice_pricing import image_unit_price, model_pricing

model = {
    "model_spec": {
        "pricing": {
            "resolutions": {"1K": {"usd": 0.03}, "2K": {"usd": 0.07}}
        }
    }
}
payload = {"resolution": "2K"}
price, basis = image_unit_price(model_pricing(model), payload)
if price is not None:
    print(f"Four images: ${price * 4:.2f} ({basis})")
```

## 6. Text-to-speech

Source file [modules/tts.py](../modules/tts.py).

The TTS module provides reusable Venice API-key lookup and text-to-MP3 conversion. It uses Requests and Python's filesystem utilities. It is shared by the Story Writer and standalone Text-to-Speech application.

### Configuration

- `API_BASE_URL` is the Venice v1 endpoint.
- `DEFAULT_MODEL` is `tts-kokoro`. `ELEVENLABS_TURBO_MODEL` is `tts-elevenlabs-turbo-v2-5`.
- `TTS_MODELS`, `TTS_MODEL_LABELS`, `VALID_VOICES`, `ELEVENLABS_TURBO_VOICES`, `VOICES_BY_MODEL` and `DEFAULT_VOICE_BY_MODEL` expose the supported model choices and known voices.
- `VENICE_VOICE_ALIASES` maps familiar Kokoro voice labels to Venice voice identifiers.
- `DEFAULT_CHUNK_SIZE` is 1,800 characters unless overridden by `VENICE_TTS_CHUNK_SIZE`.
- `DEFAULT_TIMEOUT_SECONDS` is 180 seconds unless overridden by `VENICE_TTS_TIMEOUT`.
- `DEFAULT_DELAY_SECONDS` is one second between chunks.
- `TextToSpeechError` is the runtime exception used for invalid voice choices, missing credentials, empty or missing text and API failures.

### Functions

| Signature | Behavior |
| --- | --- |
| `env_int(name, default)` | Reads a positive integer environment setting, or uses the supplied default. |
| `get_venice_api_key(api_key=None)` | Returns an explicit key if supplied, then checks the process environment and local credential files. Returns `None` when no key can be found. |
| `env_file_candidates()` | Returns paths for `.env` and `venice.env` in the current directory and repository root. |
| `read_env_file_value(env_file, key)` | Reads a shell-style key assignment, including an optional leading `export` and quotes. Expects a `Path` and returns the string value or `None`. |
| `chunk_text(text, chunk_size=DEFAULT_CHUNK_SIZE)` | Returns a list of text chunks, preferring available paragraph, sentence or word breaks near the character limit. |
| `synthesize_text_to_mp3(text, output_path, voice_id="default", *, api_key=None, model=DEFAULT_MODEL, api_base_url=API_BASE_URL, timeout=DEFAULT_TIMEOUT_SECONDS)` | Sends one chunk to `POST /audio/speech` and writes the returned MP3 bytes. Returns the output `Path`. |
| `text_file_to_mp3(text_file_path, output_path=None, voice_id="default", *, api_key=None, model=DEFAULT_MODEL, chunk_size=DEFAULT_CHUNK_SIZE, delay_seconds=DEFAULT_DELAY_SECONDS, timeout=DEFAULT_TIMEOUT_SECONDS, progress_callback=None)` | Reads UTF-8 text, converts and joins chunks in order, and returns the resulting `Path`. Defaults to the source filename with an MP3 extension. |
| `text_to_mp3(text, output_path, voice_id="default", *, api_key=None, model=DEFAULT_MODEL, chunk_size=DEFAULT_CHUNK_SIZE, delay_seconds=DEFAULT_DELAY_SECONDS, timeout=DEFAULT_TIMEOUT_SECONDS, progress_callback=None, source_description="text")` | Converts in-memory text using the same chunked workflow and returns the output `Path`. |
| `model_label(model)` | Returns the display label for a known model, or the supplied model ID. |
| `voices_for_model(model)` | Returns the tuple of known voice choices for that model. |
| `default_voice_for_model(model)` | Returns the preferred default voice or `"default"`. |
| `normalize_voice(voice_id, model=DEFAULT_MODEL)` | Resolves Kokoro aliases, canonical IDs and `vv` identifiers. Preserves ElevenLabs voice names. Raises `TextToSpeechError` for an unsupported Kokoro voice. |

The optional progress callback receives `(current_chunk, total_chunks, message)`, with 1-based chunk numbers. The functions run synchronously and log request status and timing through Python logging. They assemble an output MP3 incrementally and delete temporary chunk files. An interrupted conversion can leave a partial destination. Choose a fresh temporary destination when the completed file must replace an existing recording only after success.

### Example — inspect chunking and voices

```python
# Offline example
from modules.tts import chunk_text, voices_for_model, DEFAULT_MODEL

chunks = chunk_text("This is a short narration. It has two sentences.", 25)
print(chunks)
print(voices_for_model(DEFAULT_MODEL))
```

### Example — generate MP3 narration

Both calls make billable TTS requests. Use the form appropriate to your source.

```python
from modules.tts import text_to_mp3, text_file_to_mp3

def progress(current, total, message):
    print(f"[{current}/{total}] {message}")

text_to_mp3(
    "Welcome to the garden.",
    "render/narration.mp3",
    voice_id="nova",
    progress_callback=progress,
)

text_file_to_mp3(
    "article.txt",
    "render/article.mp3",
    model="tts-elevenlabs-turbo-v2-5",
    voice_id="Rachel",
    progress_callback=progress,
)
```

## 7. HTML text extraction

Source file [modules/html_text_extractor.py](../modules/html_text_extractor.py).

This module extracts readable text from HTML using Beautiful Soup. It is useful before passing HTML files into the TTS pipeline.

| Signature | Behavior |
| --- | --- |
| `format_text(text, width=80, indent="    ")` | Joins lines within paragraphs and preserves blank-line paragraph breaks. The width and indent arguments are reserved for compatibility. |
| `extract_text_from_html(html, source=None)` | Parses HTML text or a readable stream, preserving paragraph boundaries. Uses the optional source label in warnings. Returns a string. |
| `extract_text(filename)` | Reads a file as UTF-8 with a Windows-1252 fallback and a warning when necessary. Returns extracted text. |
| `dump_text(filename)` | Prints the result of `extract_text()` to standard output. |

The extraction uses the HTML parser's text content and performs general-purpose paragraph normalization.

### Example — extract paragraphs

```python
# Offline example
from modules.html_text_extractor import extract_text_from_html

html = "<h1>Garden notes</h1><p>Early light.</p><p>Clouds gather.</p>"
text = extract_text_from_html(html)
print(text)
```

For a file-based narration workflow, call `extract_text("article.html")`, then pass the resulting string to `text_to_mp3()` documented in section 6.

## 8. Music-video and subtitle processing

Source file [modules/music_video.py](../modules/music_video.py).

The module provides shared project paths, cancellable subprocess execution, vocal isolation, speech-to-text transcription, lyric alignment and FFmpeg rendering. It supports the video project and slideshow workflows, and is also used by Suno to maintain project resources.

### ProjectPaths

`ProjectPaths(root)` is a frozen dataclass whose `root` must be a `Path` object. It defines the canonical project resource layout.

```text
project/
├── audio/
├── images/
├── characters/
│   ├── characters.json    # created on first character save
│   └── images/
├── metadata/
├── video/
│   ├── scenes/
│   └── output/
└── tmp/
```

| Property or method | Result |
| --- | --- |
| `root` | Root directory. |
| `audio` | Audio files, soundtracks and retained vocal stems. |
| `images` | Images owned by the project. |
| `characters` | Project-local character library directory. |
| `character_images` | Project-local character reference-image directory. |
| `character_library` | Path to the project-local `characters.json`. |
| `scenes` | Intermediate independent video scenes and caches. |
| `output` | Final rendered video files. |
| `temporary` | Temporary working files. |
| `metadata` | Project sidecar files such as lyrics and SRT. |
| `resource_directories` | Tuple of persistent resource directories, including the character directory and its image subdirectory. |
| `create()` | Creates the resource and temporary directories and returns itself. |
| `clean_temporary()` | Recursively removes the project's temporary directory, ignoring removal errors. Use after outstanding media operations have finished. |

### Subtitle and transcription data

Both data classes are frozen, and timestamps are seconds measured from their respective audio or video origin.

| Constructor | Fields and use |
| --- | --- |
| `SubtitleCue(start, end, text)` | Start, end and text of an SRT subtitle cue. |
| `TimedWord(start, end, text)` | Start, end and recognized token returned by transcription. |
| `OperationCancelled()` | Runtime exception raised by cancellable operations. |

`TITLE_CAPTION_POSITIONS` defines positions using ASS numeric-keypad alignment values (1, 2, 3, 5, 7, 8, 9). `DEFAULT_TITLE_ALIGNMENT` is 2, bottom center.

### Paths and cancellable processes

| Signature | Behavior |
| --- | --- |
| `title_caption_alignment(value)` | Returns a supported alignment integer or the default. |
| `stored_project_path(value, project_root)` | Converts project-owned resources to root-relative POSIX paths. External resources remain absolute. Returns an empty string for empty input. |
| `resolve_project_path(value, project_root, project_file, version=2)` | Converts a stored path to an absolute path string. Version 2 or later uses the project root, while older documents use the directory containing the project file. |
| `copy_project_asset(source, destination_directory, preferred_name="")` | Copies the source into the destination folder, creates the folder if needed and returns a `Path`. It skips copying a file to itself. Choose an unused destination filename when existing assets must be retained. |
| `run_cancellable(command, cancel_event=None, cwd=None, on_process=None)` | Executes an argument sequence as a subprocess with no standard input. Terminates or kills on cancellation. Captures stderr for failures, raises `RuntimeError` on nonzero exit and returns an empty string on success. The optional callback receives the running process and later `None`. |

### Audio analysis and subtitles

| Signature | Behavior |
| --- | --- |
| `extract_vocals(audio_path, output_directory, cancel_event=None, on_process=None)` | Runs Demucs using the htdemucs two-stem model and retains a `*-vocals.wav` file. Returns the retained `Path`. |
| `transcribe_words(vocal_path, model_name="small", cancel_event=None)` | Uses faster-whisper with word timestamps and repeats transcription in sustained vocal gaps when needed. Returns a list of `TimedWord` values. |
| `lyric_lines(text)` | Returns the list of nonempty, stripped lyric lines. |
| `align_lyrics_to_words(lyrics, words)` | Aligns supplied lyric lines to ordered transcription tokens, retaining the authoritative text and assigning timed cues. Raises `ValueError` when sufficient lyrics and timed words are unavailable. |
| `cues_from_words(words, words_per_cue=6)` | Groups recognized words into draft subtitle cues when authored lyrics are absent. Returns a list of `SubtitleCue`. |
| `validate_cues(cues, media_duration=None)` | Checks nonempty text, ordered positive durations, lack of overlaps and optional media bounds. Returns `True` or raises `ValueError`. |
| `normalize_caption_text(text)` | Converts typed newline escapes and carriage returns into real subtitle line breaks, stripping blank lines. |
| `format_srt(cues)` | Normalizes, validates and serializes cues into numbered SRT text with millisecond timestamps. |
| `offset_cues(cues, seconds)` | Returns new cues shifted by the supplied number of seconds. Useful when inserting a title before the soundtrack. |
| `parse_srt(text)` | Parses SRT text into `SubtitleCue` objects and validates the resulting timeline. |

Use the original soundtrack timeline for editable lyrics and SRT. Offset the cues once when building a separate final video timeline that starts with a title card.

### FFmpeg rendering

These functions require FFmpeg. Subtitle rendering requires support for libass.

| Signature | Behavior |
| --- | --- |
| `ffmpeg_filter_path(path)` | Resolves and escapes paths for FFmpeg filter expressions. |
| `subtitle_filter(srt_path, font_name, font_size, alignment=DEFAULT_TITLE_ALIGNMENT)` | Builds a libass subtitle filter string with sanitized font, size (clamped to 8–144), style and alignment. |
| `burn_subtitles(input_video, srt_path, output_video, font_name, font_size, cancel_event=None, *, alignment=DEFAULT_TITLE_ALIGNMENT)` | Encodes an H.264 video with burned-in subtitles while copying existing audio. Returns the output `Path`. |
| `title_frame_filter(frame_size)` | Returns a scale-and-pad FFmpeg filter for the requested width and height, preserving the source aspect ratio and normalizing sample aspect ratio. |
| `make_title_clip(image_path, output_path, duration, cancel_event=None)` | Produces a silent 1920×1080 H.264 still-title clip for a duration from 5 to 10 seconds. Returns the output `Path`. |
| `prepend_title_card(input_video, image_path, output_path, duration, cancel_event=None, *, preserve_audio=False, frame_size=(1920, 1080), generated_video=False)` | Normalizes and concatenates a still or generated video title with the main video. Retained original audio is delayed by the title duration. Still titles require 5–10 seconds. Returns the output `Path`. |
| `normalize_video_1080p(input_video, output_path, cancel_event=None, *, preserve_audio=False)` | Scales and pads to 1920×1080, encodes H.264 and optionally copies audio. Returns the output `Path`. |

### Internal processing routines

| Implementation routine | Responsibility |
| --- | --- |
| `_cancelled(cancel_event)`, `_check_transcription_cancelled(cancel_event)` | Check the cancellation event, including during speech-to-text. |
| `_transcribed_words(segments, cancel_event)` | Yield valid timestamped transcription tokens. |
| `_missed_vocal_windows(samples, sample_rate, words)` | Identify audible gaps between recognized words. |
| `_merge_recovered_words(words, recovered, windows)` | Insert recovered words inside the selected gap windows while retaining initial timestamps. |
| `_alignment_token(text)`, `_align_tokens(lyrics, transcript)` | Normalize tokens and find a minimum-cost alignment across lyric and transcription sequences. |
| `_resolve_generated_cue_overlaps(cues)` | Adjust generated cue boundaries to keep durations positive and avoid overlaps. |
| `_srt_timestamp(seconds)` | Convert seconds to a formatted SRT timestamp. |

### Example — build subtitles without a transcription service

```python
# Offline example
from modules.music_video import (
    TimedWord, align_lyrics_to_words, format_srt, offset_cues, parse_srt,
)

words = [
    TimedWord(0.5, 0.9, "Morning"),
    TimedWord(1.0, 1.4, "light"),
    TimedWord(2.0, 2.4, "Carry"),
    TimedWord(2.5, 2.9, "me"),
]
lyrics = "Morning light\nCarry me"
song_cues = align_lyrics_to_words(lyrics, words)
song_srt = format_srt(song_cues)
assert parse_srt(song_srt) == song_cues
final_srt = format_srt(offset_cues(song_cues, 5))
print(final_srt)
```

### Example — extract vocals and burn subtitles locally

Requires an existing soundtrack, video and matching lyrics, plus Demucs, faster-whisper and FFmpeg. The example assumes the video begins at the same point as the song.

```python
from pathlib import Path
from threading import Event

from modules.music_video import (
    ProjectPaths, extract_vocals, transcribe_words, align_lyrics_to_words,
    format_srt, burn_subtitles,
)

paths = ProjectPaths(Path("music-demo")).create()
cancel = Event()

vocals = extract_vocals("song.wav", paths.audio, cancel)
words = transcribe_words(vocals, cancel_event=cancel)
lyrics = Path("lyrics.txt").read_text(encoding="utf-8")
cues = align_lyrics_to_words(lyrics, words)

srt = paths.metadata / "song.srt"
srt.write_text(format_srt(cues), encoding="utf-8")
video = burn_subtitles(
    "assembled.mp4", srt, paths.output / "captioned.mp4",
    "DejaVu Sans", 22, cancel,
)
print(video)
```

## 9. Video project management

Source file [modules/video_project.py](../modules/video_project.py).

This module manages global and project-local character descriptions and reference images, scene data, video probing, project creation and organization, cache paths, prompts and final audio muxing.

### Data classes

`Character(name, description="", image_path="", generation_prompt="", side_image_path="", back_image_path="", scope="global")` is a mutable dataclass representing a reusable character identity. `image_path` occupies the front view in the Character Editor. The side and back references and generation prompt are optional. `Character.from_dict(value)` restores the persisted fields and accepts legacy single-image records. `scope` is runtime metadata and is excluded from the library JSON.

- `selection_key` is the legacy plain character name for global characters and `project:<name>` for project-local characters. The project builders store these keys in the existing `character_names` list.
- `display_name` returns the plain name for global characters, or the name with a `(Project)` suffix for project-local characters.
- `reference_views` returns configured `(view, Path)` pairs in front, side, back order.
- `reference_sheet_instruction` returns a prompt instruction identifying the views of a single character when multiple views are configured, or an empty string for zero or one view.
- `reference_image()` returns `None` for a description-only character, the original `Path` for a single view, or the path to a combined JPEG for multiple views. The sheet fits each view into an equal panel and is cached beside the source images under `.reference-sheets/` using the source contents. Missing configured images raise `FileNotFoundError`.
- `CHARACTER_IMAGE_FIELDS` lists the three persisted reference-path attributes.

`Scene(number, duration_seconds, prompt="", character_names=[])` is a mutable dataclass representing a numbered clip, duration, prompt and list of selection keys referring to the global and project-local libraries. Each instance owns its character-name list. `Scene.from_dict(value)` restores scene values and accepts missing optional fields.

Important constants are `APP_DATA_DIR` (under the user's local application data directory), `CHARACTERS_PATH` (the persistent library JSON), `TAIL_DURATIONS` (default supported scene lengths of 10, 15 and 30 seconds), and `SCENE_DURATION_TOLERANCE_SECONDS` (one second).

### Character library

| Signature | Behavior |
| --- | --- |
| `load_characters(path=CHARACTERS_PATH)` | Reads character records and resolves their reference images to absolute paths. Imports available legacy external references into the library's image directory when needed. Returns a list of `Character` values, or an empty list for a missing library. |
| `save_characters(characters, path=CHARACTERS_PATH, *, expected_contents=None)` | Imports external image files, persists library-relative references using a locked atomic JSON update, and returns resolved character records. The optional prior-content check avoids overwriting a concurrent library update during migration. |
| `update_character(original, updated, path=CHARACTERS_PATH)` | Creates (`original=None`), replaces or deletes (`updated=None`) one character under a write lock. Checks that the existing record still matches `original`, rejects duplicate names in that library, and returns the saved character or `None` after deletion. |
| `load_project_characters(paths, global_characters=None)` | Combines the global library (or a supplied list) with characters from `paths.character_library`, marking the latter as project-local. Returns a combined list with distinct selection keys. |
| `project_document_root(project_file, data)` | Resolves a video project's recorded media root, including legacy relative or absolute paths. |

The global character library lives in `~/.local/share/venice-ai-video/characters.json`. A project-local library lives in `<project>/characters/characters.json`. Each library has its own adjacent `images/` folder for copied references. Library loading can modify the stored JSON if legacy references need migration. Use a dedicated temporary library path for tests and sample projects.

### Standalone character generation and editor

Source files [modules/character_editor.py](../modules/character_editor.py) and
[modules/character_editor_gui.py](../modules/character_editor_gui.py).

| Signature | Behavior |
| --- | --- |
| `VIEWS` | Ordered mapping of `Front`, `Side` and `Back` to the three character image-path fields. |
| `VIEW_DIRECTIONS` | Required angle instructions for each single-view generation. |
| `character_project_paths(project_file)` | Validates a supported video, slideshow or Suno project document and returns its `ProjectPaths`. Video projects can have a separately recorded media root. |
| `view_prompt(character, view, *, use_reference=None)` | Combines the character name, description and authored generation prompt with the required angle and full-body composition. When `use_reference=True`, includes reference-image continuity instructions for any angle. The default includes continuity instructions for side and back views. |
| `generation_settings(model, aspect_ratio)` | Validates applicable model framing and returns the shared text-image generation settings, choosing the advertised default or first resolution tier when available. |
| `generate_character_view(character, view, reference, edit_model, api_key, *, aspect_ratio="9:16")` | Generates one front, side or back view using the supplied `EditImage` or image path. Optional character text and the requested orientation enter the image-edit prompt. Returns the generated `EditImage`. |
| `generate_character_views(character, text_model, edit_model, api_key, *, aspect_ratio="9:16", existing=None, on_view=None)` | Returns a mapping of the three view names to validated `EditImage` objects. Generates a front view from text, then uses that same front image for both side and back edits. `existing` is an optional mapping of completed decoded images to reuse. With an existing front reference, other views can be generated without a text model or identity text. `on_view(view, image)` is called after each newly completed request, so successful views can be retained if a later request fails. |

`CharacterEditorWindow(project_file=None, global_library=CHARACTERS_PATH)` is a
Qt window holding the current character library, selected original record,
editable draft, temporary image snapshots and background request worker.
`library_path` returns the current library JSON path. `set_theme(theme)` applies
the shared Qt palette (`"light"` or `"dark"`) and stores the selection in
`VeniceAI/CharacterEditor` QSettings. `generated_view(str, object)` relays
completed views to the GUI thread. `closeEvent(event)` resolves unsaved work
and cleans up the temporary images after the request worker finishes.

Each view's **Generate from Image…** button selects an image file or an
available character view, loads a decoded snapshot and runs
`generate_character_view()` through the shared `RequestWorker`. The returned
image is staged only for the selected target view. The user can review and save
the character draft after completion.

`CharacterViewEditor(parent, view, path, api_key, model, on_accept)` extends
`ImageEditorWindow` using the selected character view and the inherited image
revision session. Its `save_image()` action returns the chosen `EditImage` to
`on_accept` and closes after successful acceptance. The callback returns a
boolean. The editor uses the same application palette as the parent. The
module's `main(argv=None)` accepts an optional existing project document path
and starts the desktop event loop.

Example of storing a private character definition in an existing project.

```python
from pathlib import Path
from modules.music_video import ProjectPaths
from modules.video_project import Character, update_character, load_project_characters

paths = ProjectPaths(Path("/path/to/project"))
character = update_character(
    None, Character("Mara", "Red expedition coat", generation_prompt="Graphic novel style"),
    paths.character_library,
)
cast = load_project_characters(paths)
```

### Media probing and scene planning

| Signature | Behavior |
| --- | --- |
| `probe_audio_duration(path)` | Returns the positive length of an audio file in seconds using FFprobe. |
| `probe_video_duration(path)` | Returns the positive video duration, checking that the file includes a video stream. |
| `scene_duration_matches(actual_seconds, expected_seconds, tolerance=SCENE_DURATION_TOLERANCE_SECONDS)` | Returns whether the absolute difference falls within the specified tolerance. |
| `trim_overlong_video(path, expected_seconds, cancel_event=None)` | Trims a clip that exceeds the duration tolerance, encodes to a temporary MP4, validates the output and replaces the source only after success. Returns the resulting duration. Short or acceptable clips are returned as-is. |
| `probe_video_dimensions(path)` | Returns the coded `(width, height)` of the first video stream. |
| `plan_scene_durations(audio_seconds, supported_durations=TAIL_DURATIONS)` | Returns a list of scene lengths using the longest permitted duration and rounding the tail up to the shortest supported length that covers it. |
| `supported_scene_durations(option)` | Returns sorted, unique positive whole-second durations from the option object's `durations` sequence, such as `("5s", "10s")`. |
| `scene_clip_path(paths, slug, number, framing=None)` | Returns a scene MP4 `Path`. When framing settings are present, hashes them to a separate cache directory. Without framing, can resolve an existing legacy root-level clip. |

### Project creation and organization

| Signature | Behavior |
| --- | --- |
| `project_slug(value)` | Converts a project label to a filename prefix using letters, digits, periods, underscores and hyphens. Raises `ValueError` for an empty result. |
| `new_project_paths(parent, name)` | Resolves a new project beneath an existing parent directory. Rejects an existing project document or unsuitable root. Returns `(ProjectPaths, project_file)` without creating the document. |
| `loose_project_assets(paths)` | Returns a mapping from recognized top-level media or metadata file paths to suggested resource directories. |
| `project_asset_directory(paths, source)` | Classifies a source `Path` and returns its canonical destination directory, or `None` for unrecognized resources and project documents. |
| `misplaced_project_assets(paths, project_file)` | Recursively discovers recognized resources located outside their expected folders. Returns a source-to-destination mapping. Skips hidden files, temporary files, symlinks and nested project-owned directories. |
| `remap_project_assets(data, paths, project_file, moved)` | Returns a deep-copied project dictionary with known resource references updated after relocation. Preserves the document version. |
| `organize_project_document(paths, project_file, data, destinations)` | Validates user-selected relocations, installs destination copies or links without filename collisions, saves updated references and removes the originals after successful publication. Returns `(updated_data, moved_mapping, remaining_originals)`. |
| `create_project_document(paths, project_file, data, *, organize_assets=False)` | Creates the resource layout and installs selected audio, starting image and title image into the project. Can organize recognized loose files. Publishes the initial JSON exclusively, updating the supplied dictionary's owned resource paths. Returns the list of originals that could not be removed after organization. |
| `build_scene_prompt(overall_style, scene, characters, model_id, *, include_reference_images=True)` | Builds a scene prompt combining style, selected character descriptions resolved by selection key, scene number/duration, instructions and optional reference-image tags. Identifies multi-view sheets as views of one character. Uses Seedance-style tags for Seedance model IDs and other reference tags for other models. |
| `save_project(path, payload)` | Writes a JSON payload using an adjacent temporary file and replaces the project document. Creates parent directories. |

The organization APIs accept mappings of source `Path` objects to ordinary media destinations within `ProjectPaths.resource_directories`. The private character library directory and its image folder are excluded from the organizer. Existing destination names are preserved by allocating suffixed filenames. Organization verifies the saved project has not changed before updating it and publishes the new references before removing originals.

The usual project wizard data includes `version`, `project_name`, `output_directory`, `audio_path`, `audio_seconds`, `remove_generated_audio`, `video_model`, `video_model_kind`, `render_settings`, `starting_image_path`, `overall_style`, `scenes` and `music_video`. In particular, `create_project_document()` expects the `audio_path`, `starting_image_path` and nested `music_video.title_image_path` keys even when no media is supplied.

### Audio muxing

| Signature | Behavior |
| --- | --- |
| `mux_project_audio(input_video, output_video, audio_path="", remove_generated_audio=True, audio_delay_seconds=0, cancel_event=None, timeout=1800)` | Writes the final MP4. With a soundtrack, replaces or mixes the generated clip audio with stereo AAC and limits the output to the applicable media length. Delays the soundtrack for the title period when requested. Without a soundtrack, either removes generated audio or retains available audio according to the flag. Returns normally after verifying a nonempty output. |
| `media_has_audio(path)` | Returns whether FFprobe reports an audio stream. |

Both input and output must be distinct files for muxing. The output slot is cleared before FFmpeg runs. Use a staging path when preserving a prior render is important.

### Internal methods and functions

| Implementation routine | Responsibility |
| --- | --- |
| `_character_from_record(record, directory)` | Resolve a saved library-relative reference image for a character. |
| `_is_project_document(candidate)` | Recognize video project JSON by filename or contents. |
| `_create_project_directories(paths, created_dirs)`, `_rollback_project_assets(installed, created_dirs)` | Track created directories and installed assets for recovery if organization fails. |
| `_install_project_asset(source, directory, *, link=False, reuse=False)` | Allocate a collision-safe destination and install the resource, optionally linking or reusing identical content. |
| `_copy_new_file(source, destination)`, `_publish_new_file(source, destination)` | Publish a resource exclusively using a copy or hard link. |
| `_asset_version(path)`, `_remove_original_assets(sources, original_versions)` | Track original filesystem identity/version and remove an original only while its recorded version is still current and its destination is present. |

### Example — model-aware scene planning and prompts

```python
# Offline example
from modules.video_project import Character, Scene, plan_scene_durations, build_scene_prompt

character = Character("Mara", "Yellow coat, dark curly hair")
durations = plan_scene_durations(38, (5, 10, 15))
assert durations == [15, 15, 10]

scene = Scene(1, durations[0], "Walk through the park.", ["Mara"])
prompt = build_scene_prompt(
    "Soft morning light, documentary cinematography.",
    scene,
    [character],
    "example-text-to-video",
    include_reference_images=False,
)
print(prompt)
```

### Example — create a portable project document

The example creates an empty video project in a temporary directory using a minimum wizard-compatible document and reads it back.

```python
# Offline example
import json
from tempfile import TemporaryDirectory
from modules.video_project import new_project_paths, create_project_document

with TemporaryDirectory() as directory:
    paths, project_file = new_project_paths(directory, "Garden Film")
    data = {
        "version": 2,
        "project_name": "Garden Film",
        "output_directory": str(paths.root),
        "audio_path": "",
        "audio_seconds": 0.0,
        "remove_generated_audio": True,
        "video_model": "example-model",
        "video_model_kind": "text",
        "render_settings": {
            "resolution": "1080p", "aspect_ratio": "16:9",
            "max_scene_seconds": 10,
        },
        "starting_image_path": "",
        "overall_style": "Quiet garden documentary.",
        "scenes": [{"number": 1, "duration_seconds": 10}],
        "music_video": {"lyrics_text": "", "title_image_path": ""},
    }
    create_project_document(paths, project_file, data)
    saved = json.loads(project_file.read_text(encoding="utf-8"))
    assert saved["project_name"] == "Garden Film"
    assert paths.scenes.is_dir()
```

The desktop Video Project Builder also uses the generation worker from the Video Generator script for live video model discovery, queueing, quoting and retrieval. See the [Video Project Builder user manual](venice-ai-video-project-user-manual.md) for its complete scene and renderer workflow.

## 10. Video project wizard

Source file [modules/project_wizard.py](../modules/project_wizard.py).

The wizard module contains Qt forms, lyrics-file parsing and an asset-organization review dialog. The main desktop application supplies the video model objects and the project-creation callback.

### OrganizeProjectDialog (QDialog)

`OrganizeProjectDialog(parent, paths, assets, missing)` presents a source and destination table. `paths` is a `ProjectPaths` object. The `assets` mapping contains source paths and suggested destination directories. `missing` lists resource directories to be created.

| Method | Behavior |
| --- | --- |
| `selected_destinations()` | Returns a dictionary of source paths and selected destination `Path` values, excluding rows left in place. Call after the dialog has been accepted. |

The caller uses this mapping with `organize_project_document()`. Accepting the dialog alone produces the map.

### RendererOptions (QWidget)

`RendererOptions()` presents model-specific generation resolution, aspect ratio and maximum segment duration controls.

| Method or signal | Behavior |
| --- | --- |
| `set_model(option, preferences=None)` | Populates the controls from the option's `resolutions`, `aspect_ratios` and `durations`. Uses saved preferences when supplied, with defaults otherwise. Retains unavailable saved values labeled as saved. |
| `settings()` | Returns a dictionary with `resolution`, `aspect_ratio` and `max_scene_seconds` keys. Values can be `None` when unspecified by the model. |
| `changed()` | Qt signal emitted when the user activates a renderer field. |

### TitleVideoOptions (QWidget)

`TitleVideoOptions()` contains a text-to-video model selector and a duration selector.

| Method | Behavior |
| --- | --- |
| `set_models(models, model_id=None, duration=None)` | Refreshes the selector from `(option, kind)` pairs. Includes only text-to-video options with supported durations and tries to retain the saved selection. |
| `selection()` | Returns `(model_id, option, duration)`. The option can be `None` if live metadata is missing. |
| `_set_durations(preferred=None)` | Rebuilds duration choices from the selected model. |

### TitleImageOptions (QComboBox)

`TitleImageOptions()` contains the text-to-image model selector for generated still title cards.

| Method | Behavior |
| --- | --- |
| `set_models(models, model_id=None)` | Refreshes the selector from `TextImageModel` objects, preserving the selected or saved ID. Defaults to `venice-sd35` for legacy projects. |
| `selection()` | Returns `(model_id, option)`. A saved model missing from the current catalog has a `None` option until it becomes available. |

The Video Project Builder persists the still title model as `music_video.title_image_model` in its project document. `project_image_request(paths, prefix, prompt, aspect_ratio, *, image_model=None)` builds the generation request and its hashed cache path. With a selected title model, it respects that model's framing constraints, default resolution and quality. The default SD3.5 request retains its established cache key. Opening-frame generation continues to use the project image default.

### NewProjectWizard (QWizard)

`NewProjectWizard(parent, parent_folder, default_model, create_project)` builds pages for project location, overall style, rendering and media. The callback accepts `(paths, project_file, data, organize_assets)`.

Model options are expected to supply `model_id`, `label`, `resolutions`, `aspect_ratios` and `durations`. Model pairs identify the generation kind as `"reference"`, `"image"` or `"text"`.

| Method or signal | Behavior |
| --- | --- |
| `set_models(models, message="")` | Updates video model options, keeps compatible renderer choices, refreshes video-title choices and displays the catalog status. |
| `set_image_models(models)` | Refreshes the title-image model dropdown with the live text-to-image catalog. |
| `set_loading(loading)` | Reflects an active model request and prevents finishing the renderer page during discovery. |
| `validateCurrentPage()` | Validates the current wizard page. On the last page, assembles project data and invokes the callback after validation and any required file-organization approval. |
| `refresh_requested()` | Signal requesting the host application's model refresh. |

The internal `_PathField(title, filters=None)` widget exposes `text()` and `_browse()` to handle a directory or file chooser. The wizard's internal `_update_folder_preview()`, `_model_changed()`, `_update_title_prompt()` and `_update_media()` methods coordinate the page state. `_finish_project()` validates files and duration settings, plans scenes and invokes the supplied creation callback.

### Module function

`read_lyrics_file(path)` reads a UTF-8 or UTF-8-with-BOM text file. Plain text is returned directly. Markdown is cleaned of headings, metadata lines, bracketed directions and formatting while retaining distinct lyric lines and paragraph breaks.

### Example — populate renderer settings from a local model object

A small object with the advertised model attributes can stand in for a live video model.

```python
# Offline example
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from modules.project_wizard import RendererOptions

app = QApplication.instance() or QApplication([])
model = SimpleNamespace(
    model_id="example-video", label="Example video",
    resolutions=("720p", "1080p"),
    aspect_ratios=("16:9", "9:16"),
    durations=("5s", "10s"),
)

renderer = RendererOptions()
renderer.set_model(model, {
    "resolution": "720p",
    "aspect_ratio": "9:16",
    "max_scene_seconds": 5,
})
assert renderer.settings() == {
    "resolution": "720p",
    "aspect_ratio": "9:16",
    "max_scene_seconds": 5,
}
```

### Example — integrate the wizard

```python
from pathlib import Path
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from modules.project_wizard import NewProjectWizard
from modules.video_project import create_project_document

app = QApplication([])
model = SimpleNamespace(
    model_id="example-video", label="Example video",
    resolutions=("1080p",), aspect_ratios=("16:9",),
    durations=("5s", "10s"),
)

def create(paths, project_file, data, organize_assets):
    create_project_document(
        paths, project_file, data, organize_assets=organize_assets,
    )

wizard = NewProjectWizard(None, str(Path.cwd()), model, create)
wizard.set_models([(model, "text")])
wizard.show()
app.exec()
```

In a live application, connect `refresh_requested` to an asynchronous discovery worker and supply updated model pairs to `set_models()` on the GUI thread.

## 11. Still-title preview

Source file [modules/title_preview.py](../modules/title_preview.py).

`StillTitlePreview()` is a reusable `QLabel` widget for displaying titles with the same FFmpeg/libass caption appearance as the final render. It maintains a source pixmap and a rendered captioned pixmap. Caption requests are debounced with a Qt timer and executed with `QProcess`.

| Method or signal | Behavior |
| --- | --- |
| `set_path(path)` | Loads a still image with automatic orientation. Resets the rendered caption and shows an explanatory placeholder if the file is unavailable. |
| `set_caption(text, font, size, alignment, frame_size)` | Normalizes the caption and queues a new FFmpeg render if the path and caption are available. The frame size is a width/height tuple. |
| `stop()` | Stops the timer and any running preview process, then removes the temporary preview files. Call during window shutdown. |
| `update_preview()` | Fits the current rendered or source pixmap to the widget while preserving aspect ratio. |
| `resizeEvent(event)` | Handles rescaling when the widget is resized. |
| `status_changed(str)` | Emits preview progress, error descriptions or an empty message on successful completion. |

Internal `_render_caption()` constructs a temporary SRT file and renders a captioned PNG frame. `_caption_finished(exit_code, _exit_status)` accepts the result only when it matches the current request, preventing outdated captions from replacing newer ones. `_caption_process_error(error)` handles process startup failures. `_cleanup_preview_directory()` releases per-request temporary resources.

### Example — show a caption preview

Requires a local title image and an FFmpeg build with libass.

```python
from PySide6.QtWidgets import QApplication
from modules.title_preview import StillTitlePreview

app = QApplication([])
preview = StillTitlePreview()
preview.status_changed.connect(print)
preview.set_path("title.png")
preview.set_caption("Garden Film", "DejaVu Sans", 28, 2, (1920, 1080))
preview.resize(640, 360)
app.aboutToQuit.connect(preview.stop)
preview.show()
app.exec()
```

## 12. Slideshow projects

Source file [modules/slideshow_project.py](../modules/slideshow_project.py).

The slideshow module manages soundtrack-driven presentations in which every slide is a still image. It can use manually supplied stills, generate new images, or generate stills from the global and project-local character libraries. Rendering is done locally with FFmpeg once the stills are available.

### Constants and settings

- `PROJECT_SUFFIX` is `.venice-slideshow-project.json`.
- `FPS` is 30.
- `DEFAULT_TEXT_MODEL` and `DEFAULT_REFERENCE_MODEL` are `venice-sd35` and `firered-image-edit`.
- `ASPECT_RATIOS` supports landscape 16:9, portrait 9:16 and square 1:1.
- `TRANSITIONS` maps stored transition IDs to their display labels. `"fade_in_out"` selects the original per-still fade, `"cut"` selects direct cuts, and the other IDs are FFmpeg `xfade` effects such as `"fade"` (crossfade), `"dissolve"`, `"wipeleft"`, and `"slideup"`.
- `DEFAULTS` contains the default project settings. The project starts at 10 seconds per slide, 1080p video, 16:9 aspect ratio, a 0.5-second fade, and an optional five-second title.

### Project setting groups

| Group | Settings |
| --- | --- |
| Soundtrack and timing | `audio_path`, `audio_seconds`, `seconds_per_slide` |
| Generation and appearance | `overall_style`, `text_model`, `reference_model`, `image_sizing`, `image_resolution`, `aspect_ratio`, `video_resolution` |
| Slide transitions | `transition`, `fade_seconds` (the transition duration in seconds, including for `xfade` effects) |
| Title card | `title_enabled`, `title_image_path`, `title_prompt`, `title_seconds`, `title_caption`, `title_alignment`, `title_revision` |
| Lyrics and subtitles | `lyrics_text`, `srt_text`, `vocal_path`, `whisper_model`, `burn_subtitles`, `font_name`, `font_size` |

### Slide and TextImageModel

`Slide(duration_seconds=10.0, prompt="", character_names=[], mode="auto", image_path="", revision=0, id=<generated UUID>)` is a mutable dataclass. The list and ID are created separately for each instance. A slide can reference a local image or carry instructions for generation.

- `mode="auto"` uses available character references when selected.
- `mode="text"` uses the text-to-image model, even when selected characters have visual references.
- `mode="reference"` requires at least one character reference image.

`Slide.from_dict(data)` restores fields from a saved record and ignores unknown keys. The slide's `id` and `revision` participate in the generated still's filename signature.

`TextImageModel(model_id, name, constraints={}, pricing={})` is a frozen dataclass holding a text-to-image model ID, display name, generation constraints and pricing metadata.

### SlideshowProject

`SlideshowProject(file, settings, slides)` is a mutable dataclass holding a project JSON file `Path`, settings dictionary and list of `Slide` objects. Use the class factories for creation and loading.

| Method or property | Behavior |
| --- | --- |
| `paths` (property) | Returns the standard `ProjectPaths` for the project file's parent directory. |
| `slug` (property) | Computes a filesystem-safe filename prefix. |
| `create(parent, name)` (class method) | Creates a new portable project in an existing parent directory with the default settings, one slide and the standard resource folders. Refuses to replace an existing Venice project. |
| `load(file)` (class method) | Restores a version-1 slideshow document, merges settings with current defaults, restores slides and creates resource directories. |
| `payload()` | Returns a serializable dictionary with `version`, `project_type`, settings and slide records. Callers should use `import_asset()` to establish portable media paths. |
| `save()` | Writes the project and synchronizes editable lyrics and song-relative SRT sidecars in the metadata directory. Empty text values remove the associated sidecar. |
| `resolve(path)` | Returns an absolute `Path` for a stored media path, or `None` for empty input. |
| `import_asset(source, directory)` | Copies media into a project resource `Path`, choosing a suffixed filename if needed to preserve existing files. Returns the stored project-relative path. |

### Timeline, model discovery and still generation

| Signature | Behavior |
| --- | --- |
| `plan_slides(seconds, interval)` | Returns the list of `Slide` objects covering the soundtrack duration at the desired interval. Shortens the last slide to fit. |
| `timeline_frames(slides, seconds)` | Returns a list of frame counts totaling the soundtrack length rounded up to whole frames. The last slide is extended or shortened as needed. |
| `frame_size(settings, image=False)` | Returns `(width, height)` for the selected canvas. For image generation it accepts positive integer aspect ratios and uses a 1,024-pixel long edge rounded to multiples of 64. Video dimensions follow the configured resolution and aspect ratio. |
| `fetch_text_image_models(api_key, *, timeout=30)` | Discovers the live text-to-image catalog, returning `TextImageModel` objects with constraints and pricing. |
| `fetch_image_models(api_key)` | Discovers text-to-image models and edit models, returning `(text_models, edit_models)` lists. |
| `text_image_payload(settings, prompt, model)` | Builds the text-to-image request with the selected model's sizing fields. Used by still generation and video-project title requests. |
| `slide_inputs(project, slide, characters)` | Returns `(prompt, references)` using overall style, selected character descriptions resolved by selection key, and ordered, deduplicated paths to single images or combined reference sheets. Validates reference mode and nonempty instructions. |
| `image_plan(project, slide, characters)` | Returns `(destination, prompt, references)`. For a manual image it returns the existing path, empty prompt and empty reference list. Generated stills use a signature-based filename for cache reuse. |
| `title_plan(project)` | Returns the equivalent plan for the existing or generated title still, or `None` when the title is disabled. |
| `usable_image(path)` | Returns whether a still can be loaded and decoded. |
| `validate_still_request(project, plan, text_models, edit_models)` | Resolves the selected model, checks prompt and reference upload constraints, and returns `(model, images)`, where images contains decoded `EditImage` references. |
| `generate_text_image(settings, prompt, model, api_key)` | Sends a single text-to-image request using model-aware `image_sizing`, `image_resolution` and `aspect_ratio` settings, decodes the response and returns an `EditImage`. |
| `generate_still(project, plan, api_key, text_models, edit_models, cancel)` | Reuses a readable cached image or generates the missing still. Uses text generation, single editing or multi-image editing depending on the references. Returns the image `Path`, validating the service result before saving it. |

The still cache key changes with the prompt, model, framing, reference-image contents, slide identity and revision. Increment the slide revision when requesting a new generation from the same inputs. The same mechanism supports title regeneration through `title_revision`. Cancellation during a service call can still leave a completed, validated still in the cache for reuse.

### Soundtrack analysis and rendering

| Signature | Behavior |
| --- | --- |
| `prepare_music(project, mode, cancel, progress)` | Checks the soundtrack, extracts or reuses vocals and saves the vocal path. In `"subtitles"` mode, transcribes and aligns authored lyrics or creates draft cues from the transcription. Saves the lyrics/SRT settings and sidecars. |
| `render_slideshow(project, images, title, cancel, progress)` | Renders stills with the selected transition effect, optionally inserts the title and caption, installs the original soundtrack with the corresponding delay, optionally burns synchronized lyrics and publishes the final MP4. Returns the output `Path`. |

Both functions receive a cancellation `Event` and a progress callable that accepts one message string. Give `render_slideshow()` one image per planned slide and a title image path or `None`. The renderer probes the actual soundtrack length, stages media in the project's temporary directory and replaces the published video after successful rendering. When subtitles exist, the offset final-video SRT is stored in metadata.

For projects without a `transition` setting, `"fade_in_out"` is the default, retaining the saved `fade_seconds` value. For other effects, FFmpeg's `xfade` filter blends the next image during the final portion of each outgoing clip, including the optional title clip. Both inputs are normalized to the output dimensions, frame rate, pixel format and sample aspect ratio. The overlap is rounded to frames and capped at half the length of either neighboring still and the filter's 60-second limit. Overlaps shorter than two frames become cuts, and the last still holds its image until the song ends. Every rendered segment retains its planned frame count, so the title duration, soundtrack and SRT timestamps have the same timing for any effect. The original fade setting continues to specify the duration of each fade-in and fade-out separately. FFmpeg 4.4 or newer supports the supplied effects.

| Internal signature | Responsibility |
| --- | --- |
| `_atomic_text(path, text)` | Publishes sidecar text atomically. |
| `_image_signature(project, prompt, references, identity, revision)` | Hashes generation inputs for cache identity. |
| `_render_still(ffmpeg, image, output, frames, size, fade, cancel, caption_filter="", *, transition="fade_in_out", next_image=None, next_frames=0)` | Encodes a still for its exact frame count and, for `xfade` effects, blends into the supplied next image before the scheduled boundary. |

### Example — plan a soundtrack-length slideshow

```python
# Offline example
from modules.slideshow_project import plan_slides, timeline_frames, frame_size

slides = plan_slides(25.5, 10)
assert [slide.duration_seconds for slide in slides] == [10, 10, 5.5]
counts = timeline_frames(slides, 25.5)
assert counts == [300, 300, 165]
assert frame_size({"aspect_ratio": "9:16", "video_resolution": "1080p"}) == (1080, 1920)
```

### Example — render with existing local images

This example uses local files `song.wav`, `still-1.png` and `still-2.png` and runs FFmpeg. The last slide holds or shortens as needed for the actual song length.

```python
from pathlib import Path
from threading import Event
from modules.slideshow_project import (
    Slide, SlideshowProject, image_plan, render_slideshow,
)
from modules.video_project import probe_audio_duration

project = SlideshowProject.create(Path.cwd(), "Garden Slideshow")
audio = project.import_asset("song.wav", project.paths.audio)
duration = probe_audio_duration(project.resolve(audio))
project.settings.update(audio_path=audio, audio_seconds=duration,
                        transition="fade", fade_seconds=0.75)

project.slides = [
    Slide(duration / 2, image_path=project.import_asset(name, project.paths.images))
    for name in ("still-1.png", "still-2.png")
]
project.save()
images = [image_plan(project, slide, [])[0] for slide in project.slides]
output = render_slideshow(project, images, None, Event(), print)
print(output)
```

For a generated still, assign a prompt to a slide with no `image_path`. Discover models with `fetch_image_models(api_key)`, build the plan with `image_plan()`, and call `generate_still(project, plan, api_key, text_models, edit_models, cancel)`. The generation call can consume Venice credits. A readable cached still is returned without another generation request.

## 13. Suno authorization and MCP

Source file [modules/suno_mcp.py](../modules/suno_mcp.py).

The module implements browser-based OAuth authorization, persistent token storage, MCP session initialization and paginated discovery of Suno's remote tools. It uses the official MCP endpoint configured in `SUNO_MCP_URL`, with a loopback callback at `http://127.0.0.1:8767/callback`. `SCOPES` contains the requested API, credit, download, library, profile and offline-access scopes.

### Credentials and browser functions

| Signature | Behavior |
| --- | --- |
| `credentials_path()` | Returns `<XDG_DATA_HOME>/suno-ai-music/oauth.json` when `XDG_DATA_HOME` is configured, or `~/.local/share/suno-ai-music/oauth.json`. The result is a `Path`. |
| `chrome_profiles()` | Returns a map of installed Google Chrome profile directory IDs and display names, or an empty mapping if unavailable. Supports platform-specific Chrome configuration locations. |
| `authorization_chrome_profile()` | Reads the saved Chrome profile ID from Qt application settings. An empty string selects the system browser. |
| `set_authorization_chrome_profile(profile)` | Stores the preferred Chrome profile ID in per-user Qt settings. |
| `open_authorization_browser(url)` | Opens the URL in the requested Chrome profile or the system browser. Returns a success indicator and raises a runtime error for an unavailable selected profile or executable. |

### SunoTokenStorage

`SunoTokenStorage(path=None)` implements MCP's token storage interface. A custom path must be a `Path`. The default uses `credentials_path()`. The storage file contains the OAuth client registration and token data and is written using a temporary file with restricted permissions.

| Method | Behavior |
| --- | --- |
| `await get_tokens()` | Returns an `OAuthToken` object or `None`. |
| `await set_tokens(tokens)` | Stores a new or refreshed `OAuthToken`. |
| `await get_client_info()` | Returns stored `OAuthClientInformationFull` or `None`. |
| `await set_client_info(client_info)` | Stores the client registration from the MCP authorization flow. |

Internal `_read()` reads the storage JSON, returning an empty dictionary if it is absent. `_write(key, value)` serializes the OAuth model and atomically updates its named storage section.

### SunoAuthorization

`SunoAuthorization(open_browser=open_authorization_browser, manual=False, cancel=None)` handles a single authorization attempt. The supplied browser callback receives the authorization URL. The default browser flow starts the loopback receiver. With `manual=True`, the module prints the URL and prompts for the redirected URL in the terminal.

| Method | Behavior |
| --- | --- |
| `await redirect(url)` | Records the OAuth state, starts a loopback-only HTTP receiver when appropriate, and opens the browser. |
| `await callback()` | Waits for the matching browser callback or reads the pasted redirect URL in manual mode. Returns an MCP `AuthorizationCodeResult`. |
| `close()` | Signals completion and shuts down the loopback server and its background thread. |

The callback validates the incoming OAuth state and the manual redirect's host, path and parameters. It rejects foreign callbacks. Browser-driven authorization times out after ten minutes. Internal `_check_cancel()` raises `OperationCancelled` when cancellation is requested. The local callback handler overrides `do_GET()` to accept and report the matching OAuth response, and `log_message(*_args)` suppresses logging of sensitive redirect details.

### MCP service functions

| Signature | Behavior |
| --- | --- |
| `connect_suno(storage=None, open_browser=open_authorization_browser, manual=False, cancel=None)` | Async context manager. Authenticates with an OAuth provider, creates an HTTP MCP session, initializes it and yields a `ClientSession`. Releases authorization resources upon exit. |
| `await list_tools(session)` | Returns a list of tool definitions from all pages of the connected MCP session. |
| `describe_error(error)` | Formats nested MCP exceptions and redacts known stored token and client-secret values from the diagnostic string. |
| `await main()` | CLI entry point for authorization and discovery. Prints tool names and returns a status code. Supports `--no-browser` for manual authorization. |

### Example — discover available account tools

This authenticates the user if necessary and lists the tools exposed to the account.

```python
import asyncio
from modules.suno_mcp import connect_suno, list_tools

async def inspect_tools():
    async with connect_suno() as session:
        for tool in await list_tools(session):
            print(tool.name, tool.description)

asyncio.run(inspect_tools())
```

The module also provides command-line discovery.

```bash
python -m modules.suno_mcp
python -m modules.suno_mcp --no-browser
```

The Suno Library CLI (`suno-library.py`) also uses `connect_suno(manual=args.no_browser)` with the shared browser preference and token storage. It discovers tool schemas and calls `library-list`, `library-search`, `audio-retrieve`, and `audio-download`. The `SunoClient.songs()` method enumerates cursor pages and deduplicates track IDs. The `detail()` method retrieves a single track. The CLI stores its local catalog and audio files separately from the shared OAuth credential file.

| Library CLI API | Behavior |
| --- | --- |
| `format_track_duration(track)` | Formats duration metadata in seconds as `MM:SS` for table output, truncating fractional seconds. Returns `--:--` when no valid duration is present. JSON and CSV exports retain the underlying metadata values. |
| `response_json(result, *, download=False)` | Parses structured or JSON-text results. With `download=True`, returns credit requirements and preparation states even when the MCP result flags them as errors. |
| `download_state(response)` | Classifies the response as `available` (valid HTTPS URL), `requires_credit`, `processing`, or `unavailable`. |
| `await SunoClient.download_offer(track_id, audio_format, *, approve=None, wait=False)` | Requests an MP3 or WAV offer. If the response requires a credit, the optional synchronous `approve()` callback must return true before the CLI sends `confirm=True`. With `wait=True`, retries processing states at two-second intervals without repeating confirmation. Returns the resulting response dictionary. |
| `matching_tracks(tracks, title)` | Prefers exact title matches and sorts by creation time and UUID for consistent numbered selections. |
| `export_tracks(tracks, fmt, path, *, numbered=False)` | Writes table, JSON or CSV output. With `numbered=True`, table rows also display their one-based index. |
| `select_track(tracks, title, *, version=None)` | Selects a unique result or a one-based index from `matching_tracks()`. Lists numbered matching UUIDs for ambiguous or invalid selections. |
| `await resolve_track(client, track, page_size, *, version=None)` | Retrieves a UUID directly or selects a title search result, optionally by its numbered index. Raises `UserError` for ambiguous or missing tracks. |
| `audio_path(directory, track_id, audio_format, *, title=None, version=None)` | Builds a `Path` with the full canonical track UUID and extension. When supplied, the sanitized title and version number appear in the filename. |
| `existing_audio_path(directory, track_id, audio_format)` | Returns a valid saved UUID-only or title-based audio file for the track, or `None`. |
| `approve_download(title, audio_format, free_only)` | Returns true for an explicit interactive `y` or `yes` response. Returns false in free-only mode, when standard input is noninteractive, or when the user declines. |
| `await audio_command(client, args)` | Checks download credit eligibility or downloads requested formats. Reuses `valid_audio_file()` and `fetch_audio()` from `modules.suno_music_project` and saves track metadata to the local catalog for playback. |
| `play_local(args)` | Resolves a local UUID or cached title and plays a valid saved file with `ffplay`. Prefers MP3 by default and accepts an explicit MP3 or WAV format. |

The `versions` command displays numbered title matches. Both `check-download` and `download` accept `--version N` to select one of those matches. The `check-download` command omits the approval callback so checking eligibility consumes no download credit. The `download` command accepts `--format mp3`, `wav`, or `both`, and `--free-only` skips credit-required tracks. By default audio is saved in `audio/` under `DEFAULT_STATE` (or the configured `--state-dir`). New filenames include the title and UUID, with an optional version label. Existing audio is found by UUID, including legacy filenames. The `--directory` option overrides the audio directory for download and playback. See the [Suno Library CLI manual](suno-library-user-manual.md).

The user responds to Suno's authorization and consent screen when required. Keep the MCP session inside the async context manager. The GUI application uses cancellation events and background workers to manage account connectivity. See the [Suno OAuth setup guide](suno-oauth-setup.md) for additional setup details.

## 14. Suno music projects

Source file [modules/suno_music_project.py](../modules/suno_music_project.py).

This module models the song draft, saved generation requests, clip results and downloaded audio files. The application saves a generation record before submitting it to Suno, allowing interrupted operations to resume with the existing request identity.

### Constants and data structure

- `PROJECT_SUFFIX` is `.suno-music-project.json`.
- `LYRICS_LIMIT` is 5,000 characters and `STYLE_LIMIT` is 1,000.
- `DEFAULT_DRAFT` contains fields for mode, description, title, lyrics, style, instrumental, model, duration, format, Venice model and optional songwriting metadata.

`MusicProject(file, data)` is a mutable dataclass. The project file is a `Path` and `data` is a dictionary with `version=2`, `project_type="suno-music"`, project name, root-relative output directory, draft and a generations list.

Each generation record contains a sequential number, creation/update times, status, the service request including its idempotency key, selected audio formats, clip metadata and last error details. The record can also include submission time, songwriting metadata and a project-relative lyrics export path.

### MusicProject methods

| Method or property | Behavior |
| --- | --- |
| `paths` (property) | Returns the `ProjectPaths` associated with the music project. |
| `slug` (property) | Produces the safe output filename prefix. |
| `create(parent, name)` (class method) | Creates an exclusive new music project file and its audio, metadata and character directories. Requires an existing parent directory. |
| `load(file)` (class method) | Validates and restores a version-2 Suno music project, supplies missing draft defaults, creates media directories and repairs lyric exports when needed. |
| `save()` | Exports current and generation-specific sung lyrics, then atomically updates the project JSON. |
| `new_generation(draft)` | Validates the draft, assigns a unique idempotency key and sequential generation number, stores the pending record and returns that record. This is a local operation. |
| `destination(record, index, clip, format)` | Returns a stable audio destination `Path` for a generation, take index, clip ID and file format. |
| `resolve_output(relative_path)` | Resolves a recorded output and raises `ValueError` when it points outside the project's audio directory. |

`_export_lyrics()` is the internal method maintaining the latest draft's lyric export and generation-specific numbered lyrics. The project preserves unrelated or externally edited lyric files with distinct filenames.

`MusicProject.read(file) -> MusicProject` parses the versioned manifest
without creating media directories or exporting lyrics. `MusicProject.load(file)`
also restores directories and updates lyric exports as before.

### Draft and MCP helpers

| Signature | Behavior |
| --- | --- |
| `utc_now()` | Returns a timezone-aware UTC timestamp in ISO format. |
| `generation_arguments(draft)` | Validates simple or custom song input and constructs Suno audio-create arguments. Checks duration (auto or 15–360 seconds), required description or lyrics and field character limits. |
| `subtitle_lyrics(lyrics)` | Removes bracketed Suno section tags and performance instructions, retaining sung lines and meaningful blank lines. |
| `result_data(result)` | Decodes an MCP result from structured content or JSON text blocks. Returns the data dictionary, raising `RuntimeError` for unhandled errors or a missing result. Credit and processing states remain available to callers. |
| `await call_suno(session, name, arguments=None)` | Calls a named MCP tool with arguments and returns decoded data through `result_data()`. |
| `await account_models(cancel=None)` | Connects to the account, calls the usage tool and returns its allowed model labels. |
| `valid_audio_file(path, format)` | Checks the MP3 or RIFF/RF64 WAV file signature and returns a boolean. |
| `await request_audio_download(session, clip_id, format, title, cancel, approve)` | Returns a signed Suno download URL or `None` when the user declines a required download credit. |
| `await fetch_audio(url, destination, format, cancel)` | Streams an HTTPS download to a temporary file, checks cancellation and the audio signature, then atomically installs the completed audio. The destination must be a `Path` whose parent exists. |
| `await run_generation(project, record, cancel, approve, progress)` | Submits or resumes a saved request, waits for the returned clips and downloads requested audio formats. Updates the project at each stage. |

The draft `mode` is either `"simple"` (a song description) or `"custom"` (lyrics and style), with a separate instrumental flag. A duration of 0 leaves duration selection automatic. Set the output `format` to `"mp3"`, `"wav"` or `"both"` before creating a generation record.

### Generation lifecycle and callbacks

`run_generation()` expects a `threading.Event` named `cancel`, a synchronous callback `approve(title, format)` returning a boolean when Suno requires a download credit, and a synchronous `progress(message)` callback.

1. The function marks and saves the record as working.
2. If clip IDs are absent, it records the submission timestamp and sends the saved request and idempotency key.
3. Once IDs are available, it waits for completion and records status and metadata.
4. It fetches the requested MP3 and/or WAV results for completed clips. Existing valid local transfers are reused. Credit-required downloads call the supplied approval callback.
5. It saves the final record as complete or partial. Cancellation saves paused state. Other exceptions save interrupted state with an error description, so callers inspect the record after the await.

A resumed request with stored clip IDs continues retrieving those clips. A submission without IDs is retried with the same idempotency key within the supported 24-hour window. For older uncertain submissions, the module stops and records a message to check the Suno library.

| Internal signature | Responsibility |
| --- | --- |
| `_record_clips(result)` | Extracts and deduplicates returned clip IDs, initializing local clip records. |
| `_merge_clip(clip, result)` | Copies recognized clip metadata from a service result into the local record. |
| `_check_cancel(cancel)`, `await _wait(cancel, seconds)` | Coordinate cancellation checks and pauses between service requests. |
| `await _download(session, project, record, index, clip, format, cancel, approve, progress)` | Handles per-take format requests, optional credit approval, download reuse and persisted output state. |
| `_write_lyrics_export(directory, filename, text, saved_path=None, previous_digest=None)` | Publishes lyric exports while preserving unrelated files and uses the prior content digest to identify an owned previous export. |

### Guitar-to-drums jobs

Source file [modules/suno_guitar_drums.py](../modules/suno_guitar_drums.py).

| Signature | Behavior |
| --- | --- |
| `import_guitar(project, source)` | Validates and copies a WAV into the project, then returns its saved job dictionary. |
| `guitar_drum_paths(project, record)` | Returns the local job directory, guitar WAV, downloaded stem MP3 and aligned drum WAV as project-owned paths. |
| `parse_alignment(guitar_times, drum_times)` | Parses matching comma-separated seconds into `(drum_seconds, guitar_seconds)` pairs. Both fields can be blank for automatic alignment. |
| `match_downbeats(guitar, cover)` | Pairs downbeats from the Suno analysis responses and raises `AlignmentNeeded` when the grids cannot be paired. |
| `render_aligned_drums(guitar, stem, output, pairs, cancel)` | Uses FFmpeg to stretch between anchors and pads or trims the stereo WAV to the guitar's exact frame count at its sample rate. |
| `await run_guitar_drums(project, record, cancel, approve, progress, *, anchors=None)` | Runs or resumes a guitar-to-drums job with the same callbacks as `run_generation()`. Pass matching beat pairs for manual alignment or an empty list to use automatic alignment. The default reuses saved anchors when present. |

The optional `guitar_drums` manifest array preserves compatibility with existing
version-2 projects. Each entry stores its recording ID, display name, duration,
style, Suno upload and generation IDs, request timestamps, anchors and status.
The cover and stem requests have separate durable idempotency keys. A cached raw
stem and manual anchors allow offline rendering. Inspect the job status after
the coroutine returns. A `needs_alignment` result means a local stem is available
but automatic alignment could not finish.

### Example — prepare a project and pending generation locally

```python
# Offline example
from tempfile import TemporaryDirectory
from modules.suno_music_project import MusicProject, DEFAULT_DRAFT

with TemporaryDirectory() as parent:
    project = MusicProject.create(parent, "Morning Light")
    draft = {
        **DEFAULT_DRAFT,
        "mode": "custom",
        "title": "Morning Light",
        "lyrics": "[Verse]\nMorning light, carry me.",
        "style": "Acoustic folk, soft piano and warm vocals.",
        "format": "mp3",
    }
    record = project.new_generation(draft)
    assert record["status"] == "queued"
    assert record["request"]["idempotency_key"]
    reopened = MusicProject.load(project.file)
    assert reopened.data["generations"][0]["number"] == record["number"]
```

### Example — resume a saved request

The following makes Suno service calls and can consume generation credits if the selected pending request has never been submitted. Replace the project filename with the path of an existing project containing a saved generation.

```python
import asyncio
from threading import Event
from modules.suno_music_project import MusicProject, run_generation

project = MusicProject.load("Morning-Light/Morning-Light.suno-music-project.json")
record = project.data["generations"][-1]
cancel = Event()

def approve_download(title, audio_format):
    answer = input(f"Approve download credit for {title} ({audio_format})? [y/N] ")
    return answer.strip().lower() == "y"

asyncio.run(run_generation(project, record, cancel, approve_download, print))
print(record["status"], record.get("last_error", ""))
```

For a new generation, call `new_generation(draft)` first. To resume, use the existing saved record. Creating a second record would assign a new idempotency key and represent a new paid request. See the [Suno Music Project user manual](suno-ai-music-project-user-manual.md) for the interactive workflow.

## 15. Venice songwriting

Source file [modules/venice_songwriting.py](../modules/venice_songwriting.py).

The songwriting module uses Venice text completion to generate structured Suno-ready lyrics and a separate music-style prompt. It reuses the Venice credential helper and the Suno lyrics/style limits.

`SongwritingModel(id, label, supports_schema=False)` is a frozen dataclass with the Venice model ID, display label and whether the API reports support for structured response schemas.

| Signature | Behavior |
| --- | --- |
| `fetch_songwriting_models(api_key)` | Retrieves the current Venice text model catalog using `GET /models?type=text`, filters unavailable entries and returns a list of `SongwritingModel` values. Models with the default trait are preferred. |
| `parse_songwriting(content, instrumental=False)` | Removes a leading thinking block and optional JSON fence, decodes the response object and validates the lyric/style strings and their limits. Returns `{"lyrics": ..., "style": ...}`. Instrumental drafts receive an empty lyric string. Invalid responses raise `ValueError`. |
| `generate_songwriting(api_key, model, draft)` | Builds a Venice chat request containing the description, optional title and duration, instrumental preference and songwriting instructions. Uses a JSON response schema when supported and returns the validated lyrics/style dictionary. Calls `POST /chat/completions`. |

The draft passed to `generate_songwriting()` requires a nonempty `description` and can include `title`, `duration` and an `instrumental` flag. Both generated fields are validated before the caller updates the Suno project. A completion that reaches the token limit raises an error.

Internal `_headers(api_key)` resolves Venice authentication and `_check_response(response)` parses HTTP failures for useful service diagnostics.

### Example — validate generated song text offline

```python
# Offline example
import json
from modules.venice_songwriting import parse_songwriting

candidate = json.dumps({
    "lyrics": "[Verse]\nMorning light\nCarry me home",
    "style": "Acoustic folk, 80 BPM, gentle piano.",
})
song = parse_songwriting(candidate)
assert song["lyrics"].startswith("[Verse]")
assert "80 BPM" in song["style"]
```

### Example — generate a custom Suno draft with Venice

The call uses paid Venice text inference. It prepares the draft only. Use the generation workflow in section 14 when ready to submit it to Suno.

```python
from modules.tts import get_venice_api_key
from modules.suno_music_project import DEFAULT_DRAFT
from modules.venice_songwriting import (
    fetch_songwriting_models, generate_songwriting,
)

api_key = get_venice_api_key()
models = fetch_songwriting_models(api_key)
model = models[0]
draft = {
    **DEFAULT_DRAFT,
    "description": "A hopeful acoustic song about starting over.",
    "title": "New Morning",
    "duration": 120,
}
song = generate_songwriting(api_key, model, draft)
draft.update(song)
draft["mode"] = "custom"
draft["venice_model"] = model.id
print(draft["lyrics"])
print(draft["style"])
```

## 16. Qt themes

Source file [modules/qt_theme.py](../modules/qt_theme.py).

`theme_palette(theme)` creates and returns a PySide6 `QPalette`. Supply `"dark"` for the dark appearance or `"light"` for the light appearance. The function also assigns disabled control colors and link, selection and tooltip colors. All 14 graphical applications use the shared palette.

After creating the File menu with `modules.qt_menus.add_quit_action`, call
`add_theme_menu(window, settings, default="dark", on_change=None)` to insert
the Light and Dark choices before Quit and restore the saved theme from the
app's `QSettings` object. The returned callable accepts a theme name, applies
the palette and updates the menu's selected action and stored preference.
The optional `on_change(theme)` callback runs after the palette changes so
custom-styled windows, rich-text documents and plot widgets can refresh
their colors. `theme_stylesheet(stylesheet, theme)` converts the existing dark
stylesheet colors to their light equivalents without changing layout rules.

### Example — use the shared palette

```python
# Offline example
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPalette
from modules.qt_theme import theme_palette

app = QApplication.instance() or QApplication([])
palette = theme_palette("dark")
app.setPalette(palette)
assert palette.color(QPalette.ColorRole.Window).name() == "#202124"
```

The theme preference is stored under `appearance/theme` in each app's own
settings. The integrated character view editor shares the Character Editor's
theme settings and updates both menus together. Audio timeline color changes
preserve waveform data, zoom, selection and playhead position, while the NLVE
timeline repaints with the selected palette.

### Keeping Qt windows on the active display

`modules.qt_window` provides shared geometry handling for every desktop entry
point. Call `fit_window_to_available_screen()` after building the interface and
restoring saved geometry. It bounds the size and position to the active
screen's available work area; pass `center=True` for a new, unsaved window. A
queued post-show pass measures native frame decorations, keeping Windows title
bars and borders inside the work area as well as the Qt client geometry.

```python
from modules.qt_window import fit_window_to_available_screen

self.build_layout()
self.restoreGeometry(saved_geometry)
fit_window_to_available_screen(self)
```

`available_screen_geometry(window, margin=16)` returns the same inset work-area
rectangle for tests or additional placement logic. Content whose minimum size
can exceed that rectangle should be placed in a resizable `QScrollArea`, with
primary actions kept outside the scrolled region when they must remain visible.

## 17. Integration, testing and maintenance

### Calling synchronous APIs from a desktop application

Create a worker that receives immutable request inputs or an isolated snapshot of its settings. Keep references to the worker until it finishes. Transfer results and errors to GUI-thread slots, and update the window's state through those slots. The `RequestWorker` and `ImageEditorWindow` methods in section 4 provide an implementation example for Venice image editing.

For local media operations, pass a cancellation event through the render pipeline. Update progress callbacks through a Qt signal when working off the event-loop thread. For an async Suno request in a dedicated worker, run the coroutine within that worker's Python event loop and relay state changes through signals.

### Combining Suno, image editing and video rendering

A music-based project can reuse the shared modules throughout the production pipeline.

1. Author a Suno draft with `generate_songwriting()` or locally supplied lyrics.
2. Record a generation with `MusicProject.new_generation()`.
3. Submit or resume it through `run_generation()`.
4. Import the completed soundtrack into a slideshow or video project.
5. Use the exported sung lyrics and `extract_vocals()` / `transcribe_words()` to produce timed subtitles.
6. Build the scene or slideshow plan. Generate missing stills or supply local images.
7. Render video and apply the soundtrack and subtitle offset using the appropriate project workflow.

The exported Suno lyrics are suitable for alignment because section tags and instruction text are removed. The audio records and images should be carried into the new project's resource folders using the project's import helpers. See the [music-video workflow](MUSIC_VIDEO_WORKFLOW.md) for the broader production sequence.

### Tests and development commands

The repository includes unit and regression tests using Python's standard `unittest` runner. Run them from the repository root after installing dependencies.

```bash
python -m unittest discover -s tests -p test_image_edit.py -v
python -m unittest discover -s tests -p test_music_video.py -v
python -m unittest discover -s tests -p test_video_project.py -v
python -m unittest discover -s tests -p test_slideshow_project.py -v
python -m unittest discover -s tests -p test_suno_music_project.py -v
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

The offscreen Qt platform allows GUI tests to run without a visible display. Media tests require the appropriate local FFmpeg tools. Test suites can mock external service calls to verify payload construction, failures, retries and output handling without incurring inference charges.

| Test module | Principal coverage |
| --- | --- |
| [test_character_editor.py](../tests/test_character_editor.py) | Three-view requests, partial generation recovery, scoped character persistence, conflict handling, theme settings and GUI image editing. |
| [test_image_edit.py](../tests/test_image_edit.py) | Model pricing, image request payloads, sequential revision handling and preservation after a failed request. |
| [test_music_video.py](../tests/test_music_video.py) | Paths, lyric timing, subtitle validation, vocal transcription recovery, cancellation and local rendering. |
| [test_video_project.py](../tests/test_video_project.py) | Project and scene helpers, file organization and character library behavior. |
| [test_video_project_image_to_video.py](../tests/test_video_project_image_to_video.py) | Image-to-video scene recurrence, opening image caching and resume behavior. |
| [test_project_wizard.py](../tests/test_project_wizard.py) | Offscreen Qt project creation, opening and renderer/media settings. |
| [test_qt_window.py](../tests/test_qt_window.py) | Oversized and off-screen geometry, centered startup placement and preservation of valid saved geometry. |
| [test_slideshow_project.py](../tests/test_slideshow_project.py) | Slideshow timeline, project resources, cached stills and local rendering. |
| [test_suno_guitar_drums.py](../tests/test_suno_guitar_drums.py) | Guitar import, resumable cover and stem extraction, credit approval, and WAV alignment with mocked Suno responses. |
| [test_suno_music_project.py](../tests/test_suno_music_project.py) | Draft validation, music project persistence, lyrics export, songwriting and resumable Suno generation. |

### Example — mock an image-edit API request

```python
# Offline example
from io import BytesIO
from unittest.mock import Mock, patch
from PIL import Image
from modules.image_edit import EditImage, edit_image

buffer = BytesIO()
Image.new("RGB", (128, 128), "green").save(buffer, format="PNG")
original = EditImage.from_bytes(buffer.getvalue())
with patch("modules.image_edit.requests.post",
           return_value=Mock(ok=True, content=original.data)) as post:
    edited = edit_image(original, "Change the garden", api_key="test")
    assert edited.format == "PNG"
    assert post.call_args.args[0].endswith("/image/edit")
    assert post.call_args.kwargs["json"]["prompt"] == "Change the garden"
```

### Maintaining this reference

When a shared module changes, update its API signatures, option defaults, record structure, side effects and relevant examples in this manual. Prefer using the existing helpers from the appropriate module when integrating a new tool. Keep module docstrings and public class and function docstrings in sync so `pydoc` remains useful alongside this manual.

For interactive operation, refer to the [repository README](../README.md) and the individual desktop user manuals in this directory.


## 18. Audio post-processing

[modules/audio_post_processing.py](../modules/audio_post_processing.py) provides
the local, non-destructive multirecording mixing pipeline for recorded and generated
audio. The shared `music_video.run_cancellable` helper executes both Demucs and
FFmpeg. NumPy scans the mixed floating-point PCM in bounded chunks to identify
the peak before conversion to a 24-bit WAV.

### Models and settings

- `STEM_MODELS` maps Demucs model names to the expected lowercase stems. The
  four-stem `htdemucs` model estimates vocals, drums, bass and other; the six-stem
  `htdemucs_6s` model also estimates guitar and piano.
- `SAMPLE_RATE` is 44100 Hz and `MAX_PEAK` is 0.95 of full scale.
- `GRAPHIC_EQ_FREQUENCIES` defines the ten graphic EQ band centers in Hz
  (31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000 and 16000).
  `GRAPHIC_EQ_GAIN_LIMIT` is 18 dB in either direction.
- `TrackSettings(gain=0, pan=0, mute=False, solo=False, noise_reduction=0,
  low_eq=0, mid_eq=0, high_eq=0, highpass=0, lowpass=22050, compression=False,
  graphic_eq=(0,)*10, graphic_eq_bypass=False)`
  is an immutable, validated set of effects. Gain is −60 to +24 dB, pan is −100
  (left) to +100 (right), noise reduction is 0–30 dB, and EQ gains are −18 to
  +18 dB. Cutoffs are in Hz. High-pass 0 and low-pass 22050 bypass those filters.
  `graphic_eq` contains ten integer gains in `GRAPHIC_EQ_FREQUENCIES` order.
  JSON arrays are converted to tuples. Set `graphic_eq_bypass=True` to bypass
  the ten peaking filters while retaining the gains. Absent graphic EQ fields
  in older project files default to flat bands with bypass disabled.
- `AudioTrack(name, path, settings=TrackSettings(), recording_id="original")` describes an immutable
  source track, with a `Path` pointing to the WAV and a recording association. Use
  `dataclasses.replace(track, settings=...)` to update controls.
- `AudioRecording(id, name, path, model=None, original_path=None)` identifies a
  copied recording, optional original-format file and its current Demucs model.
  Its `lane_name` is the stable source lane name and `stem_name(stem)` returns
  the recording-qualified stem name (`Original` and unqualified primary stem
  names remain compatible with older projects).
- `AudioProject(root, source, tracks, model="htdemucs", master_gain=0, timeline=AudioTimeline(), recordings=[])` contains
  the project folder, primary WAV, recordings, mixer tracks, timeline history and master gain (−60 to
  +24 dB). Its `project_file` property returns `root / "project.json"`.
  `source_frames` returns the primary recording duration in 44.1 kHz frames.
  `recording_list` returns every retained recording, including undone imports.
  `recording(recording_id)` looks up a recording. `active_recordings` and
  `mixer_tracks` return currently applied recordings and their mixer lanes.
  `timeline_tracks` includes grouped source references and active mixer lanes.
  `save()` atomically writes version 3 JSON with relative paths, recording
  associations, mixer settings and timeline history. `AudioProject.load(project_file)`
  accepts versions 1, 2 and 3, deriving the primary recording for old projects.
  Referenced audio files must exist within the project directory.

### Graphic EQ presets

[modules/audio_eq_presets.py](../modules/audio_eq_presets.py) defines
`BUILTIN_EQ_PRESETS`, a mapping from preset names to ten integer gains in
`GRAPHIC_EQ_FREQUENCIES` order. The names are Flat, Vocals, Drums, Bass,
Guitar, Piano, Spoken Voice and Full Mix.

`EQPresetLibrary(settings=None)` uses the Qt user settings namespace
`VeniceAI/AudioPostProcessing` by default. An optional `QSettings` instance
can provide an alternate preference store, for example in tests. Custom
preset names are trimmed, case-insensitive and stored under individual
`graphic_eq_presets/` keys, separate from project JSON.

| Method | Behavior |
| --- | --- |
| `custom_presets()` | Returns a sorted mapping of custom names to validated immutable ten-band gain tuples. |
| `save(name, gains, *, overwrite=False)` | Saves a named custom curve and returns its normalized display name. Raises `ValueError` for empty names, invalid gains, built-in names or unconfirmed replacement. |
| `delete(name)` | Removes an existing custom preset. Raises `ValueError` for built-ins or missing custom names. |

Preference access failures raise `OSError`. Applying a preset amounts to
replacing `TrackSettings.graphic_eq` with its gain tuple. Projects persist the
actual gain values and can be reopened without access to the original custom
preset library. The Qt equalizer dropdown selects a matching curve when tracks
change and sends preset updates through the live EQ change handler.

### Non-destructive timeline

[modules/audio_timeline.py](../modules/audio_timeline.py) defines the edit model
and disk-backed waveform preparation. All time ranges are integer frames at
`SAMPLE_RATE` and use an inclusive start and exclusive end. A
`TimelineEdit(kind, start, end, track=None, recording=None, origin=None)` is
an immutable operation with optional track-name or recording-ID scope. Editing
kinds are `silence`, `split` (equal start and end), `cut` (all tracks only),
`trim`, `fade_in` and `fade_out`. Global cut and trim change the shared
timeline duration. Scoped trim silences the samples outside the selection.
Placement kinds `import` and `move` identify the recording and its destination
span. `move` also carries the previous start frame in `origin`. Placement
can extend the shared timeline. A recording import enters the history at the
time of the operation, so earlier edits do not process the newly imported file.

`AudioTimeline(edits=(), cursor=0)` stores the immutable operation sequence
and the applied-operation count. `active` returns the applied prefix.
`append(edit, source_frames)` validates the operation, returns a new history
and discards superseded redo entries. `undo()` and `redo()` return histories
with adjusted cursors. `length(source_frames)` returns the edited duration,
`validate(source_frames)` validates the complete history, and
`split_points(name, source_frames, recording="original")` returns current split and placement boundaries
for a track. `changes_audio(name, recording="original")` reports whether an active edit
affects that lane's samples or timeline. `recording_bounds(recording, source_frames)`
returns the surviving recording's current span or None for an unapplied import.
`move_recording(recording, position, source_frames)` returns a history with
that recording and its stems moved to the requested frame. The project JSON stores the history and cursor under
`timeline`.

`source_frame_count(path)` probes source duration.
`materialize_audio(source, output, timeline, name, source_frames,
cancel_event=None, filters=None, *, recording="original")` decodes stereo floating-point PCM,
applies optional FFmpeg filters before edits, and writes the edited PCM in
the scratch file at `output`. `waveform_data(path, cancel_event=None,
block_size=256)` produces a `WaveformData` object with a file-backed stereo
PCM source, frame count and independent left and right peak envelopes.
Its `view(start, end, target=1500, *, channel=None)`
returns NumPy arrays of seconds and peak amplitudes for the requested frame
range, sampling the PCM at fine zoom levels. Choose channel 0 (left), 1
(right), or None for a combined envelope.

### Processing functions

| Function | Result and behavior |
| --- | --- |
| `create_project(source, parent, cancel_event=None, *, additional_sources=())` | Creates a uniquely named project from one or more supported audio files, placed at zero. Saves JSON and returns an `AudioProject`. WAVs are copied and other supported formats are retained and decoded to a stereo WAV. |
| `import_recordings(project, sources, position, cancel_event=None)` | Copies and imports a batch of audio files at an absolute 44.1 kHz timeline frame, saves atomically, and returns an updated project. Each import has a separate history operation. |
| `separate_project(project, model, cancel_event=None, *, recording_id="original")` | Invokes local Demucs for the selected recording only, replaces its mixer lanes with the new stem set and returns a saved project. Other recording groups, history and matching mixer settings are retained. |
| `active_tracks(tracks)` | Returns the tracks included in a mix. Solo restricts the mix to soloed tracks; mute takes precedence. |
| `track_filters(settings)` | Returns the FFmpeg stereo filter chain, including resampling, optional frequency cutoffs, FFT denoising, three-band EQ, nonzero graphic EQ peaking filters (unless bypassed), compression, gain and balance. |
| `graphic_eq_filters(settings, *, include_flat=False)` | Returns FFmpeg peaking filter argument strings. Include flat bands when constructing a live graph so every band can be adjusted. |
| `after_graphic_eq_filters(settings)` | Returns FFmpeg filter expressions for compression, gain and stereo balance. |
| `prepare_playback(project, parent, cancel_event=None, *, track=None, frame_range=None, enhancements=True)` | Creates a temporary `PlaybackAudio` containing disk-backed, stereo float PCM lanes. Preparatory filters and timeline edits are applied before the live graph. Pass a track for individual preview, or omit it for the audible mix. A frame range restricts the preview; false enhancements prepare a source reference. |
| `render_mix(project, output, cancel_event=None, *, frame_range=None)` | Renders audible edited tracks and master gain to a peak-protected stereo 24-bit WAV at 44.1 kHz. An optional frame range limits the output to a selection. Returns the output `Path`. Requires at least one audible track. |
| `render_track(track, output, cancel_event=None, *, project=None, frame_range=None, enhancements=True)` | Renders the individual track irrespective of mute or solo. Pass the project to include its timeline, and optionally a frame range to export a selection. Set enhancements to False for the source reference. Returns the output `Path`. |
| `export_stems(project, parent, cancel_event=None)` | Creates a uniquely named folder under an existing parent and exports every track separately; returns the folder `Path`. |
| `build_waveforms(project, directory, cancel_event=None, *, previous=None)` | Returns the original frame count and a mapping of lane names to waveform data for the edited timeline. The caller owns the scratch directory and may supply previous data to reuse unchanged lanes. |

The project-level export functions reject destinations inside the raw audio
folder. A render writes intermediates in a temporary directory and publishes
the resulting WAV only after successful completion. Peak protection attenuates
the complete render only if its sample peak exceeds 0.95. Cancel events raise
`music_video.OperationCancelled`; failed extractions and stem exports remove
their partial directories. Demucs first use may access its model repository.

### Live preview and spectrum

`PlaybackTrack(name, path, frames, settings)` describes prepared float PCM and
its effect settings. `PlaybackAudio(directory, tracks, start, end,
master_gain, enhancements)` contains the scratch directory, prepared lanes,
playable frame interval and master gain. Its `frames` property returns the
interval length. The caller owns the scratch directory until handing it to the
player.

[modules/audio_playback.py](../modules/audio_playback.py) uses PyAV 16 or later
to construct continuous FFmpeg filter graphs. `PlaybackMixer(preview)` mixes
the prepared lanes in float stereo. `read(start, count, *, loop=False)` reads and processes
`count` frames starting at the absolute PCM frame `start`, wrapping at the preview
interval when looping. `update_eq(name, settings)`
changes a lane's peaking gains through FFmpeg runtime commands. `reset()` clears
filter history at seeks or preview restarts while retaining the current gains.
Live output uses block peak protection followed by a gradual gain recovery;
exports retain full-render peak protection and source-side filter ordering.

`AudioPreviewPlayer(parent=None)` owns playback and scratch files. It uses a
small Qt `QAudioSink` buffer to apply the current EQ to successive blocks as they
are queued. Call `load(preview)` to transfer ownership of a `PlaybackAudio`, then
`play()`, `pause()`, `stop()`, `seek(position)` or `set_loop(loop)` for transport.
`position` and `frames` are relative to the playable interval and measured in
44.1 kHz frames. `playing` indicates active playback. `set_volume(volume)` adjusts
the output device from 0 to 1 and `update_eq(name, settings)` forwards band changes.
`clear()` releases the prepared preview and removes its scratch directory.
`positionChanged(int)`, `playingChanged(bool)`, `samplesReady(object)` and
`errorOccurred(str)` report playback progress, state, stereo PCM and failures.

[modules/audio_spectrum_gui.py](../modules/audio_spectrum_gui.py) provides
`spectrum_db(samples, sample_rate=SAMPLE_RATE)`, which accepts a stereo frame
array and returns FFT frequency and combined stereo amplitude arrays in Hz and
dBFS. `PlaybackSpectrum(parent=None)` displays an 8192-frame Hann-windowed FFT
at up to 20 updates per second with a logarithmic frequency axis. Connect
`samplesReady` to `append_samples(samples)` and call `reset()` at transport
discontinuities to clear old samples.

### Example — remix an existing WAV

```python
from dataclasses import replace
from pathlib import Path
from modules.audio_post_processing import (
    TrackSettings, create_project, import_recordings, separate_project, render_mix, export_stems,
)
from modules.audio_timeline import TimelineEdit, SAMPLE_RATE

project = create_project("demo.wav", Path("."))
project = separate_project(project, "htdemucs")
vocals = project.tracks[0]
project.tracks[0] = replace(vocals, settings=TrackSettings(
    gain=3, noise_reduction=6, highpass=80, mid_eq=2, compression=True,
    graphic_eq=(-3, -2, 0, 0, 0, 1, 2, 1, 0, 0),
))
project.master_gain = -2
project.timeline = project.timeline.append(
    TimelineEdit("silence", 0, SAMPLE_RATE, "Vocals"), project.source_frames
)
project = import_recordings(project, ["backing.flac"], 2 * SAMPLE_RATE)
backing = project.active_recordings[-1]
project.timeline = project.timeline.move_recording(backing.id, 3 * SAMPLE_RATE, project.source_frames)
project = separate_project(project, "htdemucs", recording_id=backing.id)
project.save()
render_mix(project, project.root / "remix.wav")
export_stems(project, project.root)
```

### Qt integration

[modules/audio_post_processing_gui.py](../modules/audio_post_processing_gui.py)
defines `AudioWorker(operation, parent=None)`, a QThread whose operation
receives a cancel event. `succeeded(object)` returns the operation result and
`failed(str)` reports errors; `cancel()` sets the event. The
`AudioPostProcessingWindow()` coordinates recording imports and placement, per-recording
stem extraction, waveform workers, mixer controls, the graphic equalizer tab,
timeline edits and `AudioPreviewPlayer`. Graphic EQ controls select the same
mixer track, update its immutable `TrackSettings` through the normal mixer
change handler and pass new band gains to the playing preview.
The File menu actions share the window's existing new, open and save handlers
and their enabled states. Quit uses the window's normal close event. The Help
menu opens the About dialog with the author credit.
`AudioTimelineWidget(parent=None)` in
[modules/audio_timeline_gui.py](../modules/audio_timeline_gui.py) uses PyQtGraph
for grouped stereo waveforms, synchronized zoom, playhead and selection overlays. Its
`set_waveforms(project, source_frames, data, visible_range=None)` displays
the prepared lanes, while `set_cursor(frame)` and `set_selection(selection)`
update the timeline. Signals report seeks, track selection and mute/solo,
editing commands, undo/redo, and selection playback/export. The window's
`closeEvent(event)`
requests cancellation for a pending job and checks for unsaved project edits.
`main()` starts the desktop application.

The [Audio Post-Processing user manual](venice-ai-audio-post-processing-user-manual.md)
covers the complete interactive workflow. The regression tests use synthetic
WAV fixtures and mocked Demucs output, with actual FFmpeg filtering, mixing and
export.

## 19. Non-linear video editing

Source files [modules/video_editor.py](../modules/video_editor.py) and
[modules/video_editor_gui.py](../modules/video_editor_gui.py).

The headless editor module stores all clip positions and source intervals
as integer frames at `FPS = 30`. `seconds_to_frames(seconds)` validates a
nonnegative finite time and rounds it to the nearest frame. FFmpeg renders
the picture in segments, then concatenates those segments, mixes audio
at 48 kHz, and burns subtitles using the shared `music_video` helpers.
There are no service calls.

### Data model

- `Asset(path, kind, frames=0, video_stream=None, audio_stream=None, channels=0, id=...)`
  is a frozen record for a source file. `kind` is `"video"`, `"still"` or
  `"audio"`. `frames` is the usable source length for timed media. Stream
  indices refer to FFprobe stream indices. `name` is the source filename.
  Use `probe_asset(path) -> Asset` to inspect and validate a local file.
- `Track(kind, name, enabled=True, id=..., gain_db=0.0, balance=0.0)` is a
  frozen lane record. Supported kinds are `"video"`, `"still"`, `"audio"`
  and `"subtitle"`. Track order controls visual priority. Gain and stereo
  balance apply to video and audio lanes (−60 to +12 dB, −100 to +100%).
  `track_channel_gains(track)` returns the left/right linear multipliers.
- `Clip(track_id, start, duration, asset_id="", source_in=0, text="", color="#171f30", effect="None", gain_db=0.0, use_audio=True, id=..., fade_in_frames=0, fade_out_frames=0, reverb_mix=0.0, reverb_decay=1.2)`
  is a frozen clip record. `end` is the exclusive timeline end. An empty
  `asset_id` indicates a generated color, title or subtitle depending on the
  track kind and text. `EFFECTS` maps supported effect names to FFmpeg
  filters. `use_audio` controls source sound from a timed asset. Fades are
  nonnegative whole frames bounded by the clip duration; reverb mix is
  0–100 percent and decay is 0.1–5 seconds. Audio effects require a source
  audio stream and are bypassed if `use_audio` is false. Version 1 documents
  lacking the new fields load with neutral defaults.
- `VideoEditorProject(assets=..., tracks=..., clips=..., width=1920, height=1080)`
  contains the media bin, ordered tracks, placed clips and render dimensions.
  Its `duration` property returns the maximum exclusive clip end.

All record IDs default to unique UUID strings. The project methods are:

| Method | Behavior |
| --- | --- |
| `asset(asset_id)`, `track(track_id)`, `clip(clip_id)` | Look up records by ID. Asset and clip lookups return `None` if absent. Track lookup raises `StopIteration` for an unknown ID. |
| `clip_name(clip)`, `track_end(track_id)` | Return the display label or the end of a track in frames. |
| `add_asset(asset) -> Asset` | Register a source; reuse an existing entry with the same path. |
| `add_track(kind, name) -> Track` | Create a lane above the existing lanes of that media type. |
| `put_clip(clip)` | Insert or replace by clip ID, rejecting incompatible lanes, out-of-source trims, invalid properties and same-lane overlaps. |
| `split(clip_id, frame) -> Clip` | Divide an interior clip interval, returning the new right-hand clip. |
| `ripple_cut(start, end)` | Remove a half-open frame interval from all tracks, preserving the source offsets of surviving pieces and shifting subsequent clips. |
| `import_subtitles(path, track_id, offset=0)` | Parse a UTF-8 SRT and insert its cues at the requested frame offset. The operation rolls back if any cue conflicts. |
| `validate()` | Validate dimensions, IDs, track types, source trims and non-overlapping lane intervals. |
| `save(path)`, `load(path) -> VideoEditorProject` | Atomically save and read a version 1 `venice-nlve` JSON project. Source paths inside the project directory are stored relative to it. |

### Local rendering

`render_project(project, output, cancel=None, progress=None, *, preview=False) -> Path`
validates the timeline and exports an MP4 to the destination. It requires
FFmpeg with libx264 and libass. Disabled tracks do not contribute picture,
audio or text. Picture gaps render black, audio gaps are silent, and the
highest active visual lane determines the picture. Audio from video and
audio clips is converted to stereo and mixed with a peak limiter. Subtitles
from active tracks combine into timed cues.

Set `preview=True` to produce a smaller composition MP4 using quicker encoder
settings. `preview_size(project)` returns the even, aspect-preserving dimensions
within 640 × 360. `audio_mix_inputs(project, clips, *, silence_input, limit, apply_track_mix=True, ffmpeg=None)`
returns additional FFmpeg inputs and a sample-aligned stereo filter graph.
It applies convolution reverb with a deterministic decaying room impulse,
then fades and clip gain, then track gain and balance, before the mix.
Pass `apply_track_mix=False` to prepare audio for live faders. `limit=True`
enables the final-mix limiter. The optional FFmpeg executable selects
convolution-filter options for the installed build. Pass a `threading.Event` to cancel with
`OperationCancelled`, and a callable receiving a status string for progress
updates. Export publishes atomically from a temporary file only after
successful completion.

```python
from modules.video_editor import Clip, VideoEditorProject, probe_asset, render_project

project = VideoEditorProject(width=1280, height=720)
video = project.add_asset(probe_asset("scene.mp4"))
audio = project.add_asset(probe_asset("music.wav"))
subtitle_track, video_track, still_track, audio_track, _ = project.tracks

project.put_clip(Clip(still_track.id, 0, 90, text="My film", color="#25405d"))
project.put_clip(Clip(video_track.id, 90, video.frames, video.id))
project.put_clip(Clip(audio_track.id, 0, min(audio.frames, project.duration), audio.id))
project.put_clip(Clip(subtitle_track.id, 90, min(60, video.frames), text="Opening scene"))
project.save("film.nlve.json")
render_project(project, "film.mp4")
```

### Qt workspace

`VideoEditorWindow` is the standalone `QMainWindow` with a media bin,
program preview, track controls, and clip properties. It commits edits
through validated project copies for session undo and redo. `TimelineWidget`
draws the track ruler, clip rectangles and playhead. Its
`selection_changed(clip_id, track_id)`, `seek_requested(frame)`,
`move_requested(clip_id, track_id, start)`, `edit_requested(clip_id)`,
`track_toggle_requested(track_id)`, and `track_solo_requested(track_id)`
signals request operations from the window. `refresh(project, clip_id,
track_id, playhead, solo_track="")` updates the painted state and `set_zoom(scale)` sets
horizontal pixels per second.

`ClipDialog(project, kinds, playhead, selected_track, *, asset=None,
clip=None, generated="", parent=None)` edits clip properties. A successful
dialog provides the validated `result_clip`, including audio fades and reverb.
`MixerChannel(track, parent=None)` provides volume and balance sliders and
spin boxes, emitting `mix_changed(track_id, gain_db, balance)`.
`set_track(track)` refreshes saved values without emitting an edit. The
Audio Mixer dock keeps these controls available during playback. `RenderWorker(project, output,
preview, parent=None)` is a cancellable QThread with a `progress(str)`
signal, a cancellation event, and `result` or `error` on completion.
`PreviewScreen.show_frame(frame)` presents a Pillow RGB image with its
aspect ratio preserved; `clear_frame(message)` resets the display.
`RenderWorker` returns a `TrackPreview` when preparing an interactive
preview and a `Path` for final MP4 rendering. `main()` starts the Qt application.

### Live track preview

[modules/video_editor_preview.py](../modules/video_editor_preview.py) uses
PyAV, Pillow, NumPy and Qt's QAudioSink for interactive playback.

- `prepare_track_preview(project, directory, cancel=None, progress=None)`
  prepares a `TrackPreview` with picture proxies, caption masks and
  sample-aligned stereo float PCM for all available lanes. The destination
  directory must not already exist. It is removed on cancellation or error.
- `TrackPreview.reusable_for(project)` allows enable-state, track gain and balance, name and track order changes
  while media, clips, track IDs and output dimensions match.
- `active_track_ids(project, solo_track="")` selects enabled lanes or the
  single temporarily soloed lane, including a disabled lane.
- `PreviewPictureReader.frame(project, position, active)` decodes the highest
  active picture and stacks enabled caption overlays in track order. Call
  `close()` to release the decoder.
- `PreviewAudioMixer.read(start, count, active)` returns a peak-protected
  stereo float block at 48 kHz for the selected audio lanes.
  `update_tracks(project)` updates live channel gain and balance;
  `reset()` clears limiter history.
- `LivePreviewPlayer.load(prepared, project, position, solo_track="")`
  takes ownership of the prepared media and silently displays the requested
  frame. `play()`, `pause()`, `seek(frame)`, `clear()` control transport
  and release resources. `update_tracks(project, solo_track="")` switches
  picture, captions, track faders and subsequent audio blocks without restarting the
  playhead. `frameReady(object)`, `positionChanged(int)`,
  `playingChanged(bool)`, `errorOccurred(str)` and `warningOccurred(str)`
  provide UI updates. Solo is a window-session state and is excluded from saved
  project files and the final renderer.

See the [Non-linear Video Editor user manual](venice-ai-nlve-user-manual.md)
for the normal interactive workflow.

## 20. Production projects

`modules.production_project` stores a version 1 `venice-production` manifest
named `project.venice-suite.json`. It indexes native Audio Post-Processing
projects, copied generation lyrics and versioned mix WAVs. Paths in the manifest
are relative to the production root. Each mix has a native NLVE timeline in that
root so the existing NLVE serializer writes relative asset paths. Publishing
uses a lock with a fresh manifest read to preserve concurrent updates.

| Interface | Behavior |
| --- | --- |
| `read_suno_takes(file) -> list[SunoTake]` | Read a Suno manifest without editing it. Each take has the Suno clip ID, generation number, take number, title, local audio path, and matching untimed lyrics. |
| `ProductionProject.create(parent, name)`, `ProductionProject.load(file)` | Create a new production folder or read and validate an existing manifest. `takes` and `mixes` expose the saved records. |
| `import_take(source, cancel=None) -> ProductionTake` | Copy a downloaded `SunoTake` into an editable native audio project and save any lyrics. |
| `audio_document(take) -> Path`, `lyrics_text(take) -> str` | Resolve a saved take's native document and read the copied lyrics. |
| `publish_mix(take_id, cancel=None) -> ProductionMix` | Render the saved audio project and append a numbered WAV revision with a stable ID. |
| `timeline_document(mix_id) -> Path` | Resolve or create an NLVE document seeded with that WAV at frame zero. |
| `import_editor_media(root, source, *, kind=None) -> Asset` | Probe media, optionally enforce its type for relinking, and copy external sources into the production. |
| `owned_path(root, relative) -> Path` | Resolve a path inside the production boundary, rejecting absolute paths, traversal and links that escape it. |

The optional cancellation argument is a `threading.Event`. The production
window runs audio imports and mix publications off the Qt event loop.

```python
from modules.production_project import ProductionProject, read_suno_takes
from modules.video_editor import VideoEditorProject, render_project

project = ProductionProject.create("/path/to/parent", "Northern Lights Film")
downloaded = read_suno_takes("/path/to/Northern-Lights.suno-music-project.json")
take = project.import_take(downloaded[0])
audio_file = project.audio_document(take)  # Open in Audio Post-Processing to edit.
mix = project.publish_mix(take.id)
document = project.timeline_document(mix.id)
timeline = VideoEditorProject.load(document)
# Add and save visuals and caption clips in NLVE, or render the audio over black.
render_project(timeline, project.root / "exports" / "preview.mp4")
```

The desktop entry point is `python venice-ai-production.py [production-manifest]`.
`AudioPostProcessingWindow(project_path=None)` and
`VideoEditorWindow(project_path=None, *, production_root=None, lyrics_path=None)`
can open native
documents on startup. The NLVE entry point accepts a native timeline path and
`--production-root` for production-managed imports and `--lyrics` for the
optional production lyrics file. See
the [Production Project user manual](venice-ai-production-user-manual.md).

## 21. Image to Text

Import the synchronous service functions from
[modules.image_to_text](../modules/image_to_text.py). They are usable without
Qt. For a desktop interface, use
`modules.image_to_text_gui.ImageToTextWindow()` with a running `QApplication`.
`open_image(path, *, remember_source=True)` loads and previews the source, resets the previous
description, and persists the directory in `QSettings("VeniceAI", "ImageToText")`
under `paths/input` when `remember_source` is true. Invalid images raise an error without replacing the open
image or its saved directory. Successful text exports persist `paths/output`
in the same settings when working outside a project. Each value is an independent absolute directory path.
The main preview accepts a single local PNG, JPEG, or WebP file from Qt drag and
drop while a project is open and idle. The drop handler uses `open_image(path)`
and a copy drop action. Project archival and source removal occur after a
successful description.
The desktop prompt library stores each custom prompt under `prompts/custom/`
in the same settings, using the hexadecimal encoding of the case-folded
UTF-8 name as its key. Each value is a map containing the display `name` and
the full multiline `text`. Prompt names are unique regardless of case.
The description display font is stored under `appearance/description_font`
as a `QFont.toString()` value. The GUI restores it to the main, history, and
directory catalog description widgets and updates them through Settings → Description Font.

The optional [modules.image_to_text_project](../modules/image_to_text_project.py)
project API uses a version 1 `project.venice-image-to-text-project.json` manifest
in a named directory created beneath the selected parent directory. The name
entered in the New Project dialog becomes the project name, and
`images/` and `descriptions/` contain numbered project-named assets. New images
use the filename `<project>-<image number>-r01.<extension>` and story exports
use `<project>-<description number>.txt`. Existing image paths without the
revision suffix remain valid. The manifest
stores image numbers, original filenames, SHA-256 digests and relative paths,
plus description numbers, image references, prompts, model IDs, token limits,
`ImageDescription` values and exported text paths (which may be empty in older projects). The entire directory
can be relocated without changing its links. Project writes use a lock and an
atomic JSON update. The original image is removed only after its exact bytes,
numbered UTF-8 story file, and description record have been saved successfully.

The optional `settings` object in the version 1 manifest contains the current
`ProjectSettings(model, max_tokens, prompt, model_name="")`. The GUI initializes
these settings when creating a project, saves them explicitly through Save Project,
and records the request settings after a successful description. For older
manifests without `settings`, the last generated description supplies the values
when available.

| Project API | Behavior |
| --- | --- |
| `ImageToTextProject.create(directory, name=None, *, settings=None)` | Create the named project folder beneath an existing parent, immediately including the manifest and resource directories. With `name=None`, initialize the supplied existing directory. Existing projects are protected from replacement. |
| `ImageToTextProject.load(directory)` | Load and validate the manifest and internal file references. |
| `project.save(settings=None)` | Atomically save the `ProjectSettings` and existing history and restore missing description files. |
| `project.restore_missing_descriptions()` | Restore missing or previously unexported story files from recorded descriptions, preserve existing text files, and return the number of files restored. The GUI invokes this on project open. |
| `project.save_as(directory, name, *, settings=None)` | Create an independent named copy of a project with recorded images, descriptions, and text exports. Keep the record numbers and rename assets and relative links for the copy. Return the new `ImageToTextProject`. |
| `project.record_description(source, image, result, *, prompt, model, max_tokens, model_name="")` | Archive an `EditImage` snapshot, automatically create a numbered story TXT file, record an `ImageDescription`, and update the project settings. Return `(ProjectImage, ProjectDescription, warning)` where the warning describes any retained or changed original. |
| `project.image_path(image)` | Resolve a `ProjectImage` within the project image directory. |
| `project.story_name(description)` | Return the numbered story name for its generated or exported description. |
| `project.export_description(number)` | Save a generated record to a numbered UTF-8 TXT file in `descriptions/`, returning its path and preserving existing unrelated files. |

`paths/project` remembers the parent directory used by the project's directory chooser.
The GUI persists the selected model ID, display name, and completion token
limit in `generation/model`, `generation/model_name`, and `generation/max_tokens`.
Opening a project restores its saved instructions, model ID and token limit.
Model refresh replaces the temporary saved-model
entry with current catalog pricing and falls back to the default model if the
saved model is unavailable.

The [modules.image_catalog](../modules/image_catalog.py) module manages folder
cataloging independently of project manifests. `CatalogSuggestion` is an
immutable dataclass containing `source` (`Path`), `filename` and `description`
(strings), `sha256` (the digest of the submitted image), and `model` (model ID).
Constants `CATALOG_PROMPT` and `DATABASE_NAME` define the structured vision
instruction and the default SQLite filename, respectively.

| Directory catalog API | Behavior |
| --- | --- |
| `scan_directory(directory)` | Return a sorted tuple of absolute image paths directly inside the directory. Accept PNG, JPEG, and WebP paths; skip symlinks and subdirectories; reject directories inside Image to Text projects. |
| `suggest_image(source, *, model=DEFAULT_MODEL, api_key=None, max_tokens=DEFAULT_MAX_TOKENS)` | Load one supported image and send `CATALOG_PROMPT` through `describe_image`. Parse the JSON filename and description, sanitize the proposed name, preserve its extension, and return a `CatalogSuggestion`. Reject incomplete or invalid responses with `ImageToTextError`. |
| `unique_suggestion(suggestion, occupied)` | Return a new `CatalogSuggestion` with a numbered filename suffix if its proposed name conflicts with the iterable of occupied filenames. |
| `apply_catalog(directory, suggestions)` | Validate approved suggestions, check the submitted image digests and filename collisions, rename files exclusively, and commit the SQLite records. Return the database `Path`. Roll back changes on errors. |

The catalog database is `image-descriptions.sqlite3` with the table
`image_descriptions(image_path TEXT PRIMARY KEY, original_name TEXT,
description TEXT, model TEXT, sha256 TEXT, updated_at TEXT)`. `image_path` is
the current filename relative to the database directory. Applying a new
suggestion to a cataloged file replaces its old path and description record.
SQLite writers use an immediate transaction. Exclusive renames use Linux
`renameat2` with `RENAME_NOREPLACE`, Windows `os.rename`, or exclusive hard-link
creation followed by removal of the old filename where needed.
The `ImageCatalogWidget` in `modules.image_catalog_gui` runs vision requests
sequentially in a Qt worker and shares the main window's current model, key,
and token limit. The review panel displays the submitted image's SHA-256 digest
as a read-only, copyable fingerprint that persists across edits and renames.
It remembers its scan directory in `paths/catalog` and holds
unapplied review rows in memory.

| API | Behavior |
| --- | --- |
| `load_image(path)` | Load a local PNG, JPEG, or WebP into an `EditImage`. Raises `OSError` for file errors and `ValueError` for unsupported, invalid, or oversized images. |
| `fetch_vision_models(*, api_key=None)` | GET `/models?type=text` and return online vision-enabled models as a list of `VisionModel` values. Each contains `model_id`, `name`, and optional USD rates `input_price` and `output_price` per million tokens. |
| `estimate_cost(model, image, prompt=DEFAULT_PROMPT, *, max_tokens=DEFAULT_MAX_TOKENS)` | Return `(estimated_usd, estimated_input_tokens)` or `None` if pricing is missing. The image approximation uses one token per 32×32 pixel patch, plus prompt tokens. The output estimate uses the full completion limit. |
| `format_estimate(estimate, max_tokens)` | Format an estimate or missing-price message for display. |
| `describe_image(image, prompt=DEFAULT_PROMPT, *, model=DEFAULT_MODEL, api_key=None, max_tokens=DEFAULT_MAX_TOKENS)` | Send one `EditImage` as an inline data URL to `POST /chat/completions`. Return an `ImageDescription` with `text`, `truncated`, and optional `billed_usd` and `billed_diem` fields. `billing_summary()` formats the reported charge. |
| `main(argv=None)` | Run CLI model listing, cost estimation, or image description and return an exit status. |

`DEFAULT_MODEL` is `venice-uncensored-1-2` and `DEFAULT_MAX_TOKENS` is 1024.
The client reads the explicit key or uses the shared `get_venice_api_key()`
lookup. Request and response errors raise `ImageToTextError`. The model
lookup and local estimate do not upload an image. `describe_image()` makes
a billable request. The desktop app runs both network operations in a worker
thread.

```python
from modules.image_to_text import DEFAULT_MODEL, describe_image, estimate_cost, fetch_vision_models, load_image

image = load_image("reference.png")
models = fetch_vision_models()
model = next(model for model in models if model.model_id == DEFAULT_MODEL)
prompt = "Write one sentence of alt text for this image."
print(estimate_cost(model, image, prompt))
result = describe_image(image, prompt, model=model.model_id)
print(result.text)
```

See the [Image to Text user manual](venice-ai-image-to-text-user-manual.md)
for desktop and CLI usage.
