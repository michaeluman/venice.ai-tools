# Venice AI Video Project Builder — User Manual

`venice-ai-video-project.py` is a desktop application for making a multi-scene
music video whose length follows a soundtrack. It can isolate vocals, transcribe
or align user-supplied lyrics, export SRT subtitles, prepend a still or generated title card,
generate or reuse Venice scenes, and optionally burn styled subtitles into a
1920×1080 final render while retaining the original song mix.

The tool supports music videos, narrated visual sequences, and trailers.
Image-to-video starts from a still image and carries the final frame of each
scene into the next. Text-to-video and Reference-to-video generate independent
scenes using your overall style, scene prompts, and character definitions.

## 1. Requirements

Before starting, you need:

- Python 3.10 or newer.
- The packages in the repository's `requirements.txt`.
- `ffmpeg` and `ffprobe` available on `PATH`.
- A Venice API key with access to video generation.
- A graphical desktop environment supported by PySide6.
- Enough Venice balance for every scene in the project.
- Demucs and faster-whisper, included in `requirements.txt`, for optional vocal
  isolation and automatic subtitle timing.

Follow the [suite installation guide](../README.md#installation). To make
your Venice key available when launching from a terminal, export it there:

```bash
export VENICE_API_KEY="your-api-key"
```

Do not put an API key in a project file or commit one to source control. If
`VENICE_API_KEY` is not set, the application asks for the key when it first
needs to contact Venice. A key entered in that dialog is retained only for the
current run.

## 2. Start the application

Open **Venice AI Video Project Builder** from the applications menu or run:

```bash
venice-ai-video-project
```

After opening the editor, use the File menu to create, open or save a project,
or quit. The Help menu contains the program's About dialog.
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.

To open a saved project directly, pass its JSON filename to the application:

```bash
venice-ai-video-project "/path/to/my-video.venice-video-project.json"
```

When you launch without a filename, choose **New Project** or **Open Project…**. The new-project wizard
asks for a parent directory and project name first. It remembers the parent
directory and creates a subfolder named after the project. Describe the overall
video style, choose a renderer and its settings, then add media on the final page. **Create Project** saves
the project and opens it in the editor.

With an API key, the renderer page loads models and their advertised settings
from Venice. Choose **Refresh Models…** in the wizard or **Tools → Refresh
Models** in the editor to enter a key or fetch the catalog again. You can set up
a project offline with the built-in default and refresh before rendering.

The window is divided into five tabs: **Project**, **Scenes & Characters**,
**Music & Subtitles**, **Render**, and **Status**.
Use the **New Project** button or **File → New Project…** to reopen the wizard.
The app asks before discarding unsaved edits when you start or open a project.
The application fits the window to the active display; scroll the tab workspace
when a compact screen cannot show an entire editor page at once.

## 3. Quick-start workflow

1. Choose **New Project**, select a parent directory, and enter a project name.
2. Describe the overall visual style, then choose a video model, resolution,
   aspect ratio, and maximum segment length.
   **Image-to-video** continues scenes from the preceding final frame.
   **Reference-to-video** uses character images, and **Text-to-video** uses
   character descriptions.
3. For Image-to-video, select a starting image or choose to generate one from
   the first scene at render time. Optionally add a title card, choose its image
   or video generation model, enter a title caption,
   and an MP3 or WAV soundtrack. Set whether to remove audio from generated clips
   and select **Create Project**.
4. Create any recurring characters in the character library.
5. Work through the scene queue. Write a prompt for every scene and check the
   characters that appear in it.
6. In **Music & Subtitles**, enter or import the actual sung lyrics. Select
   **Extract Vocals**, then **Transcribe / Align SRT**, and review the editable SRT.
7. In **Render**, choose subtitle font, size, and whether to burn song captions.
8. Select **Estimate Cost** to quote pending scenes without generating video.
9. Select **File → Save Project**, then select **Start Generation**.
10. Watch the status log. When generation finishes, the application reports the
   path of the completed MP4.

Generation can take a long time because scenes are submitted and completed one
at a time. The application must remain open until the project finishes.

## 4. Project settings

### Project name and output directory

The project name determines the new folder and filename prefix. The wizard
converts spaces and unsafe filename characters to hyphens. If the folder
already exists, the wizard asks before organizing recognizable loose images,
audio, video, subtitle, and JSON metadata files. Files with the same name get a
numeric suffix. Use **Open Project…** if the folder already has a project file.

For a project whose resulting prefix is `tides-of-hate`, the project directory
contains:

```text
tides-of-hate.venice-video-project.json
audio/song.mp3
audio/song-vocals.wav
images/starting-image.png
images/title.png
characters/characters.json       # when local characters are saved
characters/images/
video/scenes/tides-of-hate-scene-1.mp4
video/scenes/tides-of-hate-scene-2.mp4
video/scenes/image-to-video/
video/output/tides-of-hate.mp4
video/output/tides-of-hate-captioned.mp4
metadata/lyrics.txt
metadata/tides-of-hate.srt
tmp/                                  # removed after each run
```

Scene MP4s are retained after a successful build. New projects keep generated
independent scenes in subfolders based on model and framing. If any of these video files
already exist, the application checks them with FFprobe before requesting that
scene again. A file that contains a video stream and is within one second of
the scene's planned duration is reused; an unreadable or incorrectly timed file
is replaced by a new generation. The application asks before replacing an
existing final project MP4. The editable JSON project is automatically saved
immediately before generation.

Image-to-video clips are stored in `video/scenes/image-to-video`. The app reuses
the valid sequence from the first scene onward. Changing the starting image or
editing a scene regenerates the affected scene and the scenes that follow it.
Generated starting images are saved under `images/` and reused when the opening
image request matches. The starting-image field stays blank in automatic mode.

### Soundtrack and automatic scene planning

The soundtrack is optional. Use an MP3 or WAV file that FFprobe can read.
Click the play icon beside the soundtrack path on the **Project** tab to listen
to the selected audio file. Click the stop icon to stop playback.

Scene planning uses the model's supported clip lengths up to the chosen maximum.
For a model offering 10, 15, and 30 seconds with a maximum of 30 seconds:

| Soundtrack duration | Planned scenes |
| --- | --- |
| 5 seconds | 10 seconds |
| 12 seconds | 15 seconds |
| 29 seconds | 30 seconds |
| 44 seconds | 30 + 15 seconds |
| 61 seconds | 30 + 30 + 10 seconds |

The generated visual track may therefore be slightly longer than the soundtrack. The
final mux trims it to the exact soundtrack duration.

Selecting another soundtrack or **Rebuild from Audio** rebuilds the scene durations.
Existing prompts and character selections are preserved by scene position when
possible. Extra old scenes are discarded; newly required scenes start empty.

If you switch models or change the maximum segment length after selecting a
soundtrack, choose **Rebuild from Audio** or
adjust the durations under **Scenes & Characters**. Manual changes should leave
enough visual footage to cover the soundtrack.

### Video model, resolution, and aspect ratio

The model list comes from Venice at runtime, so its contents can change.

- **Image-to-video** uses a supplied still or generates one from scene 1, the
  overall style, and character descriptions. Each later scene starts from the
  previous scene's final frame.
- **Reference-to-video** receives the checked characters' reference images and
  descriptions for each scene.
- **Text-to-video** receives the written scene prompt and character
  descriptions.

Choose **Generation resolution**, **Aspect ratio**, and **Maximum segment
length** in the wizard or **Project** tab. The defaults are `1080p` and `16:9`
when supported, along with the longest advertised clip length. New projects
keep the generated frame dimensions in the final export, including title cards.

The default model name shown before a successful refresh is only a placeholder.
You must refresh and select a live model before generation.

## 5. Write the overall style and scene prompts

### Overall video style

The overall style is prepended to every generated scene prompt. Put global
decisions here rather than repeating them in each scene, for example:

```text
Cinematic neo-noir photographed on anamorphic lenses. Rainy night exteriors,
deep blue shadows, warm practical lights, restrained handheld movement, subtle
film grain, realistic anatomy, and consistent wardrobe throughout.
```

Useful global details include visual medium, period, palette, lighting, lens,
camera language, pacing, wardrobe rules, and recurring locations.

### Scene prompts

Select a scene in the queue and describe what should happen during that clip.
An empty scene has a circle, and a scene with a completed prompt has a bullet.
During generation, a scene changes to a check mark after its generated or
reused MP4 passes validation. Only scenes that still require generation need a
non-empty prompt and model-supported duration; reusable scenes are not submitted
again.

A strong scene prompt usually identifies:

- The location and starting composition.
- The characters present and their actions.
- Camera position and movement.
- Lighting, weather, and important props specific to the scene.
- The desired final composition or pose.

Example:

```text
Wide street-level view outside the flooded theater. Mara steps from beneath
the marquee, crosses toward camera through ankle-deep water, and looks over her
shoulder as a tram passes behind her. Slow dolly backward, natural body motion,
reflections rippling in the foreground. End on a medium close-up with Mara
facing frame right.
```

The application adds the scene number and duration, character-continuity
details, and an instruction not to render captions, logos, watermarks, or other
visible text. These instructions improve consistency but cannot guarantee a
particular model's output.

For independent scenes that need to cut naturally together, describe the
ending state in the first prompt and repeat it as the starting state in the
next prompt. In Image-to-video, describe the action that continues from the
frame the application supplies.

## 6. Use the character library

The global character library is shared across projects and application runs. On Linux
it is stored at:

```text
~/.local/share/venice-ai-video/
  characters.json
  images/
```

The library's `images/` directory is dedicated to character reference images.
Each project also has its own library at `characters/characters.json`, with
reference images in `characters/images/`. Project-local characters are available
only in that project and appear with a `(Project)` suffix in character selections.
Global and private characters may have the same name and can be selected separately.

Select **Character Editor…** to create three-view character designs and refine
individual images. See the [Character Editor user manual](venice-ai-character-editor-user-manual.md).
When you return, choose **Reload** to load its saved changes. You can also use
the built-in **New** dialog and provide:

- **Library** chooses Global or Project storage.
- **Name** must be unique within the selected library without regard to letter case.
- **Description**: appearance, age, wardrobe, distinguishing features, and
  other identity details that should remain stable.
- **Reference image**: an optional PNG, JPEG, or WebP file.

Use **Inspect / Edit** or double-click a character to revise it. Renaming a
character updates its selections in the current project. **Delete** removes the
character from the shared library and from the current scene selections after
confirmation. It does not delete the referenced image file.

For each scene, check only the characters that appear in it. With a reference
model, their images are uploaded in the displayed character order and prompt
tags such as `<Image 1>` or `@Image1` are generated automatically. A model's
reference-image limit applies separately to each scene. Generation is blocked
if a scene exceeds that limit or a selected reference file is missing.

The available front, side and back views are combined into one reference sheet
per character. The prompt identifies them as views of the same character, and
the sheet counts as one image against the model's reference limit. A character
with a single view uses that image directly. The standalone Character Editor
retains the editable source views.
Reference images work best when each file clearly shows one character, matches
the description, and uses a readable pose and lighting. The application copies
character reference images into the library's `images/` directory and stores
their relative paths in `characters.json`. Existing available reference images
are imported when the library is opened. If a reference is missing, update it
in the character editor. To move or back up the character library, copy the
JSON file and its images directory together.

## 7. Choose the final audio behavior

**Remove audio from generated clips** is enabled by default.

- With a soundtrack and removal enabled, the soundtrack becomes a stereo
  AAC track. The final video is trimmed to the soundtrack duration plus any title card.
- With a soundtrack and removal disabled, clip audio and the soundtrack are mixed at their existing
  levels into stereo AAC. The tool does not provide volume controls or ducking.
- Without a soundtrack and with removal enabled, the final video is silent.
- Without a soundtrack and with removal disabled, the video retains any clip audio.

When a title card is selected, retained scene audio starts after the card.

### Title cards

In **Project media**, enable **Add an opening title card** and choose **Still
image** or **Generate a video**. For a still, provide an image or leave the
field blank and choose a **Title image model** to generate a still from the
**Overall video style**. **Refresh Models** retrieves the current Venice
text-to-image catalog. The default is `venice-sd35`, including for older projects.
For a video title, choose a Text-to-video model and a supported duration. It
also uses the overall style as its prompt.

When you open a saved project with an enabled title, the app reuses its title
file or prepares the missing media in the background. **Render** shows an inline
preview of a selected or generated still image, preserving its aspect ratio.
**Preview Title Card** opens the title still or video in your default viewer.
After choosing **Generated still image** in **Render**, select a **Title image model** and use
**Generate Title Image** to prepare and preview it before the full render.
The selected model and its output framing and default resolution determine the
image request. The model selection is saved with the project. Changing the model
clears the displayed generated title and uses a separate cached image for that model.

![Render tab showing the selected title image model and title preview](../images/video-project/title-image-model.png)

*Title image generation settings with a local demonstration image.*

**Start Generation** also prepares the title if needed.
**Estimate Cost** includes an uncached title video and flags a generated still
as a separate image charge. The title caption appears over the title, and the
soundtrack and generated song subtitles start after it. You can change the title
settings in **Render** after project creation.

The current generator deliberately does not request audio in the Venice scene
payload because audio support varies by model. Consequently, mixing has an
effect only when the returned clips actually contain audio.

### Vocal isolation and subtitle timing

In **Music & Subtitles**, enter the actual sung lyrics with one intended cue per
line, or leave the editor empty to use speech-to-text wording as a draft.
Choose a `.txt` or `.md` lyrics file on the wizard's **Project media** page to
prefill the editor. Markdown imports remove formatting, headings, bracketed
directions such as `[Chorus]`, metadata lines such as `**Style:**`, and trailing
backslashes. You can also use **Import Lyrics** in the editor to load a file
after project creation.
**Extract Vocals** runs Demucs locally and retains `audio/<song>-vocals.wav`.
Select **Open in Audacity** beside **Vocal stem** to edit that WAV. Silence
unwanted passages to preserve timing, then export the edited WAV over the same
file before running **Transcribe / Align SRT**.
**Transcribe / Align SRT** runs faster-whisper on that stem. It makes a second
pass over audible gaps in the vocal transcript with the voice activity filter
disabled. It saves the SRT and records its path in the project as soon as it
finishes. When lyrics were entered, their text remains authoritative and only
the word timestamps are used for timing. Review every cue, especially repeated
choruses and instrumental breaks. Use **Import SRT** or **Export Edited SRT**
for a fully manual workflow.

The isolated vocal is never used as final program audio. Rendering always uses
the original imported song. When a title card is selected, automatic SRT cues
are offset by its duration because the title precedes the song.

In **Render**, select an installed font and size. A title caption is displayed
for the title-card duration. Press Enter in the title caption field, or type
`\n`, to add another line. Choose **Title text position** to place the caption at
the top left, top center, top right, center, bottom left, bottom center, or
bottom right. The default is bottom center. For a still title, the local preview
updates as you edit the caption, font, size, or position. Each line follows the
selected horizontal alignment, and the position is saved with the project.
Multiline song subtitle cues remain centered at the bottom. Title captions and song subtitle burn-in require
an FFmpeg build with the libass `subtitles` filter. The base MP4 and sidecar
song SRT remain available when a version with song subtitles is produced.

## 8. Save and load editable projects

The wizard writes `<project>.venice-video-project.json` in the new project folder.
**File → Save Project** and **Start Generation** save to the active project file.

The project file records the project name, project directory, soundtrack path
and measured duration, audio choice,
selected model and renderer settings, starting image, overall style, all scene data, lyrics and
processing paths, title-card settings, and subtitle font/size. Version-2
resource paths inside the project are saved relative to the project root.
Existing version-1 JSON files continue to load and are upgraded when next saved.

Select **File → Open Project…** to restore those fields. Loaded scenes resolve
character selections against the global library and the project-local library
in `characters/`. Move the whole project directory to retain its local characters.
Keep the global library available as well for scenes that use global characters.

If the project has missing resource folders or recognized files outside their
expected folders, the **Organize Project Files** dialog opens. Review the
destination dropdown for each file, or select **Leave in place**. Audio belongs
in `audio/`, images in `images/`, scene clips in `video/scenes/`, other videos in
`video/output/`, and lyrics, subtitles, text, and JSON sidecars in `metadata/`.
The organizer creates missing folders, preserves existing filenames with numeric
suffixes when necessary, and updates the active project document's asset paths.
It skips temporary files, hidden files, symbolic links, nested projects, and the
project-local character library.
Choose **Skip** to open without organizing, or use **File → Organize Project Files…**
at any time while editing. The `tmp/` folder is reserved for disposable render files.

Immediately after loading a project, the application checks the expected scene
MP4s in its saved output directory. Valid, correctly timed clips receive check
marks, and the status log reports how many scenes are reusable, missing, or
invalid. This inventory determines which scenes are included in a cost estimate.

After loading, refresh the model list if necessary. The saved model is selected
only if its ID exists in the current live list. Also verify that the soundtrack
still exists: loading displays the saved duration but does not probe the file
again until you rebuild the scene plan or generate.

Project JSON is human-readable, but editing it by hand is not recommended.
There is no autosave while you edit. Save explicitly if you want to preserve
work before generation.

## 9. Generate the project

### Estimate cost before generation

The bottom status bar shows the current render estimate in USD and the
account's reported USD, DIEM, and bundled credit balances. The balances refresh
in the background and after generation. Use **Tools → Refresh Balance** for a
fresh lookup.

The render estimate refreshes after relevant edits. Select **Estimate Cost**
for the quote details. Pricing uses the selected model, clip duration,
resolution, and aspect ratio for media that still needs to be generated.
Reusable files are excluded. The estimate requests quotes and model pricing
without queueing video jobs.

An estimate requires a live model and supported scene durations. Image-to-video
models with automatic aspect ratio can use a supplied or cached starting image
in the quote. Still images are included when Venice publishes their model
price. The estimate flags any pending images with unavailable pricing.
Quotes are informational and the amount ultimately charged by Venice may differ.
The scene quote logged when generation starts is also reported in USD.

Before selecting **Start Generation**, confirm that:

- The project has a valid name and output directory.
- Every scene has a prompt.
- A live model is selected and supports every scene duration.
- Referenced audio and image files still exist. Leave **Starting image** blank
  to generate the opening frame automatically.
- Each reference-model scene is within the model's image limit.
- You are willing to replace the final project video if prompted.

At the start of a build, the application opens **Status**, checks existing
scene MP4s in the background, and saves the project JSON. It asks Venice for a
cost quote only for scenes that still require generation. The total is displayed
in the status log. If the
quote service is unavailable, generation continues and the log says that the
estimate is unavailable.

The application then processes each scene in order:

1. Reuse an existing scene file if it has a video stream and its duration is
   within one second of the planned duration.
2. Otherwise, compose the full prompt from the overall style, selected characters, and
   scene prompt.
3. Supply the starting frame for Image-to-video or upload applicable character
   references for Reference-to-video.
4. Queue the scene with Venice and poll until it completes.
5. Download and validate the scene MP4 in `video/scenes`.
6. Join all scene files with FFmpeg.
7. Prepend the selected still or generated title card and delay the original
   soundtrack by the configured title duration.
8. Replace, mix, retain, or remove audio according to the selected audio mode.
9. Optionally burn the approved SRT with the selected font and size.
10. Validate and save outputs in `video/output`.

The progress bar counts completed scenes. The status log stays interactive while
the project renders, and shows the model, duration plan, estimate, queue
progress, and paths of completed files. Project editing is paused during the
render. Use **Cancel Generation** to stop the run.
Cancellation stops remaining work and removes `tmp`. If a billed Venice request
has already been queued, the confirmation dialog warns that stopping locally
may not prevent that request from being billed. Successfully downloaded scene
files remain reusable after cancellation or failure.

### Face-media consent

Some Seedance requests involving faces require explicit provider consent. If
Venice returns that requirement, the application displays the explanation and
links supplied by the service. Read them and choose whether to continue. If you
decline, the project stops; if you accept, only the affected request is
resubmitted with the required consent record.

## 10. Prompting and production tips

- Decide character descriptions and the global look before writing individual
  scenes.
- Keep names spelled exactly the same in prose and in the character library.
- Use the character checkboxes as the authoritative list for each scene.
- Give each clip one clear dramatic beat rather than many rapid events.
- State camera movement explicitly and keep it achievable within the duration.
- Describe both the opening and ending composition when continuity matters.
- Avoid asking the model to draw readable titles; add titles in an editor after
  generation.
- Test a short one-scene project before committing to an expensive long build.
- If you mix model sound with music, normalize or adjust the soundtrack in an
  audio editor first because this tool mixes without level balancing controls.
- Keep the project JSON, soundtrack, reference images, scene MP4s, and final MP4
  together when archiving a production.

## 11. Troubleshooting

### No models appear

Check the API key and network connection, then select **Tools → Refresh Models**. The
tool accepts Text-to-video, Reference-to-video, and single-starting-frame
Image-to-video models with advertised clip lengths.

### “Refresh and select a current video model”

The text initially visible in the model box is not a loaded model record. Use
**Tools → Refresh Models**, wait for the completion message, and choose an entry.

### A scene duration is unsupported

Select another model or change that scene to one of the durations advertised by
the model. For Image-to-video, **Rebuild from Audio** updates the full scene plan
to match the selected model.

### FFmpeg or FFprobe is missing

Install FFmpeg and restart the application from an environment where both
`ffmpeg` and `ffprobe` are on `PATH`. FFprobe is used to measure soundtracks and
inspect audio streams; FFmpeg joins clips and creates the final audio mix.

### A reference image is missing

Edit the character and select its current image path, or remove the image from
the character record. Loading a project does not copy or restore referenced
files.

### A video prompt exceeds the model's character limit

The request combines the overall video style, character descriptions, scene
prompt and automatic continuity guidance. The project uses the model's
advertised character limit when available and a 2,500-character fallback for
the LongCat model family. The application shortens its automatic continuity
guidance when necessary to fit the saved scene text. If Venice rejects a scene
prompt with an explicit maximum length, the application applies that limit and
retries with shorter automatic guidance when possible. If the combined project
prompt itself still exceeds the limit, the editor identifies the scene and
character count. Shorten the overall video style, character descriptions or that
scene's prompt and retry.

### The final video is shorter than the scene plan

With a soundtrack, the final file runs for the soundtrack duration plus any
title card. If the scene plan is shorter than the soundtrack because of manual
edits, FFmpeg's shortest-input behavior can instead end the result with the
available video.

### The final video is silent

If no soundtrack was selected and the remove-audio checkbox was enabled, silence is
expected. If mixing was selected, the chosen model may simply have returned
clips without audio.

### Generation stops partway through

Read the final error in the status log. Common causes include a Venice API
error, insufficient balance, a missing local file, an unsupported model
constraint, a network timeout, or rejected face-media consent. Completed scene
MP4s remain in the scene directory and are reused when you select **Start
Generation** again. If a provider returns extra footage beyond the scene's
duration tolerance, the application trims the clip locally with FFmpeg. A
completed download is retained if trimming fails or is cancelled, allowing a
later render to retry the local trim without another generation request.

### The window will not close

The application prevents closing while models are loading or a generation is
active, to avoid abandoning a worker in progress. Wait for the operation to
finish. If the process is forcibly terminated, the current API job may continue
remotely and the local project may be incomplete.

## 12. Files and privacy

The application sends scene prompts and, for reference models, selected
character images to Venice. The soundtrack is processed locally and is not
included in the video-generation request. The final stitching and audio work
also happen locally through FFmpeg.

Project JSON files contain local paths, prompts, and character names. The shared
character JSON contains descriptions and image paths. Treat these files as
production data when sharing or archiving them.
