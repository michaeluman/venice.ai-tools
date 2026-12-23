# Venice.ai Tools

## From creative idea to finished media

**Write stories. Compose songs. Create images. Direct videos. Bring them all together.**

Venice.ai Tools is a collection of Python desktop applications that puts the
creative capabilities of Venice AI and Suno to work in practical multimedia
production workflows. It gives writers, musicians, visual artists, independent
filmmakers, content creators, and prompt engineers a way to develop an idea,
experiment with its creative direction, and carry it through to finished media.

The suite handles much of the repetitive production work involved in requesting
generations, organizing assets, coordinating audio and video, and producing
usable files. Creators can devote more of their attention to the story, the
performance, the imagery, and the final presentation.

Each application can be used on its own, and its outputs can become the starting
point for other tools in the collection. A song can become a music video, a
story can become a narrated production, and a single image can become the
opening frame of a cinematic sequence.

Each graphical tool provides a File menu with Quit and a Help menu with an
About dialog describing the tool and crediting its author, Michael Uman. The
View menu toggles full-screen mode with `F11`. The
File menu also provides Light and Dark themes, with the selected appearance
remembered for each application. The project editors use the File menu to
create and open their native projects.

## Turn a song idea into a complete music video

Music is one of the most powerful examples of how the tools work together. An
independent musician can develop an original song, explore different
performances, create custom visuals, synchronize the lyrics, and render a video
ready to review and share.

1. **Develop the song.** The Suno Music Project can turn a creative brief into
   editable lyrics and a coordinated musical style using a Venice text model.
   Refine the words, mood, genre, instrumentation, and arrangement to suit the
   intended performance, or supply lyrics and style of your own.
2. **Find the right performance.** Generate two takes through Suno, listen to
   them in the application, and retain the versions you like. MP3 and WAV
   downloads, where available under the connected account, stay organized with
   the project and its corresponding lyric files.
3. **Enhance the soundtrack.** Import recorded demos or generated music in Audio Post-Processing. Position recordings, separate vocals and instruments, adjust the mix and effects independently, and export the refined soundtrack.
4. **Establish the visual identity.** Generate illustrations, locations,
   portraits, and title artwork with Venice. Use the Character Editor to
   generate front, side and back views of recurring subjects, save character
   descriptions, and refine the art through successive prompt-driven edits.
   Reference-based generation combines the available views into one image per
   character so the model can see the character from several angles.
5. **Build the visual production.** Import the chosen soundtrack into the Video
   Project Builder or Music Slideshow. Both can prepare a timeline that covers
   the song, giving the creator a framework for introducing scenes, characters,
   imagery, and visual changes as the music unfolds.
6. **Synchronize and finish.** Import the lyrics, isolate the vocals with Demucs,
   and use faster-whisper to help establish timing. Review the resulting
   subtitle cues, design a title card, and render an MP4 with FFmpeg using the
   original soundtrack and optional on-screen lyrics.

