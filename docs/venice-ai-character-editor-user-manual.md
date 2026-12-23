# Venice AI Character Editor

The Character Editor is a standalone workspace for reusable character designs.
Create a name, description and visual generation prompt, generate a matching
front, side and back view from text or reference images, and refine any of the three images using the existing
[Image Editor](venice-ai-image-edit-user-manual.md).

![Character Editor showing a project-local character with front, side and back views](../images/character-editor/01-turnaround.png)

*Offline demonstration using synthetic character illustration fixtures.*

## 1. Installation and startup

Follow the [suite installation guide](../README.md#installation), then open
**Venice AI Character Editor** from the applications menu or run:

```bash
venice-ai-character-editor
```

Use the File menu to create a character, open a project library, save the
character, or quit. Create the project itself in its corresponding video,
slideshow, or Suno music project application. The Help menu provides an About
dialog for the Character Editor.
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.

To open a particular project's character library directly, supply its project JSON.

```bash
venice-ai-character-editor "/path/to/project/song.venice-video-project.json"
venice-ai-character-editor "/path/to/project/song.venice-slideshow-project.json"
```

Suno music project JSON files can also be opened to prepare character assets
within the music project. The video and slideshow builders provide a
**Character Editor…** button that opens the editor with the current project.

The editor accepts `VENICE_API_KEY` from the environment, the supported local
`.env` or `venice.env` files, or the masked **API key** field. An API key is
required for generation and prompt-driven editing. Local library management,
image imports and previews work without one. Choose **File → Theme → Light**
or **Dark** to change the appearance. Your preference is remembered and also
applies to the integrated Image Editor window.

The window fits itself to the current display. On a compact or highly scaled
screen, scroll the editing workspace to reach model, preview and save controls;
the character-library pane remains independently usable.

![Character Editor in Dark theme](../images/character-editor/03-dark-theme.png)

## 2. Choose a character library

The **Character library** dropdown initially offers **Global Library**. Select
**Open Project…** and choose an existing video, slideshow or Suno project JSON
to add that project's library to the dropdown. Switch between the two libraries
as needed.

- Global characters are available to all video and slideshow projects and the
  standalone Image Generator.
- Characters in a project library are available in that particular project.
  The same name may exist in both libraries. The project builders display
  private characters with a `(Project)` suffix and store their selections
  independently of global selections.
- **Copy to Other Library** creates a draft copy of the selected saved
  character in the other library. Review the name and save the copy there.

Select **New Character**, or select an existing character in the list. Enter the
unique name, appearance and distinctive details in **Description**, and visual
style or other generation instructions in **Generation prompt**. Select
**Save Character** to persist the definition. **Reload** refreshes the active
library from disk.

Renaming or deleting a character can affect projects that reference its name.
When using the standalone editor, update affected scene or slide selections
in those projects after renaming. Deleting a library entry retains its image
files. A concurrent change to the selected character is reported at save time.
Reload to review the newer version before editing it again.

## 3. Generate the turnaround

1. Choose **Refresh Venice Models** to retrieve the current text-to-image and
   image-editing model selections. The initial model IDs are `venice-sd35` and
   `firered-image-edit`.
2. Choose the **Text-to-image model**, the **Image-to-image model**, and an
   **Aspect ratio** supported by the front model. A tall aspect ratio suits
   full-body character designs.
3. Select **Generate All 3 Views**. The editor requests a front-facing
   full-body image, then uses that exact result as the source for separate
   side-profile and rear-view edits. The description and generation prompt
   are included in all three requests. Each view has directions for a neutral
   pose, consistent clothing and proportions, and a plain background.
4. Review each image as it arrives. Venice generates each view separately, so
   inspect the results for visual consistency and correct orientation.
5. Select **Save Character** to publish the character and its three images to
   the selected library.

A complete new turnaround uses one text-to-image request and two image-editing
requests. If a subsequent request fails, the completed views are retained in
the draft. Select **Generate Missing Views** to complete the set using the
available front image. When a front image is already available, the missing
side and back views require only the image-to-image model and API key. You can
also use this feature on an older character with an existing single reference.
Model availability and charges depend on
Venice's current offerings and your account.

An existing single-image character appears in the **Front view** pane. When
multiple views are available, the video, slideshow and Image Generator
applications combine them into one reference sheet for reference-based generation.

## 4. Generate, import and edit individual views

Use **Generate from Image…** in any of the front, side or back panes to generate
that angle from a reference image.

1. Select a character or start a new one. Enter an optional description and
   generation prompt to guide the reference-based generation.
2. Choose the **Image-to-image model** and **Aspect ratio**. The selected ratio
   is used when the model supports it.
3. Select **Generate from Image…** beneath the view you want to create. Choose
   any available view of the current character or **Image file…** to select a
   PNG, JPEG or WebP reference. If the character has no images yet, the file
   chooser opens directly.
4. The editor sends the selected source image, character instructions and the
   requested angle to Venice in one image-to-image request. The request runs in
   the background. A successful result replaces the target view in the draft.
   The other views remain available, and a failed request retains the target's
   previous image.
5. Review the result and select **Save Character** once the character has a name.

For a completely image-based turnaround, generate the **Front view** from a
reference file and then select **Generate Missing Views**. The front image
serves as the reference for the two remaining angles.

Each view has its own **Import…**, **Edit…** and **Clear** buttons. Import PNG,
JPEG or WebP images to fill or replace the selected view. **Clear** removes the
view from the draft. Save the character to commit library changes.

Select **Edit…** to open the chosen view in an integrated Image Editor session.
The edit model can be changed within the session. Enter a prompt and select
**Apply Edit**. Use the comparison panes, **Undo**, **Redo**, **Reset to
Original** and revision history to refine the result.

![Integrated Image Editor showing the selected character front view and edit prompt](../images/character-editor/02-edit-view.png)

Select **Use This View** to return the selected revision to the character draft.
The other two views remain available in the character editor. Review the full
turnaround after editing and use **Save Character** to publish the chosen image.
The revision history is kept for the current editing session. If you close the
session without choosing a revision, its unaccepted edits are discarded after
confirmation.

## 5. Character storage and portability

The shared library is kept at the existing location.

```text
~/.local/share/venice-ai-video/
  characters.json
  images/
```

Each project has its own character directory next to its other resources.

```text
project/
  project.venice-video-project.json
  audio/
  images/
  characters/
    characters.json
    images/
  metadata/
  video/
```

New video, slideshow and Suno projects create `characters/images/` as part of
their directory layout. The `characters.json` file is created on the first
save to that library. The project organizer preserves the character directory
and its contents. Existing projects can save private characters without
changing their project JSON format.

Character records store names, descriptions, generation prompts and the three
image paths. Images are copied into the corresponding library and stored using
relative references. Existing global records with one image continue to load.
To move or back up a project with local characters, copy the whole project
folder. To back up the global library, copy its JSON and adjacent images
directory.

After saving, open the project's **Scenes & Characters** or **Slides** page and
select **Reload** or **Reload Character Library**, respectively. Check the
characters that should appear in the scene or slide. Reference-based generation
automatically arranges each character's available front, side and back views
from left to right on one image. The prompt identifies the sheet as views of the
same character. Each character uses one reference-image slot, even with all
three views. Single-view characters use their original image.

The combined JPEG is generated locally in `images/.reference-sheets/` and reused
until a source view changes. Edits to individual views therefore affect the next
generation request. The separate images remain editable in the Character Editor.
