#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
# Copyright (c) 2026 Ga Hing Woo <gahing@gahingwoo.com>
"""Signed checksums of Roxora's releases.

    scripts/checksums.py --out DIR [--live URL] [--sign]

For every release of BUILD_REPO (config/repo.conf) that is neither a draft
nor a pre-release, whose tag is vX.Y.Z with X.Y.Z at least
CHECKSUMS_MIN_VERSION, and that has a SHA256SUMS file, writes

    DIR/checksums/<tag>/SHA256SUMS      the release's file, unchanged
    DIR/checksums/<tag>/SHA256SUMS.asc  a detached, ASCII-armored signature of it

and DIR/checksums/index.txt, the tags, one per line. DIR is the repository
that assemble.py wrote.

Before a SHA256SUMS is signed, it must match the SHA-256 digest GitHub
reports for the release file; a file without a digest stops the run.

--live is the published repository. What it publishes under checksums/ is
kept unchanged: each tag of its index.txt, its SHA256SUMS and
SHA256SUMS.asc downloaded and the signature checked against
keys/roxora-archive-keyring.asc. A published signature is never made
again, and a tag stays published when its release goes away. A release
whose SHA256SUMS no longer matches the published one stops the run: a
published file never changes.

--sign signs the new ones with the key of config/repo.conf from the gpg
home directory in GNUPGHOME and checks each new signature with the public
key. Without --sign, new ones get no SHA256SUMS.asc (a local build).
GITHUB_TOKEN, when set, is sent with the API requests.
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import assemble  # noqa: E402

TAG = re.compile(r"v(\d+\.\d+\.\d+)")


def die(msg):
    print(f"checksums.py: {msg}", file=sys.stderr)
    sys.exit(1)


def api(url):
    headers = {"User-Agent": "roxora-apt-checksums", "Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return json.loads(r.read())


def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "roxora-apt-checksums"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def version_ge(a, b):
    return subprocess.run(["dpkg", "--compare-versions", a, "ge", b]).returncode == 0


def releases(repo, minimum):
    """{tag: (version, SHA256SUMS asset)} of the releases to sign."""
    out = {}
    page = 1
    while True:
        rels = api(f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}")
        if not rels:
            break
        for rel in rels:
            m = TAG.fullmatch(rel["tag_name"])
            if rel["draft"] or rel["prerelease"] or not m or not version_ge(m.group(1), minimum):
                continue
            assets = [a for a in rel["assets"] if a["name"] == "SHA256SUMS" and a.get("state", "uploaded") == "uploaded"]
            if not assets:
                print(f"{rel['tag_name']}: no SHA256SUMS yet, skipped")
                continue
            out[rel["tag_name"]] = (m.group(1), assets[0])
        page += 1
    return out


def verify(keyring, sig, data):
    r = subprocess.run(["gpgv", "--keyring", str(keyring.gpg), str(sig), str(data)], capture_output=True, text=True)
    return r.returncode == 0, r.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--live")
    ap.add_argument("--sign", action="store_true")
    args = ap.parse_args()

    c = assemble.conf()
    repo, minimum = c["BUILD_REPO"], c["CHECKSUMS_MIN_VERSION"]
    out = pathlib.Path(args.out).resolve() / "checksums"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix="checksums-"))
    keyring = assemble.Keyring(work)

    current = releases(repo, minimum)
    tags = set(current)

    # What the live repository publishes, kept as it is.
    published = set()
    if args.live:
        index = assemble.fetch(f"{args.live}/checksums/index.txt")
        for line in (index or b"").decode().split():
            if not TAG.fullmatch(line):
                die(f"live checksums/index.txt: {line!r} is not a tag")
            published.add(line)
        for tag in sorted(published):
            d = out / tag
            d.mkdir()
            for name in ("SHA256SUMS", "SHA256SUMS.asc"):
                body = assemble.fetch(f"{args.live}/checksums/{tag}/{name}")
                if body is None:
                    die(f"live {tag}: {name} is listed in index.txt but not published")
                (d / name).write_bytes(body)
            ok, err = verify(keyring, d / "SHA256SUMS.asc", d / "SHA256SUMS")
            if not ok:
                die(f"live {tag}: SHA256SUMS.asc does not verify\n{err}")
            if tag in current:
                digest = current[tag][1].get("digest") or ""
                if digest != "sha256:" + assemble.sha256(d / "SHA256SUMS"):
                    die(f"{repo} {tag}: the release's SHA256SUMS ({digest}) is not the published one; a published file never changes")
            print(f"{tag}: published, kept")
        tags |= published

    # The new ones: the release's file, checked against GitHub's digest.
    fpr = c["REPO_KEY_FINGERPRINT"]
    for tag in sorted(set(current) - published):
        asset = current[tag][1]
        digest = asset.get("digest") or ""
        if not digest.startswith("sha256:"):
            die(f"{repo} {tag} SHA256SUMS: GitHub reports no SHA-256 digest")
        body = download(asset["browser_download_url"])
        if hashlib.sha256(body).hexdigest() != digest[7:]:
            die(f"{repo} {tag} SHA256SUMS: does not match its digest {digest}")
        d = out / tag
        d.mkdir()
        (d / "SHA256SUMS").write_bytes(body)
        if not args.sign:
            print(f"{tag}: SHA256SUMS {digest}, not signed (no --sign)")
            continue
        assemble.run("gpg", "--batch", "--yes", "--no-tty", "--digest-algo", "SHA512", "--local-user", fpr,
                     "--armor", "--detach-sign", "--output", str(d / "SHA256SUMS.asc"), str(d / "SHA256SUMS"))
        ok, err = verify(keyring, d / "SHA256SUMS.asc", d / "SHA256SUMS")
        if not ok:
            die(f"{tag}: the new signature does not verify\n{err}")
        print(f"{tag}: SHA256SUMS {digest}, signed")

    def key(tag):
        return [int(x) for x in TAG.fullmatch(tag).group(1).split(".")]

    (out / "index.txt").write_text("".join(f"{t}\n" for t in sorted(tags, key=key)))
    shutil.rmtree(work)


if __name__ == "__main__":
    main()
