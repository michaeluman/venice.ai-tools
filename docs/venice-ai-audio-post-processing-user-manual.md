# Audio Post-Processing User Manual

Audio Post-Processing is a local desktop mixing and enhancement app for
human-recorded demos and AI-generated WAV tracks. Prepare a cleaner recording,
bring forward a vocalist, balance instruments, or make your own remix. The
original WAV is copied into a portable project and retained along with the
extracted source stems.

![Audio Post-Processing mixer](../images/audio-post-processing/mixer.png)

*Example six-stem mixer with synthetic local audio and vocal enhancement settings.*

## Installation and launch

From the repository root, activate the shared Python environment and install
the existing dependencies:

```bash
source .venv/bin/activate
pip install -r requirements.txt
sudo apt install ffmpeg
python venice-ai-audio-post-processing.py
```

The application uses FFmpeg, FFprobe, NumPy, PySide6 and Demucs. The first
extraction may need internet access to download model weights. Afterwards,
cached models can run locally. No Venice or Suno API keys are required. A CPU
can perform separation, although a compatible GPU can speed up the process.

## Create a project

1. Select **New from WAV…** and choose a recorded or generated WAV file.
2. Choose the parent folder for the new project. The application creates a
   uniquely named folder and copies the selected WAV into it.
3. Select **Play original** to audition the recording. Use the playback slider
   to seek, and adjust **Playback volume** for comfortable listening.
4. The mixer initially contains a single Original track, which can be enhanced
   and exported directly.

## Extract instruments and vocals

Choose a model in **Source separation**, then select **Extract stems**.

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
names that match.

## Mix and enhance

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
| Reset track enhancements | Restore the selected track's enhancement controls to defaults while retaining its mix settings. |

Use both cutoff controls to isolate a frequency band. For a recorded vocal,
try modest noise reduction and presence EQ, then compare against the
unprocessed recording. Gain and EQ are independent per track.

## Audition and export

- **Play original** plays the copied source WAV.
- **Render & play mix** renders and plays the current mixer settings. Use it
  again after changing controls. Original and mix playback use the previous
  playback position when switching.
- **Preview selected track** renders the selected track's effects, including
  its gain and balance. It is previewed separately from the rest of the mix.
- **Play / Pause**, **Stop**, and the seek slider control playback.
- **Export mix WAV…** creates the full mix using mute, solo, and master gain.
- **Export processed stems…** creates a uniquely named processed-stems folder
  in the chosen destination, containing each track with its own effects, gain,
  and balance. Mute, solo, and master gain do not affect individual exports.

The app renders stereo 44.1 kHz, 24-bit PCM WAV. If the calculated sample peak
would exceed 95% of full scale, the final render is attenuated uniformly to
avoid sample clipping. Each individual stem export is peak-protected separately.

## Save and reopen

Select **Save project** to write mixer settings to `project.json`. Use
**Open project…** to reopen that file. The original audio, stem files and
settings are retained in the same portable folder.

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
    remix.wav
    processed-stems-<unique-id>/
        01-Vocals.wav
        ...
```

Keep the entire project folder together when moving it. The mixer settings
are non-destructive, and the app protects raw project audio from project-level
exports. Store project recordings and generated media outside the repository.

## Troubleshooting

- **FFmpeg missing:** Install FFmpeg and confirm that `ffmpeg -version` and
  `ffprobe -version` work in the active terminal.
- **Demucs failure:** Activate the shared virtual environment. Confirm that
  `python -m demucs --help` works. The first use requires model weights; check
  the network connection or retry after installing the shared dependencies.
- **No audible tracks:** Unmute a track or change the solo selections.
- **Output sounds unchanged:** Render the mix again after editing it. The
  previous preview remains available until a new one is rendered.
- **Playback unavailable:** Check that a working system audio output device is
  configured. Mix and stem export can still process WAV files locally.

See the [Programming User Manual](Programming%20User%20Manual.md#18-audio-post-processing)
for Python integration.
