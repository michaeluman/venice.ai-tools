# Audio Post-Processing User Manual

Audio Post-Processing is a local desktop waveform editing, mixing and enhancement app for
human-recorded demos, generated songs and multitrack productions. Prepare cleaner
recordings, combine vocals and backing tracks, balance instruments, or make a
remix. Each imported recording is retained in a portable project along with
its extracted stems and timeline position.

![Audio Post-Processing timeline](../images/audio-post-processing/timeline.png)

*Example timeline with four separated stereo stems and a second recording positioned at three seconds.*

## Installation and launch

Follow the [suite installation guide](../README.md#installation), then open
**Venice AI Audio Post-Processing** from the applications menu or run:

```bash
venice-ai-audio-post-processing
```

The application uses FFmpeg, FFprobe, NumPy, PySide6, PyQtGraph, PyAV and Demucs. The first
extraction may need internet access to download model weights. Afterwards,
cached models can run locally. No Venice or Suno API keys are required. A CPU
can perform separation, although a compatible GPU can speed up the process.

The optional argument to `venice-ai-audio-post-processing` is an
existing audio `project.json`. When working in a
[Production Project](venice-ai-production-user-manual.md), use **Open Audio
Post-Processing** to open the imported Suno take. Save your edits here before
using **Publish Saved Mix** in the production window.

## Create a project

1. Select **File → New Project…** or **New from audio…** and choose one or multiple audio files.
2. Choose the parent folder for the new project. The application creates a
   uniquely named folder and imports the recordings, initially positioned at
   zero seconds.
3. Choose a recording from the **Recording** selector and select
   **Play recording source** to audition it. Use the playback slider
   to seek, and adjust **Playback volume** for comfortable listening.
4. The timeline and mixer contain a track for each recording. The first source
   is named Original within its recording group.

The importer accepts WAV, MP3, FLAC, M4A, AAC, Ogg, Opus, AIFF and WMA files
supported by the installed FFmpeg. WAV source files are copied directly. Other
formats are retained in the project and decoded to 44.1 kHz stereo WAV for
processing. Mono recordings are converted to stereo during processing.

## Import and position recordings

- Select **Import audio tracks…** in an open project and choose one or more
  recordings. Enter a start time in seconds (the current playhead is the
  default). Each imported file becomes a new track at that position.
- Select a recording in the **Recording** selector or click one of its timeline
  lanes. The current recording start appears next to the selector.
- Choose **Position…** to enter a new absolute start time, or click **Move to
  playhead** to place the recording at the current playback cursor.
- A recording and its extracted stems move together, retaining their edited
  audio and synchronization. Moving a recording later can extend the timeline.
  Moving it earlier retains the current timeline duration, which can be
  shortened using an all-track trim.
- Imports and moves are included in the undo and redo history. Undoing an import
  hides that recording from the timeline and mix, while the retained asset
  remains available to redo. Recordings imported after cuts are placed on the
  already-edited timeline.

## Extract instruments and vocals

Choose the recording and model in **Recording and source separation**, then
select **Extract stems**. Repeat for any other recording you want to separate.
The source reference stays visible, and that recording's mixer lane is replaced
by its own stem tracks. Other recordings retain their existing tracks.

| Model | Resulting tracks |
| --- | --- |
| 4 stems | Vocals, Drums, Bass, Other |
| 6 stems | Vocals, Drums, Bass, Guitar, Piano, Other |

The model estimates the component signals from a mixed recording. Instruments
beyond the supported categories are grouped in Other, and some overlap may be
audible in estimated stems. Experiment with the two models if a particular
instrument is hard to isolate. For six-stem extraction, piano and guitar
quality varies by recording.

Wait for processing to finish. **Cancel** stops the current operation.
**Open raw audio folder** opens the folder containing the current stems, or
the original audio folder before separation. Extracting again keeps the prior
stem files in their own folder and carries forward mixer settings for track
names that match within the recording. Shared and recording-scoped timeline
edits are retained, and stem-specific edits apply to matching stem names.
Extraction uses the selected recording's source WAV.

## Edit the timeline

Open **Timeline** to see all recordings and their extracted stems grouped on a
shared time axis. **Stereo L/R** shows independent left and right waveform
envelopes, with the left channel above the right. Clear it for a combined view.
Waveforms display the timeline edits. Gain, EQ and other mixer effects are heard
in prepared previews. Editing operations apply to both channels.

- Click a waveform to seek. Click its track name to select the track. The
  selected lane's name is highlighted, and its mute and solo controls are linked
  to the mixer.
- Drag horizontally to select a range. Drag the shaded region or its edges to
  adjust it. Enter seconds in **Start (s)** and **End (s)** for precise selection.
- Use the mouse wheel or **Zoom +** and **Zoom −** to zoom. Middle-drag to pan
  across time. **Fit all** and **Fit selection** zoom to the corresponding range.
- Choose **Mix**, **Selected track**, or **Recording source** as the selection playback
  and export target. Select **Play selection** to audition the range. Enable
  **Loop** to repeat the rendered range. **Export selection…** saves just that
  audio to a WAV.

Choose **Edit scope** before applying an operation. **All tracks** includes
every current recording, source reference and stem. **Selected track** applies
an operation to the highlighted lane. **Selected recording** applies it to
the highlighted lane's whole recording group, including stems extracted later.
After separation, editing a source reference independently affects only that
reference.

| Tool | Behavior |
| --- | --- |
| Split | Adds a segment boundary at the playhead. Double-click a segment to select the range between its boundaries. |
| Silence | Sets the selected range to silence while keeping its duration and alignment. |
| Ripple cut | Removes the selected range and closes the gap across all tracks. Available in All tracks scope. |
| Trim | In All tracks scope, retains only the selected range. In track or recording scope, silences the audio outside the range while retaining synchronization. |
| Fade in / Fade out | Applies a linear fade across the selected time range. |
| Undo / Redo | Steps through the timeline's edit history. Ctrl+Z undoes, and Ctrl+Shift+Z or Ctrl+Y redoes. |

Waveforms update in the background after edits. **Refresh waveforms** retries
waveform preparation if cancelled or unsuccessful. Edits are applied at 44.1 kHz
sample boundaries and recorded as instructions, so the audio assets remain
available for undo, redo and further processing.

## Mix and enhance

Select the **Mixer** tab.

![Audio Post-Processing mixer](../images/audio-post-processing/mixer.png)

Each row in the **Mixer** has the following controls.

| Control | Effect |
| --- | --- |
| Gain (dB) | Increase or decrease a track's level (−60 to +24 dB). |
| Balance | Adjust stereo balance from −100 (left) to +100 (right). Zero retains the original stereo balance. |
| Mute | Exclude the track from the mix. |
| Solo | Listen to selected soloed tracks in the mix. A muted track is excluded even when soloed. |
| Master gain | Adjust the final mix level before peak protection. |

Select a track row to edit its enhancement settings.

| Control | Effect |
| --- | --- |
| Noise reduction | FFT-based reduction of stationary background noise, 0–30 dB. Zero bypasses it. Start gently to avoid audible artifacts. |
| Bass · 120 Hz | Boost or cut lower frequencies by up to 18 dB. |
| Presence · 2.5 kHz | Boost or cut the midrange by up to 18 dB. |
| Treble · 8 kHz | Boost or cut higher frequencies by up to 18 dB. |
| High-pass cutoff | Attenuate frequencies below the selected Hz. Off bypasses this filter. |
| Low-pass cutoff | Attenuate frequencies above the selected Hz. 22050 Hz bypasses this filter. |
| Compression | Enable a fixed 3:1 compressor for louder peaks. |
| Reset track enhancements | Restore the selected track's enhancement controls, including graphic EQ, to defaults while retaining its mix settings. |

Use both cutoff controls to isolate a frequency band. For a recorded vocal,
try modest noise reduction and presence EQ, then compare against the
unprocessed recording. Gain and EQ are independent per track.

## Shape a track with the graphic equalizer

Open the **Graphic Equalizer** tab and choose a recording track or extracted
stem from the **Track** dropdown. This selection is linked to the mixer.

![Ten-band graphic equalizer with live playback spectrum](../images/audio-post-processing/graphic-equalizer.png)

Ten vertical sliders control the frequency bands at 31.5, 63, 125, 250 and
500 Hz, and 1, 2, 4, 8 and 16 kHz. Move a slider up to boost its band or down
to cut it, from −18 to +18 dB in 1 dB steps. You can also enter the gain in the
numeric field below each slider. Zero dB is flat for that band.

Use the **Preset** dropdown to apply a starting curve to the selected track.

| Built-in preset | Starting adjustment |
| --- | --- |
| Flat | Set every band to 0 dB. |
| Vocals | Reduce the low end and add upper-mid presence. |
| Drums | Emphasize bass drum weight and upper-frequency attack, with a modest low-mid cut. |
| Bass | Enhance low frequencies and reduce the highest bands. |
| Guitar | Trim low frequencies and emphasize the midrange. |
| Piano | Add modest body and upper-mid definition. |
| Spoken Voice | Reduce low-frequency content and emphasize speech presence. |
| Full Mix | Add a gentle low- and high-frequency lift. |

Adjust the sliders after choosing a preset to suit the recording. If the resulting
gains differ from every saved curve, the dropdown shows **Custom curve**.

- Select **Save preset…** and enter a name to save the current ten-band curve.
  Custom presets are available in the dropdown in all audio projects and persist
  between application sessions.
- To update a custom preset, adjust the curve, select **Save preset…**, enter its
  existing name and confirm the replacement. Names are case-insensitive and
  built-in preset names are reserved.
- Choose a custom preset and select **Delete preset…** to remove it from the
  library. Any track already using its curve retains those gain values.

Presets contain the ten band gains. Applying one retains the track's bypass
setting and the other mixer effects. The applied gains update live playback
and are saved directly in the project.

- **Bypass graphic EQ** temporarily skips all ten bands while retaining their
  gain settings for that track.
- **Reset to flat** sets the selected track's ten bands to 0 dB.
- The three-band EQ, cutoffs, noise reduction and compression in **Mixer**
  work alongside the graphic EQ. **Reset track enhancements** resets all of
  these effects as well as the graphic EQ and its bypass setting.
- Select **Preview selected track** or **Render & play mix** and move the sliders
  while listening. Graphic EQ gain and bypass changes affect the active preview
  as the short audio buffer plays through, without restarting playback. In a mix,
  the change applies to the selected audible track. Mix, selection and processed
  stem exports include the current EQ settings.

The **Live playback spectrum** displays the combined stereo audio being sent to
playback, across 20 Hz to 20 kHz on a logarithmic frequency axis. The vertical
axis shows spectral levels in dBFS before playback volume. A quieter signal
appears lower on the chart. When you increase or decrease a band's gain, listen
for the change and watch the corresponding frequencies. **Bypass graphic EQ** is
useful for comparing the processed and bypassed sound. Pausing, stopping or
seeking clears the old spectrum. **Play recording source** displays the source
reference's spectrum without applying graphic EQ.

Each track's curve and bypass setting are saved with the project. Existing
projects open with flat graphic EQ bands.

## Audition and export

- **Play recording source** auditions the selected recording's reference at the
  current playhead, including relevant timeline edits and positioning.
- **Render & play mix** prepares and plays the current mixer settings. Prepare
  another preview after changing other mixer effects, gain, balance, mute or solo.
  Source and mix playback use the previous
  playback position when switching.
- **Preview selected track** renders the selected timeline or mixer track's effects, including
  its gain and balance. It is previewed separately from the rest of the mix.
- **Play / Pause**, **Stop**, and the seek slider control playback and the shared
  waveform playhead. Seeking outside a rendered selection clears that preview.
  Select a full-audio playback button, or **Play / Pause** to render the mix from
  the new playhead.
- **Export mix WAV…** creates the full mix using mute, solo, and master gain.
- **Export processed stems…** creates a uniquely named processed-stems folder
  in the chosen destination, containing each track with its own effects, gain,
  and balance. Mute, solo, and master gain do not affect individual exports.

The app exports stereo 44.1 kHz, 24-bit PCM WAV. If the calculated sample peak
would exceed 95% of full scale, the final render is attenuated uniformly to
avoid sample clipping. Each individual stem export is peak-protected separately.
Live preview uses short-block peak protection so that EQ can change while
playing. Live EQ and compression operate on the prepared timeline audio, while
export processes the source filters before timeline edits. This can result in
level or filter-transient differences around edits and loud peaks.

## Save and reopen

Select **File → Save Project** (`Ctrl+S`) or **Save project** to write
recording associations, mixer settings and timeline edit history to `project.json`.
Use **File → Open Project…** (`Ctrl+O`) or **Open project…** to reopen that
file. All recording assets, stem files and settings are retained in the same
portable folder. Older single-recording projects can be opened directly, with
their existing edits retained. Version 1 projects start with an empty edit
history. Undo and redo history persists across project sessions.

The File menu also includes **New Project…** (`Ctrl+N`) and **Quit** with the
standard platform shortcut (`Ctrl+Q` on Linux and Windows, `Cmd+Q` on macOS).
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.
The window prompts for unsaved changes when opening, creating or quitting a
project. **Help → About Audio Post-Processing…** displays application information
and credits Michael Uman as the author.

Example project layout:

```
Demo-audio-<unique-id>/
    project.json
    audio/
        original.wav
        stems-<unique-id>/
            htdemucs_6s/
                vocals.wav
                drums.wav
                bass.wav
                guitar.wav
                piano.wav
                other.wav
        recording-<unique-id>/
            source.wav
            input.flac
            stems-<unique-id>/
                htdemucs/
                    vocals.wav
                    ...
    remix.wav
    processed-stems-<unique-id>/
        01-Vocals.wav
        ...
```

Keep the entire project folder together when moving it. The mixer settings
and timeline edits are non-destructive, and the app protects raw project audio from project-level
exports. Store project recordings and generated media outside the repository.

## Troubleshooting

- **FFmpeg missing:** Install FFmpeg and confirm that `ffmpeg -version` and
  `ffprobe -version` work in the active terminal.
- **Demucs failure:** Verify Demucs with
  `"<install-directory>/current/venv/bin/python" -m demucs --help`. For a source
  checkout, use its virtual environment's Python. The first use requires model
  weights. Check the network connection or retry after installing the shared dependencies.
- **No audible tracks:** Unmute a track or change the solo selections.
- **Output sounds unchanged:** Check whether graphic EQ is bypassed and whether the
  selected track is audible in the preview. Prepare a new mix after changing
  the other mixer controls.
- **Playback unavailable:** Check that a working system audio output device is
  configured. Mix and stem export can still process WAV files locally.

See the [Programming User Manual](Programming%20User%20Manual.md#18-audio-post-processing)
for Python integration.
