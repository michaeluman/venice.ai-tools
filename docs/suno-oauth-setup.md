# Suno OAuth setup

This guide connects the Suno Music Project desktop application to your Suno
account through Suno's official Model Context Protocol (MCP) service. The
application opens a browser for sign-in, obtains your permission through OAuth,
and saves the resulting authorization in a private local file for later sessions.

Suno MCP supports all Suno plans. Your existing Suno account is the only Suno
credential you need to supply. Song generation uses credits from your Suno plan. Connecting and
discovering the available tools is a credit-free account check.
See the [official Suno MCP page](https://suno.com/mcp) and
[Suno MCP FAQ](https://help.suno.com/en/articles/14486145).

## 1. Install the application

You need Python 3.10 or newer, an internet connection, and a Suno account.
For the desktop application, you also need a graphical environment and a web
browser.

Run these commands from the repository root in a terminal on Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If you already have a virtual environment for the suite, activate it and install
the requirements there.

The Suno authorization flow is independent of the optional Venice-powered
songwriting features. You can connect to Suno before configuring
`VENICE_API_KEY`.

## 2. Authorize from the desktop application

Start the application using your activated virtual environment.

```bash
python suno-ai-music-project.py
```

![Suno Music Project startup window showing the Suno account status and Connect / Refresh Models button](../images/suno-music-project/01-startup.png)

1. Open **Settings → Suno Authorization Browser…**.
2. Choose **System default browser** or an installed Google Chrome profile. If
   you maintain separate personal and work profiles, select the profile signed
   in to the Suno account you intend to authorize.
3. Click **Connect / Refresh Models** in the upper-right corner of the
   application.
4. The browser opens Suno's authorization page. Sign in with your existing Suno
   account, review the requested permissions, and approve access.
5. Wait for the browser to display
   **Suno authorization received. You can return to the application.**
6. Return to the desktop application. Once the account connection succeeds, the
   status changes to **Suno account: connected** and the **Suno model** selector
   is refreshed with the models available to your account.

The selected browser preference is saved for later sign-ins. To stop a pending
authorization, click **Cancel Connection** and wait for cancellation to finish
before trying again.

For this automatic flow, the browser and the application must be able to reach
the same loopback network address. The application's temporary callback server
listens on `127.0.0.1:8767`.

## 3. Authorize from a terminal

The terminal utility can establish the same account connection and list
available MCP tools without generating music. Run it in the same virtual
environment used by the application.

```bash
python -m modules.suno_mcp
```

If authorization is required, complete the Suno sign-in in the browser opened by
the command. The utility uses the browser preference saved by the desktop
application. Once the callback and connection complete, the terminal displays a
message such as:

```text
Connected to Suno. Discovered <number> tools.
```

The actual number varies with the tools available to the connected account.
The utility also lists the tool names.

You can press **Ctrl+C** in the terminal to stop a pending authorization.

### Use the shared authorization with the library CLI

```bash
python suno-library.py login
python suno-library.py list
python suno-library.py check-download TRACK_UUID --format both
```

The CLI uses the same stored Chrome profile, credential file and callback port
as the Music Project GUI. `python suno-library.py --no-browser login` uses
the same manual redirect workflow below. Changing the browser profile does not
replace an already authorized account. `python suno-library.py logout` removes
the local grant for both programs. Revoke the server-side grant separately in
Suno. The account's download permission supports
the CLI's `check-download` and `download` commands. When Suno requires a
download credit, the CLI asks for approval. The local catalog and saved audio
remain available for offline use. See the [library CLI manual](suno-library-user-manual.md).

## 4. Authorize using a browser on another computer

Use this method when running the application on a remote Linux computer through
SSH, or when the browser on your workstation cannot reach the remote
application's loopback address.

1. On the computer where the Suno Music Project will run, activate its Python
   virtual environment and enter:

   ```bash
   python -m modules.suno_mcp --no-browser
   ```

2. Copy the authorization URL printed by the command and open it in your web
   browser.
3. Sign in to Suno and approve the requested access.
4. The browser redirects to an address beginning with
   `http://127.0.0.1:8767/callback`. In manual mode, the browser may display a
   connection-refused page because the terminal command does not start a
   callback server.
5. Copy the entire final address from the browser's address bar, including its
   query parameters.
6. Paste it into the original terminal at the **Paste the final redirect URL:**
   prompt and press Enter. The terminal hides the pasted input.
7. Wait for the successful connection message and list of MCP tools.

The redirect URL contains a short-lived authorization code. Paste it directly
into the terminal that initiated the authorization and keep it out of chat
messages, screenshots, and log files. Use the URL for the current sign-in
attempt because the utility checks the callback state.

## 5. Saved credentials and subsequent connections

The GUI and terminal utility share the same per-user credential file. On Linux,
the default location is:

```text
~/.local/share/suno-ai-music/oauth.json
```

If `XDG_DATA_HOME` is defined, the location is
`$XDG_DATA_HOME/suno-ai-music/oauth.json`.
To print the exact path used by your environment:

```bash
python -c 'from modules.suno_mcp import credentials_path; print(credentials_path())'
```

The file contains the registered OAuth client information and authorization
tokens. The application creates it with private permissions. Keep it outside
source control, project directories, and shared backups.

Run the terminal setup and desktop application under the same operating system
user and with the same local data directory so both can reuse the saved
authorization. On subsequent launches, the desktop application automatically
attempts to connect if the credential file exists. The MCP client refreshes
tokens when available and requests browser authorization again when needed.

### Authorize a different account

The saved authorization belongs to the Suno account that approved the
connection. To start a new authorization with another account:

1. Close the Suno Music Project and finish any running terminal authorization.
2. Move the existing credential file to a private backup location if you want
   to preserve it. For example, on Linux:

   ```bash
   oauth_file="$(python -c 'from modules.suno_mcp import credentials_path; print(credentials_path())')"
   mv -i -- "$oauth_file" "$oauth_file.backup"
   ```

3. Launch the desktop application and select the browser profile associated with
   the desired Suno account.
4. Click **Connect / Refresh Models**, sign in, and approve access again. You
   can also use either terminal method above.

The backup contains sensitive credentials and should be protected like the
original. Moving the local file clears the application's saved connection for
the next launch. For service-side revocation instructions, contact
[Suno support](https://help.suno.com/en/articles/2551617).

## 6. OAuth configuration used by the application

These values are managed automatically in
[`modules/suno_mcp.py`](../modules/suno_mcp.py).
You can follow the earlier setup steps without editing the source code or
registering your own OAuth client.

| Setting | Value |
| --- | --- |
| Suno MCP endpoint (HTTPS) | `https://api.suno.com/mcp` |
| OAuth client name | `Suno Music Project` |
| Redirect URI | `http://127.0.0.1:8767/callback` |
| Grant types | `authorization_code`, `refresh_token` |
| Token endpoint authentication | `none` (public desktop client) |

The MCP SDK handles OAuth discovery, client registration, Proof Key for Code
Exchange (PKCE), and token refresh. The application supplies the redirect URI,
receives the callback, verifies the request state, and stores the returned
credentials.

The requested scope string is configured in the code as:

```text
api:v0 credits:spend download library:read library:search library:write offline_access profile:read
```

These permissions support connecting to your account, generating and downloading
music, accessing your library, and reusing authorization between sessions.
Review the actual permissions shown on Suno's approval page. The application
uses the official service URL published by Suno.
[Suno MCP connection instructions](https://help.suno.com/en/articles/14551425).

## 7. Troubleshooting

| Symptom | Corrective action |
| --- | --- |
| The browser does not open. | Check the selected browser in **Settings → Suno Authorization Browser…**. The terminal utility can print the authorization link if the system browser cannot launch. You can also use `--no-browser`. |
| The wrong Suno account appears. | Cancel the pending connection, select the correct Chrome profile or sign in to the desired account, and retry. If authorization has already been saved, use the account change procedure in section 5. |
| Port 8767 is already in use. | Cancel the other Suno sign-in attempt, or close the terminal that is running it. Then retry. On Linux, `ss -ltnp 'sport = :8767'` can help identify a listener. |
| Automatic browser authorization does not return to the app. | Use a browser on the same computer as the application, or complete the manual terminal flow in section 4. The automatic callback waits up to ten minutes. |
| The manual redirect URL is rejected. | Copy the complete final callback address from the current sign-in attempt and paste it into the terminal prompt. Restart authorization if the URL belongs to an earlier attempt. |
| Suno authorization or response validation fails. | Verify your network connection, Suno account access, and shared Python dependencies. Retry with `python -m modules.suno_mcp` to see the connection result in the terminal. If saved authorization is invalid, follow the reauthorization procedure in section 5. |
| The Suno model list is empty or outdated. | Click **Connect / Refresh Models** again. Model availability depends on the authorized account. |
| Music generation fails after successful authorization. | Check the account's available credits and model access. Authentication and music generation are separate operations. |

After successful authorization, see the [Suno AI Music Project user manual](suno-ai-music-project-user-manual.md)
for songwriting, music generation, download, and project management workflows.
