# Production Project user manual

Use a production project to take a downloaded Suno recording through Audio
Post-Processing and into the Non-linear Video Editor (NLVE). The production
folder holds the copied recording and lyrics, editable native project files,
published mixes, and media imported into NLVE.

## Start a production

Follow the [suite installation guide](../README.md#installation), then open
**Venice AI Production Project** from the applications menu or run:

```bash
venice-ai-production
```

Choose **File → New Production…**, enter a name, and choose its parent
folder. The app creates a new folder named for the production. To return to it,
choose **File → Open Production…** and select `project.venice-suite.json` in
that folder. You can also pass the manifest as a command-line argument.
Use **File → Quit** to close the production manager and **Help → About Venice
AI Production Project…** for its program description and author credit.
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.

![Production Project window with a selected Suno take, lyrics and the first published mix](../images/production-project/workspace.png)

The screenshot uses a local WAV and a sample Suno project.

## Import a Suno take and its lyrics

1. In [Suno Music Project](suno-ai-music-project-user-manual.md), download the
   chosen take as WAV or MP3.
2. In Production Project, choose **Import Suno Take…** and open the
   `*.suno-music-project.json` file. Select the generation and take by number.
   If both formats are downloaded, the importer uses WAV.
3. Review the lyrics in the production window. The importer uses the saved
   lyrics for that generation, or the lyrics from its original request if the
   export is missing. Instrumentals and takes without saved lyrics leave the
   pane empty.

Importing copies the recording and lyrics into the production. You can do it
offline after downloading the take, and the original Suno project stays usable
with its own files and generation history.

## Edit and publish a mix

1. Select the Suno take and choose **Open Audio Post-Processing**.
2. Make your edits and use **File → Save Project** in Audio
   Post-Processing. You can edit the complete recording or separate stems
   first. See the [Audio Post-Processing manual](venice-ai-audio-post-processing-user-manual.md).
3. In the production window, choose **Publish Saved Mix**. The app reads the
   saved mixer and timeline settings and renders a stereo WAV. Publish again
   after saving further edits to create another numbered mix.

Each publication creates a separate WAV. A timeline opened for an earlier mix
continues to use that mix.

## Edit and render in NLVE

1. In **Published mix**, select the revision you want to edit and choose
   **Open NLVE Timeline**. The first time you open it, NLVE gets an audio clip
   that starts at zero. Reopening that mix opens the same timeline.
2. Add stills, video, or title cards in the [Non-linear Video Editor](venice-ai-nlve-user-manual.md).
   Files imported from outside the production are copied into it. Use the
   NLVE Audio Mixer to balance the published mix against other timeline
   recordings, and set per-clip fades or reverb if needed. These edits apply
   to the timeline and video export; the published WAV revision is preserved.
3. Use **Clips → View Production Lyrics…** to read the imported lyrics.
   Create **Subtitle…** clips in NLVE or import a timed SRT from the **Clips**
   menu. Lyrics
   from Suno have no timecodes. Review the cues against your chosen mix after
   edits that change timing.
4. Choose **File → Save** to retain the editable timeline, then
   **Render MP4…**. The suggested destination is the production's `exports/`
   directory.

## Move or back up a production

Save your edits and close the production, audio, and editor windows. Move the
entire production folder, including `work/`, `media/` and its `.nlve.json`
files. Open `project.venice-suite.json` in the new location, select the mix, and
open its timeline to continue editing or render again. No Suno account or
original download folder is needed to reopen or render the copied media.

| Location | Contents |
| --- | --- |
| `project.venice-suite.json` | Production name, imported takes, and published mix revisions. |
| `work/` | Native Audio Post-Processing projects, their source files, and copied lyrics. |
| `media/mixes/` | Published WAV revisions. |
| `media/imports/` | Media brought in from outside the production by NLVE. |
| `*.nlve.json` | Editable timeline for each mix opened in NLVE. |
| `exports/` | Suggested location for finished MP4s. |
