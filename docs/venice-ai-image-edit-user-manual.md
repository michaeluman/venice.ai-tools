# Venice AI Image Editor — User Manual

The standalone Image Editor (`venice-ai-image-edit.py`) edits an existing image
using natural-language instructions and a Venice image-to-image model. It shows
the original and current image side by side. Each successful edit becomes the
source for the next request, and the history lets you revisit and export any
earlier revision.

The screenshots in this manual show the actual application running an offline
demonstration. The sample catalog and edit results were supplied locally to
illustrate the workflow without using Venice inference credits. Live model
availability, prices and generated results may differ.

## 1. Requirements and installation

You need Python 3.10 or newer, a Venice API key, sufficient API balance for image
edits, and a desktop environment supported by PySide6. The shared Python
dependencies include PySide6, Requests and Pillow.

Follow the [suite installation guide](../README.md#installation) to install
the editor and its dependencies.

Provide your API key through the `VENICE_API_KEY` environment variable. The
editor also accepts a key in a local `.env` or `venice.env` file, or directly
in its masked **API key** field. A key entered in the window is used for the
current application run. Keep API keys out of source control.

```bash
export VENICE_API_KEY="your-api-key"
```

The [Character Editor](venice-ai-character-editor-user-manual.md) also opens this
editing workspace for individual character views. In that session, use
**Use This View** to return the selected revision to the character draft.

## 2. Start the editor and choose a model

Open **Venice AI Image Editor** from the applications menu or run:

```bash
venice-ai-image-edit
```

The File menu opens an image, saves the selected revision, or quits the editor.
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.
The Help menu provides **About Venice AI Image Editor…**.

The model catalog loads automatically if the key is available at startup. If
you enter the key after starting the application, select **Refresh Models** to
retrieve the catalog. The initial default editing model is
`firered-image-edit` (FireRed). The previously selected model is remembered
between runs.

![Image Editor at startup with a model selected and the image panes empty](../images/image-editor/01-startup.png)

The main window contains the following controls.

| Control | Purpose |
| --- | --- |
| **API key** | Supplies the credential for requests to Venice. |
| **Editing model** | Selects a model from the catalog or accepts an individual model ID. |
| **Refresh Models** | Reloads model IDs, pricing and supported output settings. |
| **Resolution** | Selects an output tier when the model offers this choice. |
| **Aspect ratio** | Matches the input image automatically or requests a supported framing. |
| **Enhance prompt** | Requests optional Venice prompt enhancement at additional cost. |
| **Base edit** | Displays the estimated base USD price for one edit with the selected model and resolution. |
| **Open Image…** | Opens a source image and starts a new edit session. |
| **Compare with** | Selects the original image or the current revision's immediate parent for the left preview. |
| **Edit prompt** | Contains the natural-language instructions for the next edit. |
| **Edit history** | Lists every successful revision and its source. Select a row to change the current image. |
| **Apply Edit** | Sends the selected image and prompt to Venice. |
| **Save Image As…** | Exports the selected revision. |

Prices and constraints are supplied by Venice. A disabled resolution or aspect
ratio selector means the catalog has no selectable settings of that type for
the current model. The base price excludes possible input-image and enhancement
charges. You can check the [Venice image-editing guide](https://docs.venice.ai/guides/media/image-editing)
and [model catalog](https://docs.venice.ai/models/image) for model details.

## 3. Open an image and write the first edit prompt

1. Select **Open Image…** and choose a PNG, JPEG or WebP file.
2. Verify that the image appears in both preview panes. The right pane is the
   current image and the source for the next request. Initially, both panes
   display the original.
3. Select an editing model. For the first test, leave the resolution at
   **Model default** and the aspect ratio at **Match input (auto)**.
4. Enter a short instruction in **Edit prompt**. Describe the change and
   identify parts of the original you want to preserve.

The source should contain between 16,384 and 33,177,600 pixels (width times
height) and be smaller than 25 MB. If the file does not meet these requirements,
resize or re-encode a copy of the image before opening it.

In this walkthrough, the original is a blossom photograph and the first edit
applies a warmer color grade. Enter the following prompt.

> Give the photograph a warm, golden-hour color grade. Preserve the composition
> and the blossom details.

![Original cherry blossom photograph loaded in both panes with the first edit prompt entered](../images/image-editor/02-open-and-prompt.png)

The character counter below the prompt reflects the selected model's maximum
prompt length. The **Apply Edit** button becomes available when you have an
image, a key, a model ID and a nonempty prompt within that limit.

## 4. Apply the first edit

Select **Apply Edit** or press `Ctrl+Enter`. The status bar reports that the
request is in progress, and an activity indicator appears at the bottom of the
window. Editing and history controls are disabled while the request is running
and are enabled again when it completes.

![Image Editor displaying the progress indicator while submitting the first edit](../images/image-editor/03-applying-edit.png)

After a successful response, the right preview displays the result, the left
preview still shows the original, and **Edit 1** appears in the history. The
app automatically selects the new revision as the source for the next edit.
Both previews show their respective image dimensions and formats underneath.

![Original blossom photograph on the left and a warm amber version on the right, with Edit 1 selected](../images/image-editor/04-first-edit.png)

Check the composition and important details before continuing. The original
file is retained throughout the session.

## 5. Apply a second edit and compare revisions

Leave **Edit 1** selected. Replace the prompt with the next instruction and
select **Apply Edit** again.

> Convert the current image to black and white with stronger contrast,
> preserving the blossom details.

The selected current image is submitted along with the new prompt. Once the
second edit completes, the history identifies it as `Edit 2 ← Edit 1`.

Set **Compare with** to **Previous revision** to compare the warm image
directly with the new monochrome version.

![Edit 1 in warm color on the left and Edit 2 in black and white on the right, with Previous revision selected](../images/image-editor/05-compare-previous.png)

Use **Original image** to compare all accumulated changes against the initial
photograph. Changing the comparison selection affects only the left preview.
The right preview always displays the currently selected editing source.

## 6. Undo, redo and create an alternate version

| Action | Effect |
| --- | --- |
| **Undo** | Selects the current revision's parent. |
| **Redo** | Restores the most recently undone revision. |
| **Reset to Original** | Selects the original image while retaining all generated revisions. |
| **Edit history** selection | Selects that exact revision as the current image. |

Select **Undo** once from Edit 2. The current image returns to Edit 1 and
**Redo** becomes available.

![Edit 1 selected again after undo, with Edit 2 still in the history and Redo enabled](../images/image-editor/06-undo.png)

You can also select any revision directly in the history, then enter a new
prompt to develop an alternate version from that image. For this walkthrough,
select Edit 1 and use a different instruction.

> Apply a cool blue-toned treatment to the current image, keeping the blossom
> details.

Apply the edit. The history now contains both `Edit 2 ← Edit 1` and
`Edit 3 ← Edit 1`. Edit 2 remains available, and Edit 3 is selected as the latest
result. Hover over a generated history entry to view its full prompt, source
revision and editing model.

![A blue-toned alternate Edit 3 beside its warm source, with Edit 2 and Edit 3 both descending from Edit 1 in the history](../images/image-editor/07-alternate-edit.png)

This lets you explore more than one version of a treatment and return to a
preferred image at any point in the session.

## 7. Save a revision

1. Select the desired original or edited image in **Edit history**.
2. Confirm the right preview is the image you want to export.
3. Select **Save Image As…**.
4. Choose a destination folder, filename and supported file format, and select
   **Save**. The default derived filename includes the revision number, such
   as `cherry-blossoms-edit-03.png`.

![Save Image dialog with a suggested filename ending in edit-03.png](../images/image-editor/08-save-dialog.png)

The status bar shows the saved file path when the export succeeds. You can
select a different revision in the history and save that image as well.

![Image Editor showing the saved file path in the status bar after exporting Edit 3](../images/image-editor/09-saved.png)

PNG is a good format for retaining image quality across further edits. JPEG
and WebP are also available when you need a different output format. Exporting
a transparent image as JPEG replaces transparency with white.

The source image file is protected from being overwritten through the editor.
Choose a different filename for your exports.

### Starting another image or closing the application

The edit history lives in memory for the current session. Opening a different
image starts a fresh history, and closing the application ends the session.
The application prompts before discarding any generated revision that has not
been saved. Save each version you wish to keep. To resume work in a later
session, open a previously exported image as the new source.

The application remembers the selected model, window geometry, and the last
input and export directories between runs. If the saved geometry came from a
larger or disconnected monitor, the window is resized and moved into the
current display before it opens.

## 8. Command-line operation

The same program supports command-line use without opening the GUI. With
`VENICE_API_KEY` configured (or a local key file available), list the current
editing models, base USD prices and privacy labels.

```bash
venice-ai-image-edit --list-models
```

Perform an individual edit from the terminal. Replace the example input and
output filenames with your own image paths.

```bash
venice-ai-image-edit \
    --input cherry-blossoms.jpg \
    --output cherry-blossoms-edit-01.png \
    --model firered-image-edit \
    --prompt "Give the photograph a warm, golden-hour color grade. Preserve the composition."
```

Repeat `--prompt` to perform consecutive edits on the previous API result.

```bash
venice-ai-image-edit \
    --input cherry-blossoms.jpg \
    --output cherry-blossoms-final.png \
    --model firered-image-edit \
    --prompt "Give the photograph a warm, golden-hour color grade." \
    --prompt "Convert the current image to black and white with stronger contrast."
```

The command saves to the specified output path after each successful edit. If
a later request fails, the output file contains the last successful result.
Use individual commands with different output filenames to retain every
intermediate result on disk. Each prompt makes a separate editing request.

| Option | Description |
| --- | --- |
| `--input PATH` | Source PNG, JPEG or WebP file. |
| `--output PATH` | Output filename, which must differ from the original. The extension determines the format. |
| `--prompt TEXT` | Editing instruction. Repeat to apply successive edits. |
| `--model ID` | Model ID to use. Defaults to `firered-image-edit`. |
| `--resolution TIER` | Optional model-supported resolution, e.g. `2K`. |
| `--aspect-ratio RATIO` | Optional supported aspect ratio, e.g. `16:9` or `auto`. |
| `--enhance-prompt` | Request paid prompt enhancement. |
| `--safe-mode` / `--no-safe-mode` | Override the API key's safe-mode setting. |
| `--list-models` | Print the available editing models and their base prices. |
| `--help` | Print the command-line options. |

### Python module for automation

The reusable module `modules/image_edit.py` contains the API calls, image
validation, file export and edit-session history. It can be imported from a
Python application without importing PySide6.

```python
from modules.image_edit import EditImage, EditSession, edit_image

session = EditSession(EditImage.from_file("cherry-blossoms.jpg"))
model = "firered-image-edit"

prompt = "Give the image a warm color grade."
result = edit_image(session.current.image, prompt, model=model)
session.add(result, prompt, model)

prompt = "Convert the current image to black and white."
result = edit_image(session.current.image, prompt, model=model)
session.add(result, prompt, model)

session.current.image.save("cherry-blossoms-final.png")
```

## 9. Troubleshooting

| Symptom | What to check |
| --- | --- |
| Model refresh fails | Verify the API key and internet connection, then select **Refresh Models**. |
| Base edit price says unavailable | Refresh the model list. Manually typed IDs may have no local pricing metadata. |
| Apply Edit is disabled | Verify that an image and API key are present, a model is selected and the prompt is within the character limit. |
| Source image cannot be opened | Check the file format, integrity, size and pixel count. |
| Resolution or aspect ratio is disabled | The selected model has no corresponding selectable constraint in the catalog. Try another model if you require it. |
| Venice reports HTTP 401 | Check the API key. |
| Venice reports HTTP 402 | Check your available Venice API balance. |
| Edit fails or times out | Read the error dialog. Verify the model settings, connection and API availability before applying the edit again. The current image remains selected. |
| The result changed too much | Return to an earlier revision and make the next prompt more explicit about the details to preserve. |
| Save fails | Choose a supported filename extension, a writable directory and a name different from the original. |

The currently selected revision can be reused after an API error. Only a
successful response adds a new entry to the history.

## Screenshot image credit

The demonstration photograph is *Cherry Tree in Lakones* by Elena Stravoravdi,
distributed with [Ubuntu Wallpapers](https://launchpad.net/ubuntu-wallpapers)
under the [Creative Commons Attribution-ShareAlike 4.0 International license](https://creativecommons.org/licenses/by-sa/4.0/).
The photograph was resized and color-treated for the illustrative edit results.
The photograph and its adaptations within the screenshots are available under
the same license.
