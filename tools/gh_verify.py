#!/usr/bin/env python3
"""Verify a pushed directory against a GitHub repo, byte for byte, anonymously.

Why this exists: after `gh_push.py` uploads, "looks right in the browser" is not
evidence. This walks the remote tree and compares each file's **git blob sha1**
(sha1 of "blob <len>\\0" + content) with the same value computed locally. Same
sha => identical bytes, no download and no eyeballing.

It talks to api.github.com **without a token**, so a pass also proves the repo is
readable by a logged-out browser — which is what the 5-point item requires.

    python3 tools/gh_verify.py --repo owner/name --dir .
    python3 tools/gh_verify.py --repo owner/name --dir . --branch main

Exit codes: 0 all match, 1 mismatch/missing/extra, 2 cannot read the repo.
"""
import argparse
import hashlib
import json
import os
import ssl
import sys
import urllib.error
import urllib.request

# This image ships Python without a CA bundle registered (ssl.get_default_verify_paths()
# has cafile=None), so every HTTPS call dies with CERTIFICATE_VERIFY_FAILED while curl
# works fine. Point OpenSSL at the bundle curl uses instead of disabling verification.
if not ssl.get_default_verify_paths().cafile:
    for _ca in ("/etc/ssl/certs/cacert.pem", "/system/etc/security/certificates"):
        if os.path.exists(_ca):
            os.environ.setdefault("SSL_CERT_FILE", _ca)
            break

API = "https://api.github.com"
SKIP_DIRS = {".git", "__pycache__", ".hg", ".svn", "node_modules", ".venv", ".pytest_cache"}


def blob_sha(path):
    """git blob sha1 — the id GitHub shows for a file's content."""
    with open(path, "rb") as fh:
        data = fh.read()
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def collect(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out[rel] = blob_sha(full)
    return out


def get(url):
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "litparse-gh-verify")
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare a local directory with a GitHub repo tree")
    ap.add_argument("--repo", required=True, help="owner/name")
    ap.add_argument("--dir", default=".")
    ap.add_argument("--branch", default=None, help="default: the repo's default branch")
    args = ap.parse_args(argv)

    repo = args.repo.strip("/")
    status, info = get("%s/repos/%s" % (API, repo))
    if status != 200:
        print("cannot read %s anonymously: HTTP %s" % (repo, status))
        print("(a private repo, a wrong name, or an account flag — the 5-point item needs public)")
        return 2
    print("repo      %s  private=%s  default_branch=%s"
          % (info.get("html_url"), info.get("private"), info.get("default_branch")))

    branch = args.branch or info.get("default_branch") or "main"
    status, tree = get("%s/repos/%s/git/trees/%s?recursive=1" % (API, repo, branch))
    if status != 200:
        print("cannot read tree for branch %r: HTTP %s" % (branch, status))
        return 2

    remote = {e["path"]: e["sha"] for e in tree.get("tree", [])
              if e.get("type") == "blob"}
    local = collect(args.dir)

    missing = sorted(set(local) - set(remote))
    extra = sorted(set(remote) - set(local))
    differing = sorted(p for p in set(local) & set(remote) if local[p] != remote[p])

    print("files     local %d  remote %d  identical %d"
          % (len(local), len(remote), len(set(local) & set(remote)) - len(differing)))
    for p in missing[:20]:
        print("  MISSING  %s" % p)
    for p in extra[:20]:
        print("  EXTRA    %s" % p)
    for p in differing[:20]:
        print("  DIFFERS  %s\n           local  %s\n           remote %s"
              % (p, local[p], remote[p]))

    ok = not (missing or extra or differing)
    print("VERDICT   %s" % ("identical — every file matches, repo is anonymously readable"
                            if ok else "MISMATCH — see above"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