The **Suno Music Project** can also generate drum accompaniment from a guitar WAV.
It imports the original recording, requests a Suno cover and drum stem, and aligns
the separate drum WAV to the guitar's timeline. The project saves intermediate
files so alignment can be revised without repeating generation. See the
[guitar-to-drums workflow](suno-ai-music-project-user-manual.md#generate-drums-from-a-guitar-recording).

![Suno Music Project showing an editable song draft, generation history and two downloaded takes](../images/suno-music-project/09-completed-project.png)

*The Suno Music Project keeps songwriting, alternate performances, and file
downloads together. Screenshot from the application's offline demonstration.*

## Keep a music video production together

The **Production Project** manager brings a downloaded Suno take and its
generation lyrics into one portable folder. Open the recording in Audio
Post-Processing and publish successive mixes, then build an editable
NLVE timeline from the mix you choose. The timeline keeps that WAV and
its imported visuals when the production folder moves. See the
[Production Project user manual](venice-ai-production-user-manual.md).

## Enhance a recorded or generated performance

The **Audio Post-Processing** app brings local stem separation, waveform
editing, mixing and audio enhancement into a portable project. Import and
position multiple recorded or generated audio files. Work with each complete
recording or split it independently into four or six Demucs stems, including vocals, drums, bass and other
instruments, with guitar and piano available in the six-stem model.

The timeline groups recordings and their stems on a common time axis with
independent left and right waveforms. Each recording and its stems can be moved
together to a different start time.
Audition and loop selected sections, silence unwanted content on an individual
stem, split segments, apply fades, or cut and trim time across all tracks.
Edits and undo/redo history are retained in the project.

Each track has independent gain, balance, mute and solo, noise reduction,
three-band EQ, frequency cutoffs and compression. The ten-band graphic equalizer
supports live adjustment, built-in and user presets, and bypass. Monitor the
playback spectrum while adjusting the graphic EQ. Preview the selected track,
compare a rendered mix against the original, and export a peak-protected WAV
or individual enhanced stems for further production. The application keeps the
original and extracted audio in the project, with edit history and mixer
settings stored separately. The File menu provides the new, open, save and
quit commands. Processing requires FFmpeg and the shared Python environment, and
Demucs may download weights at first use.

![Audio Post-Processing timeline with synchronized source and stem waveforms](../images/audio-post-processing/timeline.png)

*A four-stem recording and an independent backing track positioned at three seconds.*

## Two ways to bring music to the screen

### Cinematic music videos

The **Suno Library CLI** can search and export the completed-song catalog, display each song's duration, retrieve lyrics, and retain a local searchable SQLite catalog using the Music Project's existing OAuth authorization and browser preference. It distinguishes same-title versions, checks whether a song requires a download credit, saves named MP3 or WAV audio with optional credit approval, and plays locally saved tracks with FFmpeg's `ffplay` player.

The **Video Project Builder** gives creators scene-by-scene control over a
long-form visual production. Establish an overall visual style, write the action
for each scene, and select recurring characters from the global or project-specific library.
Text-to-video, image-to-video, and reference-to-video models open up different
approaches to visual storytelling.
The project can generate an opening still or video title with its own selected
Venice model.

In image-to-video mode, the final frame of one scene becomes the starting frame
of the next, helping build continuity across a longer sequence. Compatible
reference-to-video models can use character images alongside descriptions to
guide their appearance. Individual scene files are retained so valid footage can
be reused when revisiting a production.

This workflow is ideal for ambitious music videos, cinematic trailers, and
narrative sequences that benefit from movement and carefully directed scenes.

### Illustrated music videos and lyric videos

The **Music Slideshow** offers a resource-efficient way to produce a compelling
visual companion for a song. Generate a series of illustrations or photographs,
use character references for a coherent cast, or import existing artwork. Each
slide has its own prompt and duration, and the application adjusts the final
slide to complete the soundtrack.

Adjustable FFmpeg transitions, title cards, and synchronized lyrics turn the image
sequence into a finished video. Choose cuts, fades, crossfades, dissolves, wipes,
slides, and other effects with a project-wide duration. The transitions fit inside
the existing slide timeline, preserving soundtrack and lyric timing. By using still
imagery and local assembly, this workflow can reduce generation costs and make
visual storytelling accessible even for projects where generating every second
as motion video would be expensive. A
slideshow made entirely from existing images can render locally without Venice
generation requests.

This makes it especially attractive for lyric videos, illustrated ballads,
concept albums, acoustic performances, and frequent music releases.

## Assemble and edit finished media

The **Non-linear Video Editor (NLVE)** brings existing video clips, still
images, voice recordings and music together on an editable multitrack
timeline. Its media bin keeps source files available for reuse. Place and
trim clips with timing dialogs or drag them to new positions on the timeline.
Create additional video, still, audio and subtitle tracks, add solid colors and
text title cards, and apply per-clip visual effects. Split clips at the
playhead or remove a time interval across all tracks with a ripple cut.

The editor mixes embedded video sound with independent mono or stereo audio
clips, supports SRT subtitle import and prepares a track-based playback preview
that loads silently until the user starts playback. On/Off and Solo controls
switch picture, audio and subtitle lanes live. Solo is a temporary audition,
while saved enable settings determine the export. The Audio Mixer adjusts each
video or audio lane’s gain and stereo balance during playback. Individual
clips can have audio fade-in, fade-out and convolution reverb, with all
settings retained in the editable project and applied to the export.
Save an editable JSON timeline and export an H.264/AAC MP4 at the chosen
dimensions. All processing takes place locally with FFmpeg.

![Non-linear Video Editor with a rendered preview and five timeline tracks](../images/nonlinear-video-editor/editor.png)

*A short test production with a video, still image, stereo recording, timed
subtitles and individual track controls.*

See the [Non-linear Video Editor user manual](venice-ai-nlve-user-manual.md).

## A creative toolkit for every stage of production

### Develop stories and narratives

The **Story Writer** provides a dedicated environment for long-form writing with
Venice chat models. Choose a model, define reusable genre instructions, and
develop material through a continuing conversation. Manuscripts, scripts,
treatments, narration, and visual concepts can all begin here.

Export writing in TXT, Markdown, or HTML, save an entire session for reference,
or turn the latest response into an MP3 narration. This is particularly useful
for creators who want to work in both written and spoken formats.

### Build and refine a visual library

The **Image Generator** makes it easy to explore creative directions through
multiple image variations, different models, aspect ratios, styles, and seeds.
Save complete prompt configurations and generation logs to capture the settings
behind successful results. Use the images for character references, storyboards,
cover art, backgrounds, title cards, or opening frames.

The **Image Editor** extends that process with natural-language revisions. View
each edit alongside the original or previous result, step back through the
history, and explore alternative directions from an earlier revision. This is a
particularly valuable way to fine-tune an image's mood, lighting, composition,
and details before committing it to a larger production.

![Image Editor comparing an original photograph against a warmer revision](../images/image-editor/04-first-edit.png)

*The Image Editor provides visual comparison and a revision history for the
selected image. Screenshot from the application's offline demonstration.*

The **Character Editor** provides a dedicated workspace to establish a cast's
visual identity. Describe each character, generate three turnaround views from
text or a reference image, and refine individual views using the Image Editor's revision workflow. Keep
widely reusable characters in the shared global library or save characters
within a particular project's own directory. The video and slideshow tools
use the selected character's description and available views, combining multiple
views into one reference sheet for reference-based generation.

![Character Editor showing the front, side and back views of a character](../images/character-editor/01-turnaround.png)

*The Character Editor keeps the character definition and three reference views
together. Screenshot from an offline demonstration.*

### Turn images into text

**Image to Text** turns a local PNG, JPEG, or WebP image into a description,
caption, alt text, or transcription. Choose from available Venice vision
models, edit the instructions, and compare estimated costs before sending the
image. The tool starts with Venice Uncensored 1.2 and supports both desktop
and command-line use. The desktop app remembers image and text export
directories across sessions, preselects the current image in the file picker,
and lets you save and reuse named custom prompts. An optional project archives
successfully described images under numbered project filenames starting at
revision `r01` and records every generated description. New projects create a
named folder in the selected parent directory. The desktop app remembers the
vision model and completion token limit. Save the project's current instructions
and generation settings, or copy the project with **Save Project As…**.
An open project also enables drag and drop onto the image preview.
Each successful description is automatically saved as a numbered TXT file. Revisit images,
instructions, and results in **Project History**.
The Settings menu provides a persistent description font and size preference.
The **Directory Catalog** tab queues local images for sequential vision requests,
shows editable filename and description suggestions with image previews, and
renames the approved files in place. A SQLite catalog in the scanned directory
stores the descriptions, SHA-256 fingerprints, and directory-relative links to the renamed images.

### Give images motion

The standalone **Video Generator** turns a single overall creative prompt into
a longer sequence of generated clips. It can start from an image or work from
text alone, using model-supported clip durations to plan the requested output.
The application coordinates segment prompts, generation, media validation, and
assembly into one MP4.

It is well suited to concept films, short promos, atmospheric footage, and quick
experiments with video models. A Classic Video Generator also provides a
dedicated, fixed one-minute image-to-video workflow using four Wan 2.7 clips.

### Give written content a voice

The **Text-to-Speech** application turns plain text, Markdown, and HTML documents
into spoken audio. Choose from supported voice models, queue multiple files,
review text extracted from HTML, and play completed MP3s in the application.
Long documents are automatically divided into manageable requests and
reassembled into one audio file per document.

Use it to create narrated stories, audio articles, spoken educational material,
or voice tracks for illustrated videos. A written piece from the Story Writer
can also be narrated directly or passed into the dedicated speech workflow for
batch processing.

## Built for creative iteration and practical production

The value of Venice.ai Tools extends beyond the number of generation features.
The applications are designed to help creators manage the work that takes place
between the first prompt and the final export.

- **More creative control.** Choose models, composition, framing, genres,
  characters, musical styles, and other supported settings. Preview individual
  results, compare variations, and improve them before committing to a full
  production.
- **Better visibility into spending.** Supported tools retrieve live model
  information and pricing, display available cost estimates before generation,
  and quote pending video scenes. This helps creators consider their budget
  while experimenting with different models and approaches.
- **Less repeated generation work.** The video builder checks existing scene
  footage for reuse, and the slideshow reuses generated images when their inputs
  remain the same. Suno Music Projects retain song requests and support resuming
  interrupted generation and download operations. Keeping completed work
  available can save time and avoid unnecessary generation charges.
- **Projects you can return to.** Music, video, and slideshow project documents
  record creative settings and track their files. Organized project directories
  make it easier to revisit a production, archive it, or bring its assets into
  another application.
- **Media you can take anywhere.** Export common formats including PNG, JPEG,
  WebP, MP3, WAV, MP4, Markdown, and SRT. Generated assets can be used with
  conventional image, audio, and video editing software as well.
- **A foundation for developers.** The repository contains readable Python
  implementations of Venice API integration, Suno's authenticated MCP service,
  live model discovery, background processing, cost estimation, and local
  media assembly. Shared Qt geometry handling keeps every desktop application
  usable across laptop screens, scaled desktops and changing monitor layouts.
  Command-line image editing and a model-metadata helper also provide useful
  starting points for custom scripts and integrations.

## What could you create?

| If you are making… | A useful workflow |
| --- | --- |
| An original song release | Draft lyrics and style, audition Suno takes, create cover artwork, and produce a captioned music video. |
| A fictional or illustrated story | Develop the narrative, generate recurring characters and settings, produce narration, and assemble an illustrated video. |
| A trailer or promotional clip | Develop the concept and visual style, generate key frames, and produce a multi-segment video. |
| An audio edition of written content | Queue articles or chapters for speech generation and export individual MP3s. |
| A library of reusable visual assets | Experiment with image models, save successful prompts, refine selected images, and reuse character references across productions. |

## Start creating

Venice.ai Tools is available on GitHub. The repository includes the Python
applications, shared dependencies, illustrated user manuals, and a Linux
installer with a Tkinter front end and a terminal interface. The Debian
package installs all of the applications, system dependencies, Python packages,
and applications-menu launchers for every user in a single APT installation.
The independent source installer supports a custom per-user installation
directory. Open the tools from your applications menu or Bash, or use Desktop
shortcuts created by the per-user installer. Run the tools on a computer with
a supported graphical desktop, Python 3.10 or newer, and the required
dependencies. Video rendering also uses FFmpeg.
Online generation requires the appropriate Venice API access or Suno
account authorization, and service credits, available models, and download
options depend on the connected services.

The project's original software and documentation are available under the
[GNU Lesser General Public License, version 3 only](../LICENSE), incorporating
the [GPLv3 terms](../COPYING.GPL). See the [copyright notice](../NOTICE).

Explore the applications, choose the workflow that fits your next idea, and
build a collection of creative assets you can keep developing with each new
project.

**[Explore Venice.ai Tools on GitHub](https://github.com/muman613/venice.ai-tools)**

[Installation and tool guide](../README.md#installation) ·
[Linux installer manual](linux-installer-user-manual.md) ·
[Suno Music Project manual](suno-ai-music-project-user-manual.md) ·
[Suno Library CLI manual](suno-library-user-manual.md) ·
[Audio Post-Processing manual](venice-ai-audio-post-processing-user-manual.md) ·
[Video Project Builder manual](venice-ai-video-project-user-manual.md) ·
[Image Editor manual](venice-ai-image-edit-user-manual.md) ·
[Image to Text manual](venice-ai-image-to-text-user-manual.md) ·
[Character Editor manual](venice-ai-character-editor-user-manual.md)
