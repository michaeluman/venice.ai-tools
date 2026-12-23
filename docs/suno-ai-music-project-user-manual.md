# Suno AI Music Project — User Manual

The [Suno AI Music Project](../suno-ai-music-project.py) combines Venice AI's text
models with Suno's music-generation service in one standalone desktop
application. You can develop a song from an idea, edit the resulting lyrics and
music style, generate multiple recorded versions, and keep the inputs and audio
files together in a reusable project.

The screenshots show the actual application in an offline demonstration, using
sample model responses and local audio fixtures. The demonstration follows the
same project, generation and download workflow as an authenticated session. It
does not consume Venice or Suno credits. Available models, song results and
download requirements depend on your account.

## 1. Workflow at a glance

1. Create a music project in a parent directory of your choice.
2. Authorize your Suno account and choose a music-generation model.
3. Enter a song idea and choose a Venice text model.
4. Generate the lyrics and musical style, then review the editable draft.
5. Select a target duration and an audio download format.
6. Submit the song to Suno and wait for the two takes.
7. Download the MP3 or WAV files and listen to the takes.
8. Revise the song, generate more versions or reopen the saved project later.

To take a downloaded recording into Audio Post-Processing and NLVE, use
**Import Suno Take…** in the [Production Project manager](venice-ai-production-user-manual.md).
It copies the chosen take and the lyrics saved for its generation.

## 2. Installation and startup

