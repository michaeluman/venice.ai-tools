# Suno Library CLI

The `suno-library.py` command-line utility reads completed songs in your own
Suno account, exports metadata and lyrics, and keeps a local SQLite catalog.
It uses the same official MCP connection as the Suno Music Project GUI. It
does not generate, download, publish, or modify songs.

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
No API key or Venice account is required for library reads.

## Commands

```bash
python suno-library.py list
python suno-library.py list --visibility private
python suno-library.py search "Splashing Down"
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
