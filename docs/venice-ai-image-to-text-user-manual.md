# Venice AI Image to Text

Use a Venice vision model to describe an image, write alt text, or transcribe
visible writing. The app accepts local PNG, JPEG, and WebP images up to 25 MB.

## Open the app

Run `venice-ai-image-to-text` after using the
[Linux installer](../README.md#install-for-the-current-linux-user). You can also
choose **Venice AI Image to Text** in the applications menu. From the source
checkout, activate the shared Python environment and run
`python venice-ai-image-to-text.py`.

Set `VENICE_API_KEY` in your environment or in a local `.env` or `venice.env`
file. You can also enter it in **Venice API key** in the desktop app.

## Describe an image

1. Select **Open Image…** and choose an image.
2. Select a **Vision model**. The initial choice is **Venice Uncensored 1.2**.
   Select **Refresh Models** to reload available models and prices from Venice.
3. Edit **Instructions** for the result you want. For example, enter
   “Transcribe the visible text, preserving line breaks.”
4. Set **Max tokens** and review **Cost**. The limit includes reasoning
   tokens when the model uses them.
5. Select **Describe Image** to send the image and instructions to Venice.
   Use **Copy Text** or **Save Text…** to keep the result.

![Image to Text showing a local image preview, vision model, cost estimate, and description](../images/image-to-text.png)

*Desktop app running with a local sample image and a mocked Venice response.*

The USD estimate uses current model rates, approximate text and image tokens,
and the full completion token limit. Image token counts depend on the model,
so actual charges can differ. The app shows the amount Venice reports after
the request when it is available. If pricing is missing, **Cost** reports that
the estimate is unavailable. Requests can still run with the selected model.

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
