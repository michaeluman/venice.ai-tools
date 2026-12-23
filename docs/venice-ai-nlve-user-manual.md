# Non-linear Video Editor user manual

The Non-linear Video Editor (NLVE) is a local PySide6 desktop application for
assembling video, still images, mono or stereo recordings, and subtitles.
It keeps the media bin separate from the clips placed on the timeline, so
the same source can appear in several places with different trims and effects.

## Start the editor

Follow the [suite installation guide](../README.md#installation). FFmpeg needs
the libx264 encoder, libass subtitles filter and afir convolution filter for
reverb. Open **Venice AI Non-linear Video Editor** from the applications menu
or run:

```bash
venice-ai-nlve
# Or open a saved timeline directly:
venice-ai-nlve path/to/film.nlve.json
```

The editor does not require a Venice or Suno account. It uses a fixed 30 fps
timeline and defaults to 1920 × 1080 output.

Use **File → New Project** (`Ctrl+N`), **Open Project…** (`Ctrl+O`), or
**Quit** with the standard platform shortcut (`Ctrl+Q` on Linux and Windows,
`Cmd+Q` on macOS). Select **Help → About Non-linear Video Editor…** for
the program description and author credit.
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.

![Editor window with media bin, preview, clip properties and timeline](../images/nonlinear-video-editor/editor.png)

The media bin is on the left, the program preview is in the center, and the
selected clip's properties are on the right. The shared timeline is below
these panels. Drag the splitter handles to resize the panels.

To open an existing timeline at startup, pass its `.nlve.json` path to
`venice-ai-nlve`. For a timeline inside a
[Production Project](venice-ai-production-user-manual.md), use **Open NLVE
Timeline** in the production window. That starts the timeline with the chosen
mix and copies external media imports into the production. **Clips → View
Production Lyrics…** displays lyrics when they were available at import.
**File → Save**
saves the current production timeline, and **Render MP4…** starts in
`exports/`.

## Import and place media

1. Select **Import media…** (Ctrl+I) and choose one or more files. The bin lists
   video or audio durations and the number of audio channels.
2. Double-click a file or select it and choose **Place selected asset…**.
3. Choose a compatible track. Enter the **Timeline start**, or select
   **Playhead** to place at the timeline cursor or **Append** to place after
   the last clip on the chosen track.
4. For video and audio, enter **Source in** to skip part of the original
   recording. Enter **Clip duration** to choose how much to use. For still
   images, set the amount of time the image remains on screen.
5. Set **Video effect** or **Audio gain** if applicable and select **Add clip**.

![Clip placement dialog for a video with a source trim and grayscale effect](../images/nonlinear-video-editor/place-clip.png)

Supported imports include common FFmpeg video and audio formats (MP4, MOV,
MKV, WebM, WAV, MP3, FLAC, M4A and Ogg) and still images readable by Pillow
(PNG, JPEG, WebP, BMP and TIFF). Additional formats may work if the installed
FFmpeg build supports them. Mono and stereo audio sources both use the same
audio tracks and mix to stereo in the output.

The standalone editor references original media from its existing locations.
Importing and trimming clips does not modify them. Choose **Media → Relink
selected asset…** if a file has moved. The replacement must have the same
media type and support all the source intervals already on the timeline.
Use **Media → Remove unused asset** to remove a bin entry after its clips
have been removed.

## Tracks and timeline editing

A new project starts with one subtitle track, one video track, one still
track and two audio tracks. Use **Add track…** to create more lanes of any
type. Select a track by clicking its name in the timeline, then use the
**Tracks** menu to rename, reorder, enable, disable or remove it.

Every timeline header has **On/Off** and **Solo** buttons. After building a
preview, click either button during playback or while paused:

- **On/Off** sets the track’s saved enable state. It immediately changes
  the preview, can be undone, and determines whether the track is included
  in the final export. Disabling a video lane also silences its embedded sound.
- **Solo** auditions just that lane, including an otherwise disabled lane.
  A soloed audio or subtitle track has a black picture background. Click
  Solo again or choose **Tracks → Clear solo** to restore the saved enable
  states. Solo is session-only and has no effect on the exported MP4.

![Timeline track controls with the still lane soloed](../images/nonlinear-video-editor/track-isolation.png)

- **Picture** uses the highest enabled video or still track with an active
  clip. Move a track up or down to change which picture takes priority.
  Source images and video fit inside the output frame with black bars as
  needed to preserve their display aspect ratio. Empty picture intervals
  render as black.
- **Audio** mixes the source audio of enabled video clips and the independent
  audio tracks. The sound from an enabled video clip remains audible even
  when a higher visual track covers its picture. Use **Include source audio**
  in the placement dialog to silence that clip, or disable its track. Audio
  gain is adjustable per clip from -60 to +12 dB. Video and audio tracks
  have their own mixer faders for volume and balance. A limiter protects
  the combined stereo mix.
- **Subtitles** appear over the composed picture. Text from simultaneous
  enabled subtitle tracks is combined in track order.

Clips on the same track cannot overlap. Overlapping clips on separate tracks
are permitted. The project duration extends to the end of the last placed
clip, including disabled tracks and any gaps.

Click a clip to select it and view its timing and effect in **Clip
Properties**. Drag it left or right to move it, or vertically to move it to
another track of the same type. The drag snaps near the playhead and
neighboring clip boundaries. Double-click a clip or choose **Edit clip…**
to adjust its start, duration, source-in point and other settings precisely.

The ruler shows elapsed time. Click it to set the playhead while retaining
the selected clip. Use the **Zoom** slider or **Fit** to adjust the visible
timeline range.

- **Split at playhead** (Ctrl+K) splits the selected clip at the playhead.
  Its two parts retain their corresponding source intervals.
- **Delete clip** (Delete) removes the selected clip and leaves a gap.
- **Ripple cut…** prompts for start and end times. The entire interval is
  removed from every track, including disabled tracks. Clips crossing the
  cut are trimmed and later material shifts earlier by the same amount.
  Select a clip before opening the dialog to use its range as the default.
- **Edit → Undo** (Ctrl+Z) and **Redo** (Ctrl+Shift+Z) reverse and reapply
  timeline, media-bin and track changes during the editing session.

The timecode uses hours, minutes, seconds and frames. Dialog times are in
seconds and snap to the nearest 30 fps frame.

## Effects, color screens, title cards and subtitles

Select a video or still clip's **Video effect** to apply grayscale, sepia,
high contrast, soft blur or horizontal mirroring. Effects are retained in
the editable project and applied during preview and final rendering.

Select **Color screen…** to add a solid-color clip, or **Title card…** to add
centered white text over a colored background. Both types can be placed on
video or still tracks. Choose the background using the color picker or
enter a hexadecimal color such as `#25405d`.

Select **Subtitle…** to enter a cue's text, start and duration on a subtitle
track. To import existing timed text, choose **Clips → Import SRT…**,
select the subtitle track and enter a time offset. Use zero to preserve the
SRT timings or the current playhead to shift the cues. The imported cues
can be moved, trimmed and edited just like other clips. Subtitle cues
are burned into the picture when rendering.

## Audio mixer and clip effects

Choose **Tracks → Audio Mixer** or click **Audio Mixer** in the toolbar to
open the mixer panel. Each video or audio lane has its own controls,
including the embedded sound on video tracks.

![Audio Mixer with independent volume and stereo balance controls](../images/nonlinear-video-editor/audio-mixer.png)

- **Volume** controls the lane’s contribution before it is mixed. Adjust
  from −60 dB to +12 dB. Zero retains the original lane level.
- **Balance** ranges from −100% (left only) through 0% (center) to +100%
  (right only). It attenuates the opposite stereo channel while retaining
  the original channel separation.
- Drag the sliders or enter precise values while the preview plays. Changes
  take effect as the short audio buffer is consumed, without restarting the
  playhead or rebuilding the preview. **Reset** returns both controls to zero.
- Volume and balance apply to the whole lane, including all of its clips.
  They are saved in the JSON project, can be undone, and apply to the final
  MP4. The existing On/Off and Solo controls still work.

Double-click an audio clip, or a video clip containing sound, to open its
clip properties and adjust its independent audio effects.

![Audio clip properties with gain, fade in, fade out and reverb controls](../images/nonlinear-video-editor/audio-effects.png)

- **Audio gain** changes only that clip, before the track mixer.
- **Fade in** and **Fade out** ramp the sound from or to silence over the
  selected durations in seconds. Durations snap to timeline frames and
  cannot exceed the clip length. Overlapping fades multiply. The timeline
  draws diagonal fade markers on the clip.
- **Reverb mix** blends a diffuse room convolution with the dry clip. 0%
  disables reverb; 100% is fully wet. **Reverb decay** adjusts the room’s
  decay from 0.1 to 5 seconds. The effect remains inside the clip duration,
  and fades are applied after reverb so a fade-out can soften the tail.
  A clip with reverb shows a Reverb label where its timeline width permits.
- Clearing **Include source audio** silences the clip while keeping its
  settings for later. The original recording is never modified.

Rebuild the preview after editing clip effects to prepare the processed
audio lanes. Track mixer faders then act live on those prepared lanes.
When splitting or ripple-cutting a clip, fades on its surviving original
edges are kept and shortened to fit; newly cut edges have no new fade.
Reverb and clip gain stay with the surviving pieces.

## Preview and export

1. Select **Build preview** (Ctrl+P). FFmpeg prepares temporary picture clips,
   rendered caption overlays and stereo audio lanes at up to 640 × 360. The
   first frame loads silently. Playback controls become available when the
   preview is ready. PyAV decodes the active picture and Qt plays the live mix.
2. Select **Play** or **Pause**, **Stop** to return to the start, or seek by
   clicking the ruler or dragging the preview slider. The preview position
   and the timeline playhead are synchronized.
3. Switch tracks on/off or solo them while the playhead continues. The
   short audio buffer introduces a small delay for sound changes. Available
   disabled tracks are prepared in advance. Track state, solo, mixer volume and balance, names and
   order can change without rebuilding. Rebuild after edits to media, clips or output
   dimensions. Preview preparation runs in the background and can be cancelled
   using **Cancel render**. Relink missing media before auditioning that lane.
4. Choose **File → Output size…** for 720p, 1080p, 4K, portrait, or square
   output. The current size is shown above the timeline.
5. Select **Render MP4…** (Ctrl+R), choose an output filename, and wait for
   the render to complete. The result is an H.264 MP4 at 30 fps with AAC
   stereo audio. Existing exports are only replaced after a successful
   render. Cancelling removes the partial result.

## Save and reopen

Select **File → Save** (Ctrl+S) or **Save as…** to write a versioned
`.nlve.json` file containing the media bin, track order, clip timing, effects,
title and subtitle text, clip audio gain, fades and reverb, track volume
and balance, and frame dimensions. Older projects load with neutral mixer
settings and clip effects disabled.

The project references source files by relative path when they are in the
project document's folder or a subfolder, and by absolute path otherwise.
Keep the originals available. To move a self-contained project, keep the
project file and its source files in the same relative folder structure.
Missing media are marked in the bin and can be relinked.

Use **File → Open Project…** to continue editing a saved timeline. The undo/redo
history, solo audition and cached preview are session data; build a new
preview when reopening a project. Track enable settings are saved.
