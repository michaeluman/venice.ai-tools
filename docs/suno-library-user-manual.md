# Suno Library CLI

The `suno-library.py` command-line utility reads completed songs in your own
Suno account, exports metadata and lyrics, keeps a local SQLite catalog, and
downloads MP3 or WAV audio for local playback. It uses the same official MCP
connection as the Suno Music Project GUI. Credit-required downloads need your
explicit approval.

## Setup and browser profiles

From the repository root, activate the suite's virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

In the Suno Music Project GUI, select **Settings → Suno Authorization Browser…**
and choose your preferred Chrome profile (or the system browser).

```bash
python suno-library.py login
```

When needed, this opens the selected profile; the existing saved OAuth grant
is reused when valid. Both programs use the same OAuth client registration,
token file, and callback port 8767. Only one sign-in should be attempted at
a time; avoid concurrently refreshing the shared credentials. A browser
profile change selects the browser for the *next* authorization, not the
account associated with an already cached token.

If changing Suno accounts, close the GUI and run `logout` first (this removes
the shared local authorization for both applications). Select your desired
Chrome profile in the GUI and then log in again. Use a different local
catalog database for the new account to avoid mixing tracks. The GUI and
CLI intentionally share a single active Suno authorization; separate
simultaneous account sessions are not supported.

For remote authorization, use the shared manual callback flow:
```bash
python suno-library.py --no-browser login
```
Open the printed URL in any browser, authorize and paste the final redirect
URL into the terminal when requested. See [Suno OAuth setup](suno-oauth-setup.md).
No API key or Venice account is required. For local playback, install FFmpeg
with `ffplay` on your `PATH` (on Ubuntu or Debian, `sudo apt install ffmpeg`).

## Commands

```bash
python suno-library.py list
python suno-library.py list --visibility private
python suno-library.py list --downloaded
python suno-library.py search "Splashing Down"
python suno-library.py versions "Splashing Down"
python suno-library.py export --format json -o songs.json
python suno-library.py export --format csv -o songs.csv
python suno-library.py lyrics "A Perfect World" -o lyrics.txt
python suno-library.py lyrics TRACK_UUID -o lyrics.txt
python suno-library.py sync
python suno-library.py sync --with-lyrics
python suno-library.py list --offline
python suno-library.py search "Splashing Down" --offline
python suno-library.py export --offline --format json -o catalog.json
python suno-library.py link TRACK_UUID ~/Videos/A-Perfect-World/project.json
python suno-library.py tools
```

The CLI follows the server's pagination cursor (up to 50 songs per request)
and deduplicates by track ID. All versions with different IDs are retained.
The table view used by `list` and `search` includes each track's UUID, creation
date, duration in `MM:SS` (whole seconds), and title. Tracks with missing or
invalid duration metadata display `--:--`. This also applies to offline lists.
When lyrics search matches multiple versions, select the desired ID and retry.
Lyrics retain their original section markers; instrumentals may have no lyrics.
JSON preserves the received metadata; CSV uses selected fields and escapes
formula-like strings. Output files replace the specified path atomically;
omitting `-o` writes to stdout. Search and list accept `--workspace-id`,
`--visibility`, `--liked`, `--downloaded`, and `--origin`.

The default local catalog is
`$XDG_STATE_HOME/suno-library/library.sqlite3` or
`~/.local/state/suno-library/library.sqlite3`. It is separate from the shared
OAuth credential file. A sync upserts tracks and does not delete records
which disappear remotely. Existing lyrics and locally linked video projects
are preserved. `--with-lyrics` retrieves details for each track, which can
take time. The offline commands require a prior sync, and use only cached data;
offline filtering is limited to title/style search.

To use a different catalog, specify global flags before the subcommand:
```bash
python suno-library.py --db ~/Music/suno-personal.sqlite3 sync
python suno-library.py --db ~/Music/suno-personal.sqlite3 list --offline
python suno-library.py --state-dir ~/.local/state/suno-work sync
```

## Check and download audio

Use the track UUID from `list` or `search`, or enter the song title. If several
versions match, the CLI lists numbered choices with their IDs and durations.
Use `versions` to inspect those choices before downloading and `--version N`
to select one by number. The library numbers are ordered by creation time,
then by UUID when timestamps match. Suno's library metadata has no original
take index, so these numbers identify the current library results. Use the
track UUID when you need to identify a particular recording permanently.
Use `list --downloaded` to find songs Suno marks as previously downloaded.
According to [Suno's download rules](https://help.suno.com/en/articles/13926209),
re-downloading an unlocked song in an available format uses no additional
download credit. WAV availability depends on your plan.

```bash
python suno-library.py versions "A Perfect World"
python suno-library.py check-download "A Perfect World" --format both
python suno-library.py check-download "A Perfect World" --version 2 --format both
python suno-library.py download TRACK_UUID --format mp3
python suno-library.py download "A Perfect World" --version 2 --format both --free-only
python suno-library.py download TRACK_UUID --format wav --free-only
python suno-library.py download TRACK_UUID --format both --directory ~/Music/Suno
```

`check-download` asks Suno about the specified format without confirming a
credit or fetching the audio file. It reports whether the download is available
without a credit, needs one credit, or is still being prepared. A file being
prepared can be checked again later. The default format for `check-download`
and `download` is MP3. Select `--format both` to request MP3 and WAV separately.

`download` checks for up to eight minutes while Suno prepares each file and
saves the audio when Suno supplies an HTTPS download URL. If preparation times
out, use `check-download` to check again later. If a credit is needed, answer `y` or
`yes` at the terminal prompt to spend it. With `--free-only`, or when running
without an interactive terminal, credit-required downloads are skipped. The
command returns a nonzero exit status if any requested format is skipped or
fails. Retry a skipped or failed format with the same command. Completed local
files with valid audio signatures are reused.

The default audio directory is `$XDG_STATE_HOME/suno-library/audio/` or
`~/.local/state/suno-library/audio/`. New downloads use filenames such as
`A Perfect World - TRACK_UUID.mp3` and, when using `--version 2`,
`A Perfect World - version 02 - TRACK_UUID.wav`. Unsafe filename characters
are replaced and overlong titles are shortened. The full UUID keeps separate
recordings distinct. Previously downloaded files with UUID-only names and
files using older song titles are recognized and reused by their UUID.
When using `--directory`, the files are saved in that directory. The tool saves
track metadata to the local SQLite catalog when downloading so titles can also
be used for offline playback.

## Play saved audio

```bash
python suno-library.py play "A Perfect World"
python suno-library.py play TRACK_UUID --format wav
python suno-library.py play TRACK_UUID --directory ~/Music/Suno
```

The `play` command runs `ffplay` in the terminal and uses local saved files.
It prefers MP3 when available and falls back to WAV, or plays the format you
select explicitly. For a title with several versions, use the track UUID from
the `versions` output. Press **Ctrl+C** to stop playback. Use the same `--directory`
if you downloaded to a custom location. Playback requires no Suno connection
or credits.

## Scope and security

The shared GUI grant may include permissions for generation, publishing and
downloads. The library CLI permits library-list, library-search,
audio-retrieve, and audio-download RPC calls. The `tools` command only
enumerates tools. Signed audio URLs are used for the immediate download and
are not printed or stored in the catalog. Keep the database, downloads,
exports, and OAuth credentials private and out of Git.
The CLI reads completed songs exposed by the authenticated library API;
deleted or unfinished songs are outside its scope.

Run the targeted regression tests from the repository root:
```bash
python -m unittest discover -s tests -p 'test_suno_library.py' -v
```
