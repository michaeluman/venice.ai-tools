# Venice AI Image to Text

Use a Venice vision model to describe an image, write alt text, or transcribe
visible writing. The app accepts local PNG, JPEG, and WebP images up to 25 MB.

## Open the app

Run `venice-ai-image-to-text` after using the
[Linux installer](../README.md#install-for-the-current-linux-user). You can also
choose **Venice AI Image to Text** in the applications menu. From the source
checkout, activate the shared Python environment and run
`python venice-ai-image-to-text.py`.

Use **File → New Project…**, **Open Project…**, **Save Project**,
**Save Project As…**, **Close Project**,
**Open Image…**, **Scan Directory…**, **Save Text…**, **Save Prompt…**, or **Quit**. Use
**Help → About Venice AI Image to Text…** for the application information.
Use **View → Toggle Full Screen** (`F11`) to enter or leave full-screen mode.
Use **Settings → Description Font…** to adjust the description display.

Set `VENICE_API_KEY` in your environment or in a local `.env` or `venice.env`
file. You can also enter it in **Venice API key** in the desktop app.

## Describe an image

1. Select **Open Image…** and choose an image.
2. Select a **Vision model**. On first launch, the default is **Venice Uncensored 1.2**.
   Select **Refresh Models** to reload available models and prices from Venice.
3. Edit **Instructions** or choose a saved prompt for the result you want.
   For example, enter “Transcribe the visible text, preserving line breaks.”
4. Set **Max tokens** and review **Cost**. The limit includes reasoning
   tokens when the model uses them. The desktop app remembers the selected
   vision model and token limit across restarts.
5. Select **Describe Image** to send the image and instructions to Venice.
   A project saves each result automatically. In standalone mode, use
   **Copy Text** or **Save Text…** to keep the result.

![Image to Text showing a local image preview, vision model, cost estimate, and description](../images/image-to-text.png)

*Desktop app running with a local sample image and a mocked Venice response.*

### Work with a project

1. Click **New Project…** or choose it from **File**. Select the parent
   directory where the project should live, then enter the **Project name**
   and click **OK**. The app immediately creates a folder with that name,
   the project manifest, and the `images/` and `descriptions/` directories.
   For example, choosing `Documents/Projects` and naming the project
   `Cedar Lake` creates `Documents/Projects/Cedar Lake/`.

   ![New Project name dialog after selecting the parent directory](../images/image-to-text-new-project.png)
2. Open an image from your source directory, or drag and drop one PNG, JPEG,
   or WebP file onto the image preview. The drop site is available while a
   project is open and ready for another image. Click **Describe Image** to
   generate its description.

   ![Empty project image preview labeled as a drag and drop site](../images/image-to-text-drop-site.png)

   After Venice returns a description, the app saves the original image bytes
   in the project's `images/` directory with a name such as `Cedar Lake-001-r01.png`.
   Each newly archived source image starts at revision `r01`.
   Once the image, description file, and project record are saved, the app
   removes the source file.
   Failed requests leave the source in place. If a source changes while a request
   is running, the app archives the described snapshot and keeps the changed file.
3. After each successful description, the app automatically saves a numbered
   story such as `Cedar Lake-001.txt` in the project's `descriptions/` directory.
   Each new description gets its own number. **Save Text** can save a copy again
   or restore a missing file. It reuses the existing file when the contents match.
4. Continue opening images from your source directory. The app moves and names
   each described image in the same project. Describing an archived image again
   adds another description linked to that image using its existing filename.

Choose **Project History** to select a previously archived image, preview it,
and select any of its generated descriptions. The browser shows the original
instructions and model, the result, and its numbered story name.
Use **Copy Text**, **Save Text**, or **Open in Describe** to work with that
image again. The project manifest also stores the full generated text.

![Project History displaying a numbered image and its generated stories](../images/image-to-text-project-history.png)

Use **File → Save Project** (`Ctrl+S`) to save the current vision model,
token limit, and instructions in the project manifest. Successful descriptions
also update these settings automatically. **Save Text** (`Ctrl+Alt+S` while
a project is open) exports the selected description as a numbered TXT file.

Choose **File → Save Project As…** (`Ctrl+Shift+S`), select the destination
parent directory, and enter a name for the copy. The app creates an independent
project directory containing the recorded history, images, and exported stories,
renames copied files using the new project name, and switches to the copy.

![File menu showing Save Project, Save Project As and Save Text](../images/image-to-text-project-menu.png)

Use **Open Project…** to reopen its directory and continue working. Missing
description text files from older projects are restored automatically from the
saved history. **Save Project** also restores missing text files. The saved
vision model, token limit, and instructions are restored when available. The whole
project directory is portable and contains the manifest, archived images, and
exported stories. Use **Close Project** to return to the standalone workflow.
If project archiving fails after a successful description, **Save Project** or **Save Text** retries
the local archive using the current result without making another Venice request.

### Save custom prompts

1. Enter the instructions you want to reuse.
2. Click **Save Prompt…** beside the instructions or choose **File → Save Prompt…**.
3. Enter a recognizable name and click **OK**. The prompt is stored locally in
   your application preferences and is available in the prompt dropdown after restarting.
4. Choose a saved prompt from the dropdown to load its complete text into **Instructions**.
   You can edit it before describing an image. Choose **Default instructions** to restore the built-in prompt.

To update a saved prompt, edit its instructions, click **Save Prompt…**, and
confirm replacement of the existing name. Enter a different name to save a
separate prompt. To remove a saved prompt, select it, click **Delete…**, and
confirm. Its current text remains in the instructions editor until you edit it
or choose another prompt.

### Description font

Choose **Settings → Description Font…**, select a font family and point size,
and click **OK**. The description text in **Describe**, **Project History**, and **Directory Catalog**
uses the selected font immediately. The preference is remembered across restarts.

![Description Font dialog with font family and size controls](../images/image-to-text-description-font.png)

### Open and save locations

**Open Image…** remembers the directory of the last source image you successfully
opened. While an image is loaded, opening the file picker again selects that
image in the list if it is still in the source directory. After a project moves
the image, the picker returns to the remembered source directory. After
restarting the app, the picker opens in the remembered source directory.

![Open Image dialog with the loaded cedar-lake-poster.png selected](../images/image-to-text-open-dialog.png)

Outside a project, **Save Text…** initially suggests a `.txt` file beside the source image. After
you save a description, subsequent saves suggest the current image's name in
the last successful export directory, even after restarting the app. You can
choose a different directory whenever you save. Canceling or encountering a
file error keeps your previous directory preference.

![Save Description dialog returning to the descriptions directory and suggesting forest-trail.txt](../images/image-to-text-save-dialog.png)

### Cost and billing

The USD estimate uses current model rates, approximate text and image tokens,
and the full completion token limit. Image token counts depend on the model,
so actual charges can differ. The app shows the amount Venice reports after
the request when it is available. If pricing is missing, **Cost** reports that
the estimate is unavailable. Requests can still run with the selected model.

## Catalog a directory of images

1. Select **Directory Catalog** or **File → Scan Directory…**. Click
   **Scan Directory…** and choose the folder containing the images to organize.
   The app queues PNG, JPEG, and WebP files directly inside the folder, including
   uppercase extensions. Subdirectories and symbolic links are skipped. Choose
   a folder outside Image to Text projects to protect their archived image links.
2. Select a **Vision model** and **Max tokens** above the tabs. Check the images
   to include and click **Generate Suggestions**. The app sends a separate
   Venice request for each included unfinished image. The queue displays the
   original filename, generated filename, description, and request status.
   **Stop After Current** pauses the queue after the current request has finished.
3. Select each row to see the image and read the full description. Edit
   **Suggested filename** and **Description** as needed. The original file
   extension is preserved. The read-only **SHA-256 fingerprint** identifies
   the exact bytes sent to Venice and can be copied for verification.
   Generated names that collide with existing names or
   other suggestions receive a numbered suffix. Failed images display their
   error when selected. Use **Generate Suggestions** to retry unfinished
   included images, or uncheck images you wish to skip.

   ![Directory Catalog showing image previews, the review queue, and editable suggestions](../images/image-to-text-directory-catalog.png)

4. When every included image has a suggestion, click **Approve & Apply…** and
   confirm the dialog. The app renames the approved files in the selected
   directory and saves their descriptions to `image-descriptions.sqlite3`.
   Files keep their original bytes, and existing filenames are protected from
   replacement. If a proposed name conflicts or a source has changed since
   generation, the app reports the error before applying the batch. The queue
   marks successfully applied images **Saved**.

Scanning and previewing suggestions leave the files in place. The directory
chooser remembers its last location. Unapplied suggestions are kept in memory
until the queue is replaced or the app is closed. The app asks before
discarding generated suggestions.

The SQLite database contains an `image_descriptions` table with `image_path`
(the current filename relative to the database directory), `original_name`
(the filename before approval), `description`, `model`, `sha256` (the 64-digit
hexadecimal SHA-256 fingerprint of the image file's bytes), and
`updated_at`. Keep the database alongside its images when moving the directory
to preserve the links. Scanning and applying an already cataloged image updates
its record to the new filename and description. Open the database in a SQLite
viewer or query it with the SQLite command-line utility, if installed:

```bash
sqlite3 image-descriptions.sqlite3 'SELECT image_path, sha256, description FROM image_descriptions;'
```

The application uses the Python standard-library SQLite driver. No separate
database server is needed.

## Command line

List vision models and their USD rates, then use an ID from the first column
to select a model. `--estimate-only` fetches model pricing and reads the image
locally. It sends no image to Venice.

```bash
venice-ai-image-to-text --list-models
venice-ai-image-to-text ./reference.png --model venice-uncensored-1-2 \
    --prompt "Write concise alt text." --max-tokens 1024 --estimate-only
venice-ai-image-to-text ./reference.png --model venice-uncensored-1-2 \
    --prompt "Write concise alt text." --max-tokens 1024 > description.txt
```

Use the same model, prompt, and token limit on both commands to estimate a
particular request. During generation, the CLI sends the estimate, charges
reported by Venice, and any warnings to standard error. Standard output
contains the description, so it can be piped or redirected.
