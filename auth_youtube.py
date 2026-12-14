#!/usr/bin/env python3
"""
auth_youtube.py

One-time YouTube OAuth2 authentication script.
Run this ONCE locally to generate youtube_token.json.

After running, youtube_token.json is used by the publisher agent
for all future uploads without re-authentication.

Usage:
    python3 auth_youtube.py                  # the finance channel (youtube_token.json)
    python3 auth_youtube.py --channel psych  # another channel's own login
                                             # (data/channels/psych/youtube_token.json)

Sign in with the Google account that owns the channel you are authorising; for a
brand channel, pick that channel when Google asks which one to use.

Prerequisites:
  1. Download your OAuth2 client credentials from Google Cloud Console
     (APIs & Services → Credentials → OAuth 2.0 Client IDs)
  2. Save the file as client_secret.json in the project root
  3. Enable the YouTube Data API v3 in Google Cloud Console
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))
CLIENT_SECRETS_FILE = PROJECT_ROOT / "client_secret.json"
TOKEN_FILE = PROJECT_ROOT / "youtube_token.json"

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    # Read-only reports on how much of each video people watch (run_channel.py --stats).
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


def token_path(channel: str = "", token: Path | None = None) -> Path:
    """Where the login is saved: an explicit path, a channel's own file, or the default."""
    if token is not None:
        return token
    if channel:
        from channels import get_channel

        return get_channel(channel).token_file
    return TOKEN_FILE


def authenticate(token_file: Path = TOKEN_FILE) -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not CLIENT_SECRETS_FILE.exists():
        print(f"❌ client_secret.json not found at: {CLIENT_SECRETS_FILE}")
        print("   Download it from Google Cloud Console → APIs → Credentials")
        return

    print("🔐 Starting OAuth2 flow — a browser window will open...")
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS_FILE), SCOPES)
    credentials = flow.run_local_server(port=0, prompt="consent")

    # Save credentials for reuse by the publisher agent
    token_data = {
        "token": credentials.token,
        "refresh_token": credentials.refresh_token,
        "token_uri": credentials.token_uri,
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "scopes": list(credentials.scopes or SCOPES),
    }

    token_file.parent.mkdir(parents=True, exist_ok=True)
    with open(token_file, "w") as f:
        json.dump(token_data, f, indent=2)

    print(f"✅ Token saved to: {token_file}")
    print("   The pipeline will now use this token for all YouTube uploads.")
    print("   Refresh tokens are long-lived — you should not need to re-auth.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Save a YouTube login for uploads.")
    parser.add_argument("--channel", default="", help="channel key from run_channel.py --list")
    parser.add_argument("--token", type=Path, help="save the login to this file instead")
    args = parser.parse_args(argv)
    # The same .env run_channel.py reads, so a token path set there (PSYCH_YOUTUBE_TOKEN)
    # is where the login is saved and where uploads later look for it.
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
    try:
        path = token_path(args.channel, args.token)
    except KeyError as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 2
    authenticate(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
