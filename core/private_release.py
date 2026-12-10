"""Authenticated releases of the private fork. Credentials belong to gh, never to the hub's delivery file.

Only the fork's own release assets are accepted. The caller still checks the layer manifest and unpacks the
environment with the normal installer; this transport checks the downloaded bytes before handing them over.
"""
import contextlib
import os
import re
import subprocess

from core import fetch

REPO = "github.com/sanchopanda/hub-fork"
BASE = "https://" + REPO
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+\Z")
RELEASE = re.compile(re.escape(BASE) + r"/releases/download/(v[0-9]+\.[0-9]+\.[0-9]+)/([A-Za-z0-9._+-]+)\Z")


def _gh(*args, timeout=120):
    try:
        r = subprocess.run(["gh", *args, "-R", REPO], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=timeout,
                           env={**os.environ, "GH_DEBUG": "", "GH_PROMPT_DISABLED": "1"})
    except (OSError, subprocess.TimeoutExpired):
        raise fetch.Failed("network", "GitHub CLI did not answer; check gh and gh auth login") from None
    if r.returncode:
        raise fetch.Failed("network", "Cannot read the private fork release; check gh auth login and access")
    return r.stdout


def small(url, **_):
    if url == BASE + "/min.json":
        return 404, b""
    if url != BASE + "/v1/releases.json":
        raise fetch.Failed("refused", "Not the private fork's release manifest")
    tag = _gh("release", "view", "--json", "tagName,isDraft,isPrerelease", "--jq",
              "select(.isDraft == false and .isPrerelease == false) | .tagName").decode("ascii", errors="replace").strip()
    if not TAG.fullmatch(tag):
        raise fetch.Failed("refused", "No stable private fork release")
    body = _gh("release", "download", tag, "--pattern", f"releases-{tag}.json", "--output", "-")
    if len(body) > fetch.SMALL:
        raise fetch.Failed("http", "Private fork release manifest exceeds 1 MB")
    return 200, body


def download(url, dest, sha, size, what, again, progress=None, **_):
    found = RELEASE.fullmatch(url)
    if not found:
        raise fetch.Failed("refused", "Not a private fork release asset")
    tag, name = found.groups()
    if name != f"code-{tag[1:]}-open.tar.gz" and not re.fullmatch(
            rf"agents-hub-{re.escape(tag)}-open-(mac|linux)-(x64|arm64)\.tar\.gz", name):
        raise fetch.Failed("refused", "Not a private fork environment or layer")
    part = dest + ".part"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(part)
    try:
        _gh("release", "download", tag, "--pattern", name, "--output", part, timeout=1800)
        if not os.path.isfile(part) or os.path.getsize(part) != size or fetch.sha256(part) != sha:
            raise fetch.Failed("checksum", f"{what}: the private release asset does not match its size or sha256")
        os.replace(part, dest)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
    if progress:
        progress(size, size)
    return dest
