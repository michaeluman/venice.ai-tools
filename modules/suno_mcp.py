"""Authorize a local Suno music application and call the official MCP server.

Run ``python -m modules.suno_mcp`` to connect your account and discover the
available tools. Credentials are kept in a private per-user file, outside all
music project directories.
"""

from __future__ import annotations

import argparse
import asyncio
import errno
import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
from PySide6.QtCore import QSettings
from mcp import ClientSession
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
from mcp.types import PaginatedRequestParams
from pydantic import AnyUrl

from modules.music_video import OperationCancelled

SUNO_MCP_URL = "https://api.suno.com/mcp"
CALLBACK_PORT = 8767
CALLBACK_URL = f"http://127.0.0.1:{CALLBACK_PORT}/callback"
SCOPES = "api:v0 credits:spend download library:read library:search library:write offline_access profile:read"


def credentials_path() -> Path:
    """Return the private account credential path outside the project tree."""
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "suno-ai-music" / "oauth.json"


def chrome_profiles():
    """Return installed Google Chrome profile directory IDs and display names."""
    if sys.platform == "darwin":
        root = Path.home() / "Library/Application Support/Google/Chrome"
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/User Data"
    else:
        root = Path(os.environ.get("CHROME_CONFIG_HOME") or os.environ.get("XDG_CONFIG_HOME")
                    or Path.home() / ".config") / "google-chrome"
    try:
        profiles = json.loads((root / "Local State").read_text(encoding="utf-8"))["profile"]["info_cache"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {directory: details.get("name") or directory for directory, details in profiles.items()
            if Path(directory).name == directory and (root / directory).is_dir()}


def authorization_chrome_profile():
    """Return the saved Chrome profile ID or an empty string for the system browser."""
    return QSettings("MultimediaAITools", "SunoMusicProject").value("authorization/chrome_profile", "", type=str)


def set_authorization_chrome_profile(profile):
    """Remember an OAuth browser preference outside the music project document."""
    settings = QSettings("MultimediaAITools", "SunoMusicProject")
    settings.setValue("authorization/chrome_profile", profile)
    settings.sync()


def open_authorization_browser(url):
    """Open Suno's authorization URL in the selected Chrome profile or system browser."""
    profile = authorization_chrome_profile()
    if not profile:
        return webbrowser.open(url)
    if profile not in chrome_profiles():
        raise RuntimeError(f"Chrome profile {profile!r} is unavailable. Choose a profile in Authorization Browser settings.")
    chrome = shutil.which("google-chrome") or shutil.which("google-chrome-stable") or shutil.which("chrome")
    if not chrome and sys.platform == "darwin":
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    elif not chrome and sys.platform == "win32":
        for location in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            candidate = Path(os.environ.get(location, "")) / "Google/Chrome/Application/chrome.exe"
            if candidate.is_file():
                chrome = str(candidate)
                break
    if not chrome:
        raise RuntimeError("Google Chrome is unavailable. Choose another authorization browser in Settings.")
    subprocess.Popen([chrome, f"--profile-directory={profile}", "--new-window", url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return True


class SunoTokenStorage(TokenStorage):
    """Persist OAuth registration and refresh credentials with owner-only access."""

    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else credentials_path()

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, key, value):
        data = self._read()
        data[key] = value.model_dump(mode="json")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             delete=False) as output:
                temporary = Path(output.name)
                json.dump(data, output, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    async def get_tokens(self) -> OAuthToken | None:
        """Read previously authorized tokens, if present."""
        value = self._read().get("tokens")
        return OAuthToken.model_validate(value) if value else None

    async def set_tokens(self, tokens: OAuthToken):
        """Save newly issued or refreshed tokens."""
        self._write("tokens", tokens)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        """Read the application's registered OAuth client information."""
        value = self._read().get("client")
        return OAuthClientInformationFull.model_validate(value) if value else None

    async def set_client_info(self, client_info: OAuthClientInformationFull):
        """Remember the registered OAuth client for subsequent sessions."""
        self._write("client", client_info)


class SunoAuthorization:
    """Open a browser for authorization and receive its loopback OAuth callback."""

    def __init__(self, open_browser=open_authorization_browser, manual=False, cancel=None):
        self.open_browser = open_browser
        self.manual = manual
        self.cancel = cancel
        self.event = threading.Event()
        self.result = None
        self.error = None
        self.server = None
        self.thread = None
        self.expected_state = None

    def _check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise OperationCancelled("Suno authorization cancelled.")

    async def redirect(self, url: str):
        """Listen locally before opening the Suno sign-in and consent page."""
        self._check_cancel()
        self.expected_state = parse_qs(urlsplit(url).query).get("state", [None])[0]
        if not self.expected_state:
            raise RuntimeError("Suno OAuth did not provide a request state.")
        if self.manual:
            print(f"Open this Suno authorization URL:\n{url}", flush=True)
            return
        authorization = self

        class CallbackHandler(BaseHTTPRequestHandler):
            """Accept only the OAuth callback belonging to this login attempt."""

            def do_GET(self):
                """Capture the authorization code and return a browser status page."""
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                if parsed.path != "/callback" or params.get("state", [None])[0] != authorization.expected_state:
                    self.send_error(400, "Invalid OAuth callback")
                    return
                if "code" in params:
                    authorization.result = AuthorizationCodeResult(
                        code=params["code"][0], state=params["state"][0],
                        iss=params.get("iss", [None])[0],
                    )
                    message = "Suno authorization received. You can return to the application."
                else:
                    authorization.error = "Suno authorization was declined or failed."
                    message = authorization.error
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(message.encode("utf-8"))
                authorization.event.set()

            def log_message(self, *_args):
                """Keep callback URLs and authorization codes out of logs."""

        try:
            self.server = HTTPServer(("127.0.0.1", CALLBACK_PORT), CallbackHandler)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise RuntimeError(f"Local Suno authorization port {CALLBACK_PORT} is already in use. Cancel the other sign-in attempt first.") from exc
            raise
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        if not self.open_browser(url):
            print(f"Open this Suno authorization URL in your browser:\n{url}", flush=True)
        else:
            print("Suno sign-in opened in your browser. Approve access to continue.", flush=True)

    async def callback(self) -> AuthorizationCodeResult:
        """Return the OAuth code from the browser or the pasted redirect URL."""
        if self.manual:
            url = await asyncio.to_thread(getpass.getpass, "Paste the final redirect URL: ")
            parsed = urlsplit(url.strip())
            expected = urlsplit(CALLBACK_URL)
            params = parse_qs(parsed.query)
            if (parsed.scheme != expected.scheme or parsed.netloc != expected.netloc
                    or parsed.path != expected.path or params.get("state", [None])[0] != self.expected_state
                    or "code" not in params):
                raise ValueError("The redirect URL does not match this authorization request.")
            return AuthorizationCodeResult(code=params["code"][0], state=params["state"][0],
                                           iss=params.get("iss", [None])[0])
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 600
        while not self.event.is_set():
            self._check_cancel()
            if loop.time() >= deadline:
                raise TimeoutError("Suno authorization timed out.")
            await asyncio.sleep(0.2)
        self._check_cancel()
        if self.error or self.result is None:
            raise RuntimeError(self.error or "No Suno authorization code received.")
        return self.result

    def close(self):
        """Release the loopback port after authorization completes or fails."""
        self.event.set()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)


@asynccontextmanager
async def connect_suno(storage=None, open_browser=open_authorization_browser, manual=False, cancel=None):
    """Connect an authenticated, initialized Suno MCP session for direct tool calls."""
    authorization = SunoAuthorization(open_browser, manual=manual, cancel=cancel)
    provider = OAuthClientProvider(
        server_url=SUNO_MCP_URL,
        client_metadata=OAuthClientMetadata(
            client_name="Suno Music Project",
            redirect_uris=[AnyUrl(CALLBACK_URL)],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
            scope=SCOPES,
        ),
        storage=storage if storage is not None else SunoTokenStorage(),
        redirect_handler=authorization.redirect,
        callback_handler=authorization.callback,
    )
    try:
        async with httpx2.AsyncClient(auth=provider, timeout=httpx2.Timeout(30, read=300)) as http:
            async with streamable_http_client(SUNO_MCP_URL, http_client=http) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session
    finally:
        authorization.close()


async def list_tools(session):
    """Return every tool exposed by the connected Suno account."""
    tools = []
    cursor = None
    while True:
        page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
        tools.extend(page.tools)
        cursor = page.next_cursor
        if cursor is None:
            return tools


def describe_error(error):
    """Describe nested MCP errors without recording saved OAuth tokens."""
    children = getattr(error, "exceptions", ())
    if children:
        return "\n".join(describe_error(child) for child in children)
    name = type(error).__name__
    if "OAuth" in name or name == "ValidationError":
        return f"Suno authorization or response validation failed ({name})."
    detail = str(error)
    try:
        data = SunoTokenStorage()._read()
    except (OSError, ValueError):
        data = {}
    for section in ("tokens", "client"):
        for key in ("access_token", "refresh_token", "client_secret"):
            value = data.get(section, {}).get(key)
            if isinstance(value, str) and value:
                detail = detail.replace(value, "[redacted]")
    return f"{name}: {detail}" if detail else name


async def main():
    """Authorize the account and verify access by discovering tools without spending credits."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true",
                        help="Authorize on another device and paste the final redirect URL.")
    args = parser.parse_args()
    try:
        async with connect_suno(manual=args.no_browser) as session:
            tools = await list_tools(session)
    except Exception as exc:
        print(f"Suno connection failed: {describe_error(exc)}", file=sys.stderr)
        return 1
    print(f"Connected to Suno. Discovered {len(tools)} tools.")
    print("\n".join(tool.name for tool in tools))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
