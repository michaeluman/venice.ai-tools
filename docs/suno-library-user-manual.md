# Suno Library CLI

The `suno-library.py` command-line utility reads completed songs in your own
Suno account, exports metadata and lyrics, and keeps a local SQLite catalog.
It uses the same official MCP connection as the Suno Music Project GUI. It
does not generate, download, publish, or modify songs.

## Setup and browser profiles

Follow the [suite installation guide](../README.md#installation) to add
`suno-library` to your terminal.

In the Suno Music Project GUI, select **Settings → Suno Authorization Browser…**
and choose your preferred Chrome profile (or the system browser).

```bash
suno-library login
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
suno-library --no-browser login
```
Open the printed URL in any browser, authorize and paste the final redirect
URL into the terminal when requested. See [Suno OAuth setup](suno-oauth-setup.md).
No API key or Venice account is required for library reads.

## Commands

```bash
suno-library list
suno-library list --visibility private
suno-library search "Splashing Down"
suno-library export --format json -o songs.json
suno-library export --format csv -o songs.csv
suno-library lyrics "A Perfect World" -o lyrics.txt
suno-library lyrics TRACK_UUID -o lyrics.txt
suno-library sync
suno-library sync --with-lyrics
suno-library list --offline
suno-library search "Splashing Down" --offline
suno-library export --offline --format json -o catalog.json
suno-library link TRACK_UUID ~/Videos/A-Perfect-World/project.json
suno-library tools
```

The CLI follows the server's pagination cursor (up to 50 songs per request)
and deduplicates by track ID. All versions with different IDs are retained.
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
suno-library --db ~/Music/suno-personal.sqlite3 sync
suno-library --db ~/Music/suno-personal.sqlite3 list --offline
suno-library --state-dir ~/.local/state/suno-work sync
```

## Scope and security

The shared GUI grant may include permissions for generation, publishing and
downloads, but the library CLI permits only library-list, library-search,
and audio-retrieve RPC calls. The `tools` command only enumerates tools.
URLs in catalog metadata may expire; no audio or artwork files are fetched.
Keep the database, exports, and OAuth credentials private and out of Git.
The CLI reads completed songs exposed by the authenticated library API;
deleted or unfinished songs are outside its scope.

Run the targeted regression tests from the repository root:
```bash
python -m unittest discover -s tests -p 'test_suno_library.py' -v
```