You need Python 3.10 or newer and a desktop environment that supports PySide6.
To generate music, use an account with access to the [Suno MCP service](https://suno.com/mcp).
To use Venice for songwriting, you also need a Venice API key and available
inference credits.

From the repository root, create a virtual environment and install the
suite's shared Python dependencies.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python suno-ai-music-project.py
```

If you have already installed the music application in a virtual environment,
activate that environment and launch the script. Use the same dependency file
when updating an existing installation.

![The initial Suno music project window with the project creation and account controls available](../images/suno-music-project/01-startup.png)

The editor is on the left and the generation history is on the right. The status
bar at the bottom reports connection, songwriting, generation and download
progress. Drag the divider between the two panes to adjust their widths.
Use **Settings → Theme → Light** or **Dark** to change the appearance instantly.
The application remembers your selected theme for future launches. On a
compact display, the complete workspace remains available by scrolling within
the fitted application window.

## 3. Connect the two services

Venice and Suno have separate authentication and billing systems.

| Service | Authentication | Used for |
| --- | --- | --- |
| Venice AI | `VENICE_API_KEY` | Text model discovery, lyrics and music-style generation |
| Suno | OAuth login with your Suno account | Music model discovery, song creation and audio downloads |

### Suno account authorization

See the [Suno OAuth setup guide](suno-oauth-setup.md) for detailed desktop and
remote authorization, credential storage, and connection troubleshooting.

1. Open **Settings → Suno Authorization Browser…** to choose the desired Chrome
   profile, or use the system default browser. The profile choice is remembered
   for future Suno authorizations, including terminal authorization.
2. Select **Connect / Refresh Models** in the upper-right corner of the window.
3. On the first connection, the application opens Suno's authorization page in
   your browser. Sign in to your existing Suno account and approve access.
4. Return to the application and wait for **Suno account: connected**. The
   **Suno model** selector is populated with models available to your account.

If you opened the wrong browser profile, select **Cancel Connection**, change
the authorization browser in Settings, and connect again. Cancelling a pending
sign-in releases its local callback port.

The browser should be on the same computer as the running application for this
automatic authorization flow. The OAuth callback uses `127.0.0.1:8767`.
The client stores its credentials privately outside the project directory, at
`~/.local/share/suno-ai-music/oauth.json` by default on Linux. If
`XDG_DATA_HOME` is configured, it uses that directory instead. Later connections
reuse the saved authorization and refresh tokens as needed.

For initial authorization from a terminal, run the following command in the
application's virtual environment.

```bash
python -m modules.suno_mcp
```

If the sign-in browser is on another computer, run the manual authorization flow.

```bash
python -m modules.suno_mcp --no-browser
```

Open the authorization URL printed by the command in your browser. After sign-in,
copy the final redirected URL and paste it into the terminal prompt on the
computer running the command. The browser may report that it cannot reach
`127.0.0.1` because the callback belongs to the remote application's computer.
The URL contains a one-time authorization code. Treat it as a credential and
paste it directly into that terminal. The command reports the number of available
MCP tools once authorization succeeds.

### Venice API key

Use your existing Venice API key from the same environment where you run other
Venice tools.

```bash
export VENICE_API_KEY="your-api-key"
```

You can also place `VENICE_API_KEY` in a local `.env` or `venice.env` file, or
enter the key in the masked dialog when the application first needs it. A key
entered in the dialog is kept in memory for that application session.

After creating or opening a project, select **Refresh Models** beside **Venice
text model** to load the current catalog. The selected model is independent of
the Suno music-generation model. Keep the API key and Suno OAuth credentials out
of source control and project files.

## 4. Create a project

1. Select **New Project…** in the toolbar or the **File** menu.
2. Enter a project name. For this walkthrough, use `Northern Lights`.

![New Project dialog with Northern Lights entered as the project name](../images/suno-music-project/02-new-project.png)

3. Choose an existing parent directory, such as `~/Music/Projects`.
4. The application creates a project subdirectory, a JSON project file, and the
   audio, metadata and character folders. The project file and audio directory appear at
   the top of the window.

For this example, the directory structure is as follows.

```text
Projects/
└── Northern-Lights/
    ├── Northern-Lights.suno-music-project.json
    ├── audio/
    ├── characters/
    │   └── images/
    └── metadata/
```

Spaces in the project name become hyphens in the directory and file names. The
project name in the editor retains its original spelling. To continue an existing
project, use **Open Project…** and select its `.suno-music-project.json` file.
To prepare private character designs in the music project, open that JSON in
the [Character Editor](venice-ai-character-editor-user-manual.md). Its saved
definitions and images will reside in the project's `characters/` directory.

## 5. Choose the songwriting mode

The **Mode** selector provides two ways to prepare the input for Suno.

| Mode | How to use it |
| --- | --- |
| **Simple — describe the song** | Enter a description and select **Generate Songs (2 takes)** to let Suno create a song from the description. |
| **Custom — enter lyrics and style** | Specify your lyrics and the musical arrangement explicitly. Enter these yourself or generate them with a Venice text model. |

To create lyrics and a musical style with Venice, you can begin in either mode.
The application automatically switches to Custom mode after a successful draft.

### Enter a song idea

1. Enter `Northern Lights` as the optional **Song title**.
2. In **Song prompt**, describe the subject, mood, language, genre and any musical
   details you would like the model to incorporate.
3. Select **Refresh Models** beside **Venice text model** and choose the desired
   model. The example uses Qwen 3.8 Flash.
4. For this example, leave **Instrumental (no vocals)** unchecked, keep the
   **Suno model** at **Account default**, set **Target duration** to 180 seconds
   and choose **MP3 and WAV** as the download format.

Example prompt:

> Write a melodic progressive rock song about driving north under the aurora.
> Start intimate and build to a soaring chorus. Use clean vocals, warm synths
> and expressive electric guitar.

![Northern Lights project in Simple mode with a song idea, Venice text model, 180-second target and both audio formats selected](../images/suno-music-project/03-song-prompt.png)

## 6. Generate lyrics and music style with Venice AI

Select **Generate Lyrics and Style**. Venice uses the selected text model to
produce two coordinated text fields. The song title and target duration, when
specified, also inform the songwriting request.

The application temporarily disables the editing controls while it waits for
Venice. The status bar identifies the model being used.

![Venice songwriting in progress with the status bar identifying the selected text model](../images/suno-music-project/04-writing-draft.png)

When the response arrives, the application switches to **Custom** mode and
populates **Music style** and **Lyrics**. It also saves the draft, the original
song prompt and the Venice model ID in the project document.
The lyrics are automatically exported to `metadata/lyrics.txt` for use in a
music video. The file path appears beneath the audio output directory.

![Custom mode with the generated progressive rock style and verse and chorus lyrics filled in](../images/suno-music-project/05-custom-draft.png)

The two fields serve different purposes during song generation.

| Field | Include |
| --- | --- |
| **Music style** | Genre, mood, tempo, instrumentation, vocal style, arrangement and production. |
| **Lyrics** | Words to sing, line breaks and song structure. Section tags such as `[Verse]`, `[Chorus]`, and `[Bridge]` can indicate how the song is organized. |

For example, the music style might specify melodic progressive rock at 94 BPM
with analog synth pads, spacious guitar, clean lead vocals, intimate verses and
a soaring harmonized chorus. The lyrics can be edited separately without
changing those musical directions.

Review and revise both fields before generating audio. If you want Venice to
draft another version, change the song prompt or select another model and click
**Generate Lyrics and Style** again. The application asks before replacing
existing text.

For an instrumental piece, select **Instrumental (no vocals)** and click
**Generate Music Style**. The lyrics editor is disabled and Suno receives the
style and instrumental setting.

## 7. Set the Suno generation options

| Control | Purpose |
| --- | --- |
| **Song title** | Optional title for this generation (up to 256 characters). |
| **Song prompt** | Original song idea. In Simple mode, Suno receives a description of up to 3,000 characters. |
| **Music style** | Musical directions in Custom mode, up to 1,000 characters. |
| **Lyrics** | Custom song lyrics, up to 5,000 characters. |
| **Suno model** | Choose a model from the connected account or leave **Account default** selected. |
| **Target duration** | Choose **Auto** or a requested duration of 15–360 seconds. The final length depends on the result generated by Suno. |
| **Download format** | Choose **MP3**, **WAV (plan permitting)** or **MP3 and WAV**. |

Choose **MP3 and WAV** if you want both formats for each take. MP3 is convenient
for listening and sharing. WAV is useful for editing and music production when
your account supports it. Download access and any credit charges depend on your
Suno plan.

Select **Save Project** (`Ctrl+S` on Linux or Windows) to save any manual edits
before submission. Saving updates the exported lyrics file, and generating a
song also saves the current form, request and a numbered copy of its lyrics.

## 8. Generate two takes in Suno

1. Verify that **Suno account: connected** appears in the upper-right corner.
2. Select **Generate Songs (2 takes)** at the bottom of the editor. This sends the
   song request to Suno and uses your Suno generation credits.
3. A new numbered request appears in **Generation history**. The status bar
   reports submission and then waiting for the songs to finish.

![New Suno request in generation history while waiting for the two songs](../images/suno-music-project/06-generating-songs.png)

The application saves a unique request key before submission. Once Suno returns
the clip IDs, the application records them, waits until generation completes,
and downloads the requested audio formats. Each submission is tracked as one
numbered request with its own takes.

You can select **Pause** to stop local waiting or downloading after the current
operation reaches a safe point. Suno may continue generating the song remotely.
The saved request and clip IDs let you return to the results using **Resume /
Download**.

## 9. Download and resume

The application automatically attempts the chosen download formats for each
completed take. If Suno reports that a file requires a download credit, the
application displays a confirmation dialog naming the song and format.

![Confirmation dialog requesting approval to spend a Suno download credit on the Northern Lights WAV file](../images/suno-music-project/07-download-credit.png)

Select **Yes** to authorize the indicated download credit or **No** to leave that
file pending. The other outputs can still download normally.

In this example, both MP3 files are saved and both WAV files await confirmation.
The song generation status is `complete` for each take, but the overall request
is `partial` because of the pending WAV files.

![Two completed song takes with their MP3 files saved and WAV downloads requiring credit](../images/suno-music-project/08-partial-downloads.png)

To complete a pending download or recover an interrupted request:

1. Select a row for the relevant request in **Generation history**.
2. Select **Resume / Download**.
3. Wait for the application to recover the request or check its existing clips.
   Approve any requested download credits if you want those files.
4. Review the MP3 and WAV columns. **Saved** indicates that the application has
   downloaded that format into the project's audio directory.

Resuming uses the original submission and its saved download-format choices.
Successfully downloaded local files are reused when they are valid. If a request
was interrupted before clip IDs were received, the saved request key allows
recovery within Suno's 24-hour retry window. After that window, check your Suno
library before submitting a new generation to avoid potentially paying twice.

## 10. Listen to the results and locate the files

Once the requested MP3 and WAV files are available, the two takes are listed
under the same request number with **Saved** in both format columns.

![Completed Suno music project with two takes, each saved as MP3 and WAV, and the second take selected](../images/suno-music-project/09-completed-project.png)

1. Select a take in **Generation history**.
2. Click **Play Audio** or double-click the row to listen to the local output.
   Select the **WAV** column to prefer WAV playback when available. Selecting
   another column normally plays the MP3 first, with the other format as a
   fallback.
3. Use **Stop Playback** to stop listening.
4. Select another take to compare the different performances.
5. Select **Open Folder** to locate the project's audio files in the file manager.

Files use the project name, request number, take number and a shortened clip ID
as their filename. The completed example contains four audio files.

```text
Northern-Lights/
├── Northern-Lights.suno-music-project.json
├── audio/
│   ├── Northern-Lights-001-take-01-demo-take-01.mp3
│   ├── Northern-Lights-001-take-01-demo-take-01.wav
│   ├── Northern-Lights-001-take-02-demo-take-02.mp3
│   └── Northern-Lights-001-take-02-demo-take-02.wav
├── characters/
│   └── images/
└── metadata/
    ├── lyrics.txt
    └── Northern-Lights-001-lyrics.txt
```

Actual clip IDs are supplied by Suno. The `metadata/` folder is available for
related files, such as additional lyric drafts, notes, or album artwork.

### Generate drums from a guitar recording

1. Open or create a music project. Choose **File → Guitar to Drums…**, then
   **Import Guitar WAV…**. The app copies the original WAV into the project.
2. Edit **Drum style** and select **Generate Drums**. Suno receives the guitar
   recording and generates a cover. The app picks a completed take and requests
   instrument stems. This stage uses your Suno cover and stem credits. If Suno
   asks for a download credit, the app prompts before spending it.
3. The app uses Suno's beat maps for the uploaded guitar and the cover to align
   the drums. When the WAV is ready, select **Export Drum WAV…**. In your DAW,
   place the WAV at the same start position as the original guitar file. The WAV
   matches the guitar's sample rate and duration, with silence wherever the
   drum stem does not cover the guitar's timeline. Listen through section transitions
   to check the fit.

![Guitar to Drums dialog with an imported recording and an aligned drum WAV ready for export](../images/suno-music-project/10-guitar-to-drums.png)

The workflow needs FFmpeg and FFprobe on PATH and a Suno account with access to
audio uploads, covers and instrument stems through MCP. It downloads Suno's MP3
stem and pitch-preserves it when rendering the stereo WAV.

**Pause** stops local work at the next safe point. Reopen this dialog and select
the guitar recording to **Resume** an unfinished job. The upload, raw stem and
aligned output belong to the portable project under
`audio/guitar-drums/<recording-id>/`. Use **Open Audio Folder** to find
`guitar.wav`, the downloaded `suno-drums.mp3`, and the aligned `drums.wav`.

If the cover adds an intro, changes the arrangement, or lacks usable beat
analysis, audition the original and the raw stem. Pick at least two corresponding
beats, ideally near the start and end, and enter their timestamps in seconds in
the guitar and Suno beat-time fields. For example, if guitar beats at 0.40 and
8.40 seconds match drum beats at 0.75 and 9.10 seconds, enter `0.40, 8.40` and
`0.75, 9.10` respectively. Add pairs around tempo changes as needed. Select
**Align Drums** to render again from the cached stem. Clearing both fields
returns to automatic alignment.

### Use the lyrics in the Venice AI Video Project

The `metadata/lyrics.txt` file contains the most recent saved vocal lyrics. For
a particular recording, use its request-specific lyrics file to match the
number in the audio filename. Both lyric exports contain UTF-8 text, retain
the sung lines and omit bracketed Suno song directions such as `[Verse]` and
`[Chorus]`. The full original lyrics remain in the Suno project document.

1. Open the Venice AI Video Project application and create or open a video
   project.
2. Select the desired MP3 or WAV from the Suno project's `audio/` directory as
   the soundtrack.
3. On the new-project wizard's **Project media** page, select the matching
   numbered file from `metadata/` using **Lyrics file**. In an existing video
   project, select **Import Lyrics** on the **Music & Subtitles** tab instead.
4. Review the imported lyrics, then generate and align subtitles to the chosen
   audio take. Review the timing against what Suno actually sings.

Each new generation with custom lyrics has its own numbered file. A project
that already contains a lyrics file created or edited by another application
may use a suffixed name to preserve that file. The current export path appears
in the project header, and the generation-specific path appears in its history
details. Instrumental requests and Simple mode requests have no submitted lyrics
to export. Opening older projects exports their previously saved custom lyrics.

## 11. Revise, save and reopen a project

To explore more performances, edit the music style or lyrics, adjust the Suno
model or change the target duration. Select **Generate Songs (2 takes)** for a
new request. Previous requests and audio files remain in the project under
their original request numbers.

Select a history row to inspect the exact request details in the pane below the
table, including lyrics, style, model, original Venice songwriting prompt and
output paths when available. Scroll the pane to read the entire record.

The JSON project document saves the current editable draft, the selected models,
the songwriting source prompt, each Suno request, clip IDs, output formats,
statuses, and project-relative audio paths. The current draft can be saved
independently through **Save Project** and is also saved when the project closes.

To move a project to another location, keep the JSON file and its subdirectories
together. Use **Open Project…** to reopen the saved document, or pass its path
when starting the application.

```bash
python suno-ai-music-project.py \
  "$HOME/Music/Projects/Northern-Lights/Northern-Lights.suno-music-project.json"
```

The current draft, model selection and generation history are restored. The
project uses relative paths so its local audio files remain accessible after
moving the entire directory.

## 12. Common issues

| Symptom | What to do |
| --- | --- |
| The songwriting controls are disabled. | Create or open a project first. Enter a prompt, refresh the Venice model catalog and select a text model. |
| Venice requests fail to authenticate. | Verify `VENICE_API_KEY` in the environment where you launched the application. Restart after correcting the key. |
| Venice returns incomplete lyrics or invalid song text. | Refine the song prompt or choose a different Venice text model and generate again. Existing text is retained when the request fails. |
| The Suno browser sign-in does not return to the application. | Use a browser on the same computer, or use the manual terminal authorization procedure in section 3. |
| The Suno model list is empty or outdated. | Select **Connect / Refresh Models** again. The account default is also available. |
| The request is interrupted or paused. | Select the request and use **Resume / Download**. Check Suno's library first if an unconfirmed submission is more than 24 hours old. |
| A WAV file shows `requires_credit`. | Use **Resume / Download** and approve the requested credit, or use the available MP3. |
| Playback fails. | Verify that the selected audio exists under `audio/` and that the system has a Qt-compatible audio output. You can open the file directly in another media player. |
| The application is busy while closing. | Wait for Venice or account authorization to finish. For a Suno generation, the application requests a pause. Close it again once the operation has finished. |

## 13. Related documentation

- [Repository README](../README.md)
- [Venice AI text model catalog](https://docs.venice.ai/models/text)
- [Venice AI chat completions](https://docs.venice.ai/api-reference/endpoint/chat/completions)
- [Suno MCP service](https://suno.com/mcp)
- [Venice AI Video Project User Manual](venice-ai-video-project-user-manual.md)

The downloaded soundtrack and matching lyric export can be used together in the
Venice AI Video Project when you are ready to develop a music video.

## Browse your existing songs from the terminal

The [Suno Library CLI](suno-library-user-manual.md) reuses this application's saved authorization browser and credentials. Run `python suno-library.py list` from the suite environment to view completed songs, or export metadata and lyrics for other projects without generating music.
