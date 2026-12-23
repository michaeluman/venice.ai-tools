# Venice.ai Tools

<p align="center">
  <img src="images/logos/venice/venice-tile-32.png" alt="Venice AI logo" height="32">
  &nbsp;&nbsp;&nbsp;&nbsp;
  <img src="images/logos/suno/suno-tile-32.png" alt="Suno logo" height="32">
</p>

Desktop tools and small Python utilities for creating text, images, video, and speech with the [Venice.ai API](https://venice.ai/).
The collection also includes music generation with [Suno](https://suno.com/).

The project is intended for prompt engineers who want a fast way to iterate on generations and for developers who want practical examples of Venice API integration, live model discovery, background requests, cost estimation, file export, and media post-processing.

The repository is available on GitHub at [muman613/venice.ai-tools](https://github.com/muman613/venice.ai-tools).

## License

The original software and documentation are licensed under the GNU Lesser
General Public License, version 3 only (`LGPL-3.0-only`). See the [license](LICENSE),
the [incorporated GPLv3 terms](COPYING.GPL), and the [copyright notice](NOTICE).
You may use, modify, and redistribute the software, including commercially,
subject to the license terms. Independent applications may use the shared
modules under other licenses if they satisfy the LGPL's conditions.
Third-party materials retain their respective licenses and rights.

## Included tools

| Tool | Installed command | Purpose |
| --- | --- | --- |
| Production Project | `venice-ai-production` | Import a Suno take and its lyrics, publish Audio Post-Processing mixes, and open portable NLVE timelines. |
| Story Writer | `venice-ai-story-writer` | Write and revise long-form Markdown with Venice chat models. |
| Image Generator | `venice-ai-image` | Generate image variants with model-aware dimensions, styles, and parameters. |
| Image Editor | `venice-ai-image-edit` | Compare an original image with successive prompt-driven edits and export revisions. |
| Image to Text | `venice-ai-image-to-text` | Describe images with Venice vision models, organize stories in projects, and review batch filenames and descriptions for a SQLite image catalog. |
| Character Editor | `venice-ai-character-editor` | Manage global and project-local characters, generate matching front, side and back views from text or reference images, and refine each image. |
| Video Generator | `venice-ai-video` | Build variable-length image-to-video or text-to-video projects from sequential clips. |
| Video Project Builder | `venice-ai-video-project` | Build music videos with reusable scenes, vocal isolation, lyric SRT timing, title cards, previews, and captioned renders. |
| Music Slideshow | `venice-ai-slideshow-project` | Turn WAV or MP3 soundtracks into still-image videos with reusable character references, FFmpeg transitions, title cards, and timed lyrics. |
| Non-linear Video Editor (NLVE) | `venice-ai-nlve` | Assemble video, still images, mono and stereo audio, title cards and subtitles on a multitrack timeline, mix tracks with live volume and balance, apply clip fades and reverb, and render MP4. |
| Suno Music Project | `suno-ai-music-project` | Draft lyrics and music styles with Venice text models, generate songs with Suno, and maintain a portable music project. |
| Suno Library CLI | `suno-library` | Search your songs, export metadata and lyrics, check download credits, download MP3/WAV files, and play saved tracks. |
| Audio Post-Processing | `venice-ai-audio-post-processing` | Import and position multiple recordings, isolate stems per recording, edit stereo waveforms, remix tracks and export audio. |
| Classic Video Generator | `venice-ai-video-classic` | Build a fixed one-minute video from four Wan 2.7 image-to-video clips. |
| Text to Speech | `venice-ai-tts` | Queue TXT and HTML documents for conversion to MP3. |
| Model Listing Helper | `list-models` | Print model metadata matching Wan 2.7 from the Venice models endpoint. |

For Python integration, reusable module APIs and example code, see the
[Programming User Manual](docs/Programming%20User%20Manual.md).

## Requirements

- Python 3.10 or newer
- A Venice.ai API key for Venice tools and the optional Suno songwriting feature
- A Suno account for music generation in the Suno Music Project
- FFmpeg and FFprobe on `PATH` for video and local audio processing (FFmpeg 4.4 or newer for the slideshow transition effects)
- A desktop environment capable of running PySide6 applications

Install FFmpeg and Python's virtual environment support on Ubuntu or Debian.
Install Tkinter (`python3-tk`) if you plan to use the graphical installer.

```bash
sudo apt install ffmpeg python3-venv python3-tk
```

## Installation

### Install from a Debian package

On Ubuntu or Debian, install the `venice-ai-tools` package with APT.
To build the package from this repository, run the following commands.

```bash
python3 build-deb.py
sudo apt install ./dist/venice-ai-tools_0.1.0_all.deb
```

APT installs all applications, their system dependencies and the Python
packages in `requirements.txt` automatically. The Python packages are installed
into a private system-wide environment under `/var/lib/venice-ai-tools` during
package configuration. Allow an internet connection and several gigabytes of
disk space for downloading and installing the dependencies. When APT finishes,
all graphical tools are available from the applications menu and all commands
are available in `/usr/bin`. Every Linux user can launch the tools immediately.

See the [Linux installer user manual](docs/linux-installer-user-manual.md) for
package building, installation and upgrade instructions.

### Install for the current Linux user

```bash
git clone https://github.com/muman613/venice.ai-tools.git
cd venice.ai-tools
python3 install.py --gui
```

![Graphical Linux installer](images/installer/installation.png)

Choose an installation directory and select **Install / Update**. The installer
shows live progress and logs in the Tkinter window. You can also run
`python3 install.py` to enter a directory in the terminal or press Enter to
accept the default. Both modes default to `~/.local/share/venice-ai-tools`
(under `$XDG_DATA_HOME` when set). The installer
copies the applications and shared modules and installs `requirements.txt`
in a private Python environment. The license texts and copyright notice are
included in the installed `current/app` directory. Allow time and disk space
for the PyTorch and Qt downloads. The installer runs with your regular user account.

Open a new Bash terminal to use the commands listed above. For example, run
`venice-ai-video-project` or `suno-library --help` from any directory. To use the
commands in your existing terminal, run the shell command printed by the installer.
In the graphical installer this command appears in the installation log.

Find the graphical tools by name in your applications menu. Each entry has
a Venice or Suno icon. If your desktop has a configured Desktop folder, the
installer also places executable shortcuts there and marks them trusted when
the desktop supports GIO metadata, including Ubuntu's GNOME desktop. The
installer refreshes the application menu database when the utility is available.
If your desktop still requests approval, right-click a shortcut and select
**Allow Launching** before its first use.
Configure your Venice key or Suno authorization using the instructions below
or in the application.

To supply the destination directly, run
`python3 install.py --destination "$HOME/Applications/Venice AI Tools"`.
Add `--gui` to open the graphical installer with that directory pre-filled.
To update, update your checkout and rerun the installer with the same
destination. Open applications keep their existing Python environment during
the upgrade, and new launches use the updated release. The installer reclaims
unused older releases on a subsequent installation or upgrade.

### Run from a source checkout

For development, create and activate a virtual environment from the
repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

From the checkout, use `python <command>.py` for each command below. The shared
requirements include Suno's MCP client, Demucs for vocal and
instrument separation, and faster-whisper for transcription.

## Automated tests

The [CI workflow](.github/workflows/ci.yml) runs the complete test suite when a pull request targeting `main` is opened, reopened, or updated with new commits. It uses Python 3.10 on Ubuntu with FFmpeg and headless Qt. Results are available on the pull request's Checks tab and in the repository's [Actions tab](https://github.com/muman613/venice.ai-tools/actions).

After installing the dependencies in your virtual environment, run the same test suite locally from the repository root:

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

## Desktop menus and window sizing

Every graphical suite application has a **File → Quit** command with the native
platform shortcut (`Ctrl+Q` on Linux and Windows, `Cmd+Q` on macOS) and a
**Help → About…** dialog with an application description and author credit for
Michael Uman. Use **View → Toggle Full Screen** (`F11`) to enter or leave
full-screen mode. Choose **File → Theme → Light** or **Dark** to switch the
appearance immediately. Each application remembers its selected theme for
future launches. Project editors include **New Project** and **Open Project**
commands in the File menu (or their production-specific equivalents). The
Character Editor opens an existing project's library and creates new characters.
For production-managed NLVE timelines, create or select timelines in the
Production Project window.

[View the File, View and Help menus of all 14 desktop applications](images/suite-menus.png).

[Compare the Light and Dark themes across the suite](images/suite-themes.png).

![About dialog with the application description and Michael Uman author credit](images/suite-about.png)

Every desktop application bounds and centers its initial window within the
current display's available work area. If a saved window position came from a
larger or disconnected monitor, the application reduces and repositions it so
the title bar and controls remain reachable. Content-heavy editors expose
scrollbars on constrained displays while retaining their normal layout on
larger screens.

## API key configuration

Export the API key before starting a tool:

```bash
export VENICE_API_KEY="your-api-key"
```

This method works with every Venice entry point and the Suno Music Project's songwriting feature. The Story Writer, Image Generator, Image Editor, Image to Text, Character Editor, Text-to-Speech tool, and Suno Music Project can also read `VENICE_API_KEY` from a local `.env` or `venice.env` file:

```dotenv
VENICE_API_KEY="your-api-key"
```

The video applications ask for a key at startup when `VENICE_API_KEY` is not present in the process environment. Keep local key files out of version control and never commit an API key.

## Production Project

Start the production manager with `venice-ai-production`. Choose
**File → New Production…** and **Import Suno Take…** to copy a downloaded
Suno take and its generation lyrics into a portable folder. Open Audio
Post-Processing, save your edits, and select **Publish Saved Mix** in the
production window. Choose a published mix with **Open NLVE Timeline** to add
visuals and subtitles and render an MP4.

Open `project.venice-suite.json` to return to the production after moving its
whole folder. Each published WAV keeps its own editable timeline. This
workflow uses local files and requires FFmpeg and FFprobe. See the
[Production Project user manual](docs/venice-ai-production-user-manual.md).

## Story Writer

<p align="center">
  <img src="images/story-writer.png" alt="Venice AI Story Writer" width="75%">
</p>

Start the application:

```bash
venice-ai-story-writer
```

Use the Story Writer to develop prompts and produce long-form Markdown:

1. Choose a chat model. Select **Refresh Models** to retrieve the current uncensored text models and their pricing metadata from Venice.
2. Set **Max tokens** to limit the size of the response.
3. Choose a genre. Select **None** to send your prompt and any prior turns without the app's system prompt. Select **Edit Genres** to add, change, or delete reusable genre instructions.
4. Enter a request and select **Send**, or press `Ctrl+Enter`. You can drop UTF-8 `.txt` and `.md` files into **Request** to append their contents. Markdown files are converted to plain text.
5. Revise the request and send it again to continue the in-memory conversation.
6. Save the latest response as TXT, Markdown, or HTML, or export all session prompts and responses as Markdown.
7. To create an MP3 narration of the latest response, choose a speech model and voice, then select **Save Audio** and choose an output file.

The cost line estimates the next request's maximum USD cost from live model pricing. Input tokens are approximated locally and output cost is calculated from the selected maximum token count, so the actual cost may be lower.

The prompt remains in the editor after generation to make iteration easier. **Clear Prompt** asks for confirmation and removes only the current prompt text while preserving the session context. **Clear Response** asks for confirmation and removes the visible response and all in-memory prompt/response context. Session context is not saved automatically.

Custom genres are stored in a JSON file beside the application's platform settings file. Successful save and export locations are remembered between runs.

Story audio uses the same chunked Venice text-to-speech implementation as the standalone TTS tool. Markdown formatting is removed before narration, and conversion runs in the background so the window remains responsive. The selected speech model and voice are remembered between runs.

## Image Generator

<p align="center">
  <img src="images/image-generator.png" alt="Venice AI Image Generator" width="75%">
</p>

Start the application:

```bash
venice-ai-image
```

The application loads current image models and Venice style presets when an API key is available. To generate an image:

1. Select a model or enter a model ID. Use **Refresh** to reload models, pricing, and style presets.
2. Choose an output directory and filename prefix.
3. Enter the main prompt and, if needed, a negative prompt.
4. Select the sizing mode required by the model:
   - **Size** sends explicit width and height values.
   - **Aspect ratio** sends an aspect ratio such as `16:9` or `9:16`.
   - **Res + aspect** sends a resolution tier (`1K`, `2K`, or `4K`) and an aspect ratio.
5. Configure the output format, quality, number of variants, inference steps, CFG scale, and seed.
6. Optionally enable safe mode, watermark hiding, prompt enhancement, EXIF metadata, or a PNG description.
7. Select **Generate Image**.

The generated-file list can contain up to four variants. Select a file to preview it and inspect embedded metadata, or double-click it to open it with the system image viewer.

When pricing metadata is available, the tool estimates the total request cost for the selected model, size, quality, and variant count. Each completed request is appended to `venice-image-gen.log` in the output directory with its parameters, estimated cost, generated paths, and any enhanced prompt returned by Venice.

Use the **Prompt** menu to save a complete prompt configuration as JSON, save the prompt text as TXT, or load either format. Window layout, generation controls, and recently used directories are persisted between runs.

Use **File → New Project…** to create an image project JSON file with the current destination directory and filename prefix. If no output directory is selected, the new project's folder is used. **Save Project As…** saves a copy, **Open Project…** applies saved settings, and **Close Project** restores the standalone output settings.

To edit an image, select a model labeled **Image-to-image**. Use **Add Images…** to attach local files and **Add Character…** to pick from the global character library. Character descriptions are included in the edit prompt, and characters with an image contribute a reference. The request needs at least one image. Drag entries to reorder them so the first image is the base image. The model determines how many images the request can include.

## Image Editor

For the illustrated walkthrough, including iterative edits, revision history,
saving images and command-line operation, see the [Image Editor user manual](docs/venice-ai-image-edit-user-manual.md).

Start the standalone editor:

```bash
venice-ai-image-edit
```

1. Select **Open Image** and choose a PNG, JPEG, or WebP file.
2. Choose a Venice editing model. **Refresh Models** loads the current image-editing models, output constraints and base prices. FireRed is the initial default.
3. Describe an edit in the prompt field and select **Apply Edit** (or press `Ctrl+Enter`).
4. View the result beside the original. The **Compare with** selector can instead show the previous revision for a closer comparison of the last edit.
5. Enter another prompt and apply it. The selected revision is the source for the next request.
6. Use **Undo**, **Redo**, **Reset to Original**, or the edit history to revisit earlier images. Editing an earlier revision creates another history entry, preserving the other revisions.
7. Use **Save Image As** to export the selected revision as PNG, JPEG, or WebP.

The original and generated revisions are held in memory for the current session. Save the revisions you want to keep before opening another image or closing the editor. The displayed base price excludes any input-image or prompt-enhancement charges.

### Command-line image editing

The same editing module works independently of the GUI:

```bash
venice-ai-image-edit --list-models

venice-ai-image-edit --input original.jpg --output edited.png \
    --model firered-image-edit \
    --prompt "Replace the gray sky with a warm sunset" \
    --prompt "Remove the telephone wires"
```

Repeating `--prompt` applies each instruction to the previous result. The output is saved after each successful edit, so a later request failure leaves the last completed image available. Use `--help` to see the other options. Python applications can also import `edit_image`, `fetch_edit_models`, `EditImage`, and `EditSession` from `modules.image_edit` without importing Qt.

## Image to Text

Open an image, choose a Venice vision model, and review the estimated USD cost
before sending it. The default model is **Venice Uncensored 1.2**. Edit the
instructions to request a caption, alt text, or a transcription of visible
text, then copy the response or save it as TXT. Save frequently used
instructions as named custom prompts in the desktop app. Create a project by
choosing a parent directory and entering a project name. Move successfully
described images into its `images/` folder with numbered project filenames
starting at revision `r01`, automatically save numbered stories in
`descriptions/`, and browse prior images and results in
**Project History**. Drag and drop images onto the preview while a project is
open. Save project-specific model, prompt and token settings, or
use **Save Project As…** to create an independently named copy. The desktop app also remembers
your last model, token limit, image source and text export directories across restarts, and
preselects the loaded image when you reopen the file picker.
Choose the description display font and size from **Settings → Description Font…**.

Use **Directory Catalog** or **File → Scan Directory…** to queue images in a
folder and generate a proposed filename and description for each. Preview the
images and edit the suggestions, then choose **Approve & Apply…** to rename the
included images in place and store their descriptions, SHA-256 fingerprints, and relative image paths
in `image-descriptions.sqlite3` in the scanned directory.

```bash
venice-ai-image-to-text
```

See the [Image to Text user manual](docs/venice-ai-image-to-text-user-manual.md)
for the desktop workflow, model listing, and CLI estimates without uploading
an image.

## Character Editor

Launch the standalone character generator and library manager.

```bash
venice-ai-character-editor
```

You can also pass an existing video, slideshow or Suno music project JSON file on the command line, or choose **Open Project…** in the editor. Use **Global Library** for reusable characters and the project library for characters specific to that production. Video and slideshow projects offer a **Character Editor…** button and a character-library reload control.

1. Select a character or choose **New Character**. Enter its name, description and generation prompt.
2. Choose the text-to-image model, image-to-image model and aspect ratio. Select **Generate All 3 Views** to generate a front view and derive separate side and back views from it. **Generate Missing Views** can complete a character from an existing front image.
3. Choose **Generate from Image…** for any view to create that angle from an existing character view or a local image file. Import or clear individual views, or choose **Edit…** to refine an image with the Image Editor's comparison, prompt and revision-history features. Choose **Use This View** to return the selected revision.
4. Select **Save Character**. Global definitions and images are stored under `~/.local/share/venice-ai-video/`. Project-local definitions and images are stored under `<project>/characters/`. Reference-based video, slideshow and Image Generator requests automatically combine the available front, side and back views into one reference sheet per character, alongside its description. A single available view is sent directly.

![Character Editor showing three character views](images/character-editor/01-turnaround.png)

Choose **File → Theme → Light** or **Dark** to change the appearance. The selected theme is remembered and also applies to the integrated view editor.

See the [Character Editor user manual](docs/venice-ai-character-editor-user-manual.md) for the illustrated workflow, scoped storage and compatibility with older characters.

## Video Generator

<p align="center">
  <img src="images/video-generator.png" alt="Venice AI Video Generator" width="75%">
</p>

Start the application:

```bash
venice-ai-video
```

This is the recommended video workflow. It supports both **Image-to-video** and **Text-to-video** modes and discovers current video models from `/api/v1/models?type=video`.

### Image-to-video

1. Choose **Image-to-video** mode and refresh the model list.
2. Select a starting image. It supplies the first frame of the first segment.
3. For a reference-to-video model, optionally add ordered reference images. The interface enforces the model's advertised or known reference-image limit.
4. Choose the final MP4 path and requested output length.
5. Describe the complete video in the prompt editor.
6. Select **Generate**.

The application asks a Venice chat model to divide the complete prompt into timed segment prompts. It generates each clip in sequence, extracts the last frame, and supplies that frame as the source for the next clip. This helps preserve visual continuity across the final video.

### Text-to-video

1. Choose **Text-to-video** mode and select a compatible model.
2. Choose the final MP4 path and output length.
3. Enter the complete video prompt. A starting image is not used in this mode.
4. Select **Generate**.

For either mode, the requested duration must be expressible using durations supported by the selected model. The tool plans the smallest suitable set of segments, requests a quote for each segment when the quote endpoint is available, queues the jobs, polls them to completion, validates the returned media, and stitches the clips with FFmpeg.

Use **Load Prompt** and **Save Prompt** for TXT or Markdown prompt files. Enable **Retain intermediate files** to keep the generated segment MP4s, continuation-frame images, and segment-plan JSON. When the option is disabled, those artifacts are removed after the final MP4 has been validated. The retention choice, starting-image path, and prompt directory are remembered between runs.

Some Seedance requests require explicit face-processing consent. If Venice returns that requirement, the application displays the provider's explanation and asks before resubmitting the request with consent.

## Video Project Builder

Start the scene-queue workflow with:

```bash
venice-ai-video-project
```

Open an existing project directly by passing its JSON path:

```bash
venice-ai-video-project "/path/to/my-video.venice-video-project.json"
```

For complete setup, authoring, generation, file-management, and troubleshooting
instructions, see the [Video Project Builder user manual](docs/venice-ai-video-project-user-manual.md).

Vocal isolation and local speech-to-text use Demucs and faster-whisper, which are
included in the shared `requirements.txt`. Manual SRT import, editing, and
export are also available.

This application is intended for longer videos authored scene by scene:

1. Open an existing project or choose **New Project**. The wizard remembers your parent directory and creates a folder named after the project.
2. Describe the overall video style, then choose your video model, resolution, aspect ratio, and maximum segment length. For **Image-to-video**, choose a starting image or generate it from the first scene at render time. Each later scene starts from the previous scene's final frame.
3. Optionally choose an MP3 or WAV soundtrack and a title card with a caption. Supply a still image, leave it blank and choose a **Title image model** to generate a still from the overall style, or choose a text-to-video model to generate a video title. A soundtrack creates a scene queue sized to cover its duration.
4. Select **Create Project** to save the project JSON and open the editor. Add an overall visual style, create or select recurring global or project-local characters, and write each scene prompt.
5. For a music video, enter or import lyrics, optionally isolate vocals with Demucs, and review timed SRT subtitles before rendering.
6. Select **Estimate Cost** for a live Venice quote. **Start Generation** saves and renders the project. Reusable scenes are stored in `video/scenes`, final videos in `video/output`, and lyrics and subtitles in `metadata`.

When an existing project has misplaced files or missing resource folders, the
organizer offers a destination dropdown for each recognized file. You can also
open it from **File → Organize Project Files…**.

Loading a project immediately scans its expected scene files and marks valid,
correctly timed clips with checkmarks. Cost estimates exclude those reusable
clips and quote only scenes that are missing or invalid.

## Music Slideshow

Launch the soundtrack-driven slideshow editor with:

```bash
venice-ai-slideshow-project
```

To reopen a saved project directly, pass its JSON file:

```bash
venice-ai-slideshow-project "/path/to/song.venice-slideshow-project.json"
```

Choose **File → Theme → Light** or **Dark** to change the appearance. The application remembers your choice.

1. Create a project, choose the WAV or MP3 soundtrack, and set your preferred seconds per slide. The editor builds a slide plan covering the song. Choose the aspect ratio, overall visual style, and Venice text-to-image and reference image models. **Refresh Venice Models** retrieves the currently available selections.
2. On **Slides**, enter each scene's prompt, adjust its duration, and select recurring characters from the global or project-local library. Use **Character Editor…** to create or refine them, then **Reload Character Library** to refresh the selections. Automatic mode uses the selected characters' reference images when available. You can also specify text-to-image, reference-to-image, or import a local still.
3. Generate each slide individually to preview and refine the result, or select **Generate Missing Images** to fill the plan. Images are reused when their inputs are unchanged. The final slide automatically adjusts to cover the rest of the song.
4. On **Lyrics & Subtitles**, import the lyrics file from Suno or paste the lyrics. Extract the vocal stem using Demucs, then generate timed subtitles with Whisper and review the editable SRT. You may also import a vocal stem or an existing SRT file.
5. On **Title & Render**, optionally enable the static title card. Choose a local title image or generate a background from a prompt, enter the title caption, and select its alignment. Choose the caption font from the installed system fonts and set its size. Select a **Transition effect** and **Transition duration**, output resolution, and subtitle burn-in. The title precedes the song and the final subtitle timings are shifted accordingly.
6. Select **Generate Missing Images & Render Video**. Venice generates missing stills and FFmpeg assembles the slideshow with the original soundtrack. **Open Rendered Video** opens the finished MP4.

<p align="center">
  <img src="images/slideshow-project/title-render.png" alt="Music Slideshow Title and Render page showing the crossfade transition and duration controls" width="85%">
</p>

Choose **Crossfade**, **Dissolve**, fades through black or white, directional wipes and slides, circle and radial effects, horizontal or vertical opening effects, **Pixelize**, or **Horizontal blur** for transitions between stills. **Fade in / fade out** applies the original effect at both ends of each still, and **Cut (no transition)** switches directly between images. The effect is saved with the project and also applies from the opening title to the first song image.

For transitions such as crossfades and wipes, FFmpeg blends the next image into the end of the outgoing still, automatically limiting the transition to half the duration of either neighboring still. A zero-second duration produces cuts. The planned slide boundaries, soundtrack length and title-related subtitle offset are preserved. Existing projects default to their previous fade behavior. Render again to try a different effect using the cached images.

Projects retain their imported media, generated stills, settings, slide prompts and local characters under `characters/`. The final MP4 is stored in `video/output`, lyrics in `metadata/slideshow-lyrics.txt`, song-relative subtitles in `metadata/slideshow-song.srt`, and video-relative subtitles in `metadata/<project-name>-rendered.srt`.

Image generation uses `VENICE_API_KEY` (including the supported local environment files). Projects using local stills can render with FFmpeg alone. The shared `requirements.txt` includes the packages for optional vocal isolation and lyric alignment.

## Non-linear Video Editor

![Non-linear Video Editor with a media bin, rendered preview, and multitrack timeline](images/nonlinear-video-editor/editor.png)

Start the standalone editor:

```bash
venice-ai-nlve
# Optional: open an existing timeline
venice-ai-nlve path/to/film.nlve.json
```

1. Select **Import media…** to populate the media bin with local videos, still images, and audio recordings.
2. Double-click an asset or choose **Place selected asset…**. Select a compatible track, timeline start, duration, and source-in point where applicable. Use **Playhead** or **Append** for quick placement.
3. Drag clips on the timeline to reposition them. Double-click a clip to edit its trim, effect, or audio gain. Click the ruler to set the playhead, then select **Split at playhead** to split the selected clip.
4. Add lanes with **Add track…**, create a **Color screen…**, **Title card…**, or **Subtitle…**, or import an SRT from the **Clips** menu. Use **Ripple cut…** to remove time across all tracks while maintaining synchronization.
5. Double-click an audio or video clip with sound to set **Audio gain**, **Fade in**, **Fade out**, **Reverb mix** and **Reverb decay**. Select **Build preview** to prepare the edited tracks silently. During playback, use **Audio Mixer** to adjust each video or audio track’s volume and stereo balance, or click a lane’s **On/Off** or **Solo** button. Mixer and enable settings are saved and affect export. Solo is a temporary playback audition.
6. Save the editable project as `.nlve.json`. Choose **Render MP4…** to export an H.264 video with AAC stereo sound. Set the frame dimensions in **File → Output size…**.

Local editing and rendering require FFmpeg, FFprobe and the shared Python
environment, including PyAV for interactive preview. No Venice API key is needed. See the
[Non-linear Video Editor user manual](docs/venice-ai-nlve-user-manual.md)
for track ordering, source-file references, clip placement and export details.

## Suno Music Project

<p align="center">
  <img src="images/suno-music-project/09-completed-project.png" alt="Suno Music Project demonstration with lyrics, music style and two downloaded takes" width="85%">
</p>

See the [Suno AI Music Project User Manual](docs/suno-ai-music-project-user-manual.md)
for the complete workflow with screenshots, API setup, project organization and recovery.
For account sign-in, remote authorization, and credential management, see the
[Suno OAuth setup guide](docs/suno-oauth-setup.md).

The music project application uses [Suno's official MCP service](https://suno.com/mcp)
and OAuth authorization through your existing Suno account. Start the GUI:

```bash
suno-ai-music-project
```

Select **Connect / Refresh Models** to sign in to Suno and load the models available
on your account. In **Settings → Suno Authorization Browser…**, select a Google
Chrome profile to use for future logins or choose the system default browser.
Use **Cancel Connection** to stop a pending browser sign-in. OAuth credentials are stored privately in the user's local data
directory, outside the projects. For terminal setup, run `suno-library login`.
If the browser is on another computer, run `suno-library --no-browser login`
and paste the callback address into the terminal after completing sign-in.

Use **New Project** to select a name and parent folder, then enter a description
in Simple mode or lyrics and style in Custom mode. Choose MP3, WAV, or both,
and select **Generate Songs**. Suno returns two takes per generation request.
Download availability and credits depend on your Suno plan, and the application
asks for permission if Suno requires a download credit.

To prepare a song with Venice AI, enter the song idea in **Song prompt**. Select
**Refresh Models** beside **Venice text model**, choose a text model, and select
**Generate Lyrics and Style**. The application uses `VENICE_API_KEY` from the
environment or local `.env` / `venice.env` file, or prompts for a key if needed.
The lyrics and music style are filled in together and the editor switches to
Custom mode. Review and edit either field before selecting **Generate Songs**.
For an instrumental song, select **Instrumental** and use **Generate Music Style**.
The project remembers the Venice model and original song prompt along with the
editable draft and the resulting Suno generation history.

Each project has a portable `<name>.suno-music-project.json` manifest which records
the draft, requests, clip IDs, statuses, and relative audio paths. Audio files are
stored under `audio/`. Saving a vocal draft exports `metadata/lyrics.txt`, and each
generation with custom lyrics saves a numbered lyrics file (for example
`metadata/Northern-Lights-001-lyrics.txt`). These UTF-8 files contain the sung lines
and can be selected with **Import Lyrics** in the Venice AI Video Project.
Use the numbered file that matches the chosen soundtrack. Use
**Resume / Download** to continue a saved request after an interruption, or to
repeat a missing download. The application retains the original generation's
idempotency key so a retry within Suno's 24-hour window reuses the same request.
Select a saved take to play it in the GUI or open the project folder.

For drum accompaniment, open **File → Guitar to Drums…**, select **Import Guitar WAV…**,
then **Generate Drums**. Suno creates a cover and splits out the drums. The app
aligns the drum stem to the original guitar and exports a separate WAV that starts
at the same timeline position. The workflow uses FFmpeg and Suno credits. See the
[guitar-to-drums workflow](docs/suno-ai-music-project-user-manual.md#generate-drums-from-a-guitar-recording)
for manual alignment when the cover changes the bar structure.

## Audio Post-Processing

<p align="center">
  <img src="images/audio-post-processing/timeline.png" alt="Audio Post-Processing timeline with stereo source and stem waveforms and a second positioned recording" width="85%">
</p>

Start the application:

```bash
venice-ai-audio-post-processing
```

1. Select **File → New Project…** or **New from audio…**, choose one or more recordings, and select a destination parent folder for a portable audio project. Use **Import audio tracks…** to add more files.
2. Choose a recording, use **Position…** or **Move to playhead** to arrange it, then choose a four- or six-stem Demucs model and **Extract stems** to separate that recording if desired.
3. In **Timeline**, click to seek or drag to select a time range on the synchronized left and right waveforms. Choose the playback target and **Play selection**, with optional looping.
4. Select an edit scope and use **Split**, **Silence**, **Ripple cut**, **Trim**, or fades. Undo and redo timeline edits, and export just the selected audio if desired.
5. In **Mixer**, adjust gain, balance, mute and solo for each track, and apply noise reduction, bass/presence/treble EQ, frequency filters, and compression.
6. Open **Graphic Equalizer** and choose a track to adjust ten frequency bands from 31.5 Hz to 16 kHz. Choose a built-in **Preset** for vocals, drums, bass, guitar, piano, spoken voice or the full mix, and use **Save preset…** to keep a custom curve for other projects. Use **Bypass graphic EQ** for comparison and **Reset to flat** to zero the band gains.
7. Select **Render & play mix** or **Preview selected track**. Watch the live playback spectrum and adjust graphic EQ while listening. Use **Play recording source** to hear and analyze the selected source reference.
8. Use **File → Save Project**, **Export mix WAV…** and **Export processed stems…** to retain the editable project and resulting audio. The File menu also provides **Open Project…** and **Quit**.

Select **Help → About Audio Post-Processing…** for the application information and author credit.

All audio processing is local. The shared requirements include PyQtGraph for waveforms and spectrum graphics and PyAV for live EQ filtering. A first separation may download model weights. The six-stem model adds guitar and piano to vocals, drums, bass and other, and separation quality varies with the recording. Timeline edits are non-destructive and saved with their undo and redo history. Outputs are stereo 44.1 kHz, 24-bit WAV with peak protection. See the [Audio Post-Processing user manual](docs/venice-ai-audio-post-processing-user-manual.md) for control details, project storage and troubleshooting.

## Suno Library CLI

Use the same Suno account and saved Chrome profile configured in the Music
Project GUI to browse your complete finished-song library from a terminal.
The list and search results show each song's ID, creation date, duration
(`MM:SS`), and title.

```bash
suno-library login
suno-library list
suno-library list --downloaded
suno-library search "A Perfect World"
suno-library export --format csv -o songs.csv
suno-library sync --with-lyrics
suno-library list --offline
suno-library versions "A Perfect World"
suno-library check-download "A Perfect World" --version 1 --format both
suno-library download "A Perfect World" --version 1 --format both --free-only
suno-library play TRACK_UUID
```

Downloads support MP3 and WAV according to your Suno account. Use `--free-only`
to skip credit-required downloads, or approve a credit in the terminal when
prompted. Use `versions` to see numbered title matches and `--version` to choose
one. The numbers describe library matches ordered by creation time and UUID.
Audio is stored under the local Suno library's `audio/` directory with the song
title and track UUID in the filename, plus a version label when requested.
Use `--directory` to choose a different destination. Playback uses `ffplay`
from FFmpeg and works offline with saved audio. See the
[Suno Library CLI manual](docs/suno-library-user-manual.md) for account
switching, exports, download eligibility, and local playback.

## Classic one-minute video generator

<p align="center">
  <img src="images/video-classic.png" alt="Venice AI Classic One-Minute Video Generator" width="75%">
</p>

Start the classic workflow:

```bash
venice-ai-video-classic
```

This legacy, model-specific workflow always creates a one-minute video as four sequential 15-second, 1080p Wan 2.7 image-to-video clips:

1. Select the starting reference image.
2. Choose the final MP4 path.
3. Describe the complete one-minute video.
4. Select **Generate**.

The prompt is divided into four segments. After each clip, FFmpeg extracts its final frame and uses it to start the next clip. The four results are then concatenated into the final MP4. Segment MP4s, continuation frames, and the generated segment JSON are written beside the selected output.

Use `venice-ai-video` for new projects that need live model selection, text-to-video support, variable duration, reference images, cost quotes, or optional intermediate-file cleanup. The classic tool remains useful for a predictable Wan 2.7 one-minute workflow.

## Text to Speech

<p align="center">
  <img src="images/text-to-speech.png" alt="Venice AI Text-to-Speech Queue" width="75%">
</p>

Start the application:

```bash
venice-ai-tts
```

Convert one or more `.txt`, `.md`, `.html`, or `.htm` files to MP3. The app extracts readable text from UTF-8 Markdown before generating speech.

1. Select **Choose Input Files** and pick one or more documents.
2. Choose an output directory.
3. Select either **Kokoro** or **ElevenLabs Turbo v2.5**.
4. Choose a voice. The ElevenLabs voice field is editable, so it also accepts a raw ElevenLabs voice ID.
5. Leave **Review extracted HTML text** enabled if you want to inspect and edit the visible text extracted from HTML before conversion.
6. Select **Add to Queue**.

Files are processed in order on a background thread. Long documents are split into request-sized chunks, converted, and combined into one MP3 per input file. The queue reports pending, running, completed, and failed items. Select a completed item and use **Play**, **Pause**, or **Stop** for local playback.

For a Debian package installation, diagnostics are written to
`~/.local/state/venice-ai-tools/venice-ai-tts.log` (under `$XDG_STATE_HOME` when
set). For a writable source checkout or per-user installation the log remains
in its installation directory. The selected model, voice,
input location, and output directory are remembered between runs.

## Model listing helper

Run the command-line helper with an exported API key:

```bash
list-models
```

Despite its general name, this script currently filters the models response and prints formatted JSON only for entries whose metadata matches Wan 2.7. It is useful for inspecting the live fields, constraints, and identifiers returned for those models.

To save the output for inspection:

```bash
list-models > wan-2.7-models.json
```

## Optional environment variables

The defaults are suitable for most use, but long-running media jobs can be tuned through environment variables:

| Variable | Default | Used by |
| --- | ---: | --- |
| `VENICE_SEGMENT_MODEL` | `venice-uncensored-1-2` | Both video tools |
| `VENICE_IMAGE_VIDEO_MODEL` | `wan-2-7-image-to-video` | Main video tool |
| `VENICE_TEXT_VIDEO_MODEL` | `wan-2.5-preview-text-to-video` | Main video tool |
| `VENICE_VIDEO_TIMEOUT` | `1800` seconds | Both video tools |
| `VENICE_VIDEO_POLL_INTERVAL` | `5` seconds | Both video tools |
| `VENICE_VIDEO_MAX_HTTP_500_RETRIES` | `3` | Both video tools |
| `VENICE_FFMPEG_FRAME_TIMEOUT` | `120` seconds | Main video tool |
| `VENICE_FFMPEG_STITCH_TIMEOUT` | `900` seconds | Main video tool |
| `VENICE_SEEDANCE_CONSENT_TIMEOUT` | `900` seconds | Main video tool |
| `VENICE_TTS_TIMEOUT` | `180` seconds | Text to Speech |
| `VENICE_TTS_CHUNK_SIZE` | `1800` characters | Text to Speech |
| `VENICE_TTS_EDITOR` | system editor | HTML review editor |

Set overrides before launching an application, for example:

```bash
export VENICE_VIDEO_TIMEOUT=2400
export VENICE_TTS_CHUNK_SIZE=1500
venice-ai-video
```

## Troubleshooting

- **The application cannot find the API key:** Export `VENICE_API_KEY` in the same terminal used to start the application. For the Story Writer, Image Generator, and TTS tool, a local `.env` or `venice.env` file is also supported.
- **Video generation reports that FFmpeg is missing:** Install FFmpeg and confirm that `ffmpeg -version` succeeds in the active terminal.
- **A requested video duration is rejected:** Choose a duration that can be composed from the selected model's supported clip lengths, or select another model.
- **Model or pricing data is unavailable:** Confirm network access and API credentials, then use the relevant **Refresh** button. The applications retain fallback model IDs where possible.
- **A long TTS request times out:** Increase `VENICE_TTS_TIMEOUT` or reduce `VENICE_TTS_CHUNK_SIZE` before starting the application.
- **A generated response ends early:** Increase **Max tokens** in the Story Writer or ask the model to continue.

API calls can incur Venice usage charges. Review the displayed estimates and current Venice pricing before starting large image batches or multi-segment video jobs.
