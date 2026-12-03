#!/usr/bin/env python3
"""Push a directory to GitHub with the REST API only — no git binary required.

This machine (OpenHarmony) has no `git`, so the usual `git init && git push` is not
available. Everything here goes through api.github.com with urllib:

    blobs  ->  tree  ->  commit  ->  ref

Usage:
    GH_TOKEN=ghp_xxx python3 tools/gh_push.py --dir . --repo <owner>/<name>
    python3 tools/gh_push.py --dir . --repo <name> --token ghp_xxx --public
    python3 tools/gh_push.py --dir . --repo <owner>/<name> --dry-run

The token needs the `repo` scope (or fine-grained: Contents=Read/Write).
Never hardcode the token; pass it by env or --token, it is not written anywhere.
"""
import argparse
import base64
import json
import os
import ssl
import sys
import time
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
SKIP_DIRS = {".git", "__pycache__", ".hg", ".svn", "node_modules", ".venv", ".mypy_cache"}
SKIP_FILES = {".DS_Store", "Thumbs.db"}


def call(method, path, token, payload=None, allow=(200, 201), attempts=4):
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode() if payload is not None else None
    last = None
    for n in range(attempts):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("User-Agent", "litparse-gh-push")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
                return r.status, (json.loads(body) if body else {})
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                parsed = json.loads(body)
            except Exception:
                parsed = {"raw": body[:400].decode("utf-8", "replace")}
            if e.code in allow:
                return e.code, parsed
            if e.code < 500 and e.code != 429:
                raise SystemExit("GitHub %s %s -> %s %s" % (method, path, e.code, parsed))
            last = "HTTP %s %s" % (e.code, parsed)
        except Exception as e:                     # dropped connection, timeout, TLS reset
            last = "%s: %s" % (type(e).__name__, e)
        if n + 1 < attempts:
            print("  retry %d/%d after %s" % (n + 1, attempts - 1, last))
            time.sleep(1.5 * (n + 1))
    raise SystemExit("GitHub %s %s failed after %d attempts: %s"
                     % (method, path, attempts, last))


def collect(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_FILES:
                continue
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out.append((rel, os.path.getsize(full)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Push a directory to GitHub via REST (no git binary)")
    ap.add_argument("--dir", default=".", help="directory to publish")
    ap.add_argument("--repo", required=True, help="owner/name, or just name for your own account")
    ap.add_argument("--token", default=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
    ap.add_argument("--branch", default="main")
    ap.add_argument("--message", default="litparse: literature PDF parsing skill")
    ap.add_argument("--description", default="Literature PDF parsing skill: reading order, tables, sections, formulas, evidence, honest failure modes")
    ap.add_argument("--private", action="store_true", help="create as private (default public)")
    ap.add_argument("--dry-run", action="store_true", help="list what would be uploaded")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.dir)
    files = collect(root)
    total = sum(s for _, s in files)
    print("files: %d  bytes: %d" % (len(files), total))
    for rel, size in files:
        print("  %8d  %s" % (size, rel))
    if args.dry_run:
        return 0
    if not args.token:
        raise SystemExit("no token: set GH_TOKEN or pass --token (needs the `repo` scope)")

    # 1. who are we / resolve owner
    status, me = call("GET", "/user", args.token)
    login = me.get("login")
    repo_spec = args.repo
    owner, _, name = repo_spec.rpartition("/")
    if not name:
        raise SystemExit("--repo must be name or owner/name")
    if not owner:
        owner = login
        repo_spec = "%s/%s" % (owner, name)
    print("pushing as %s -> %s" % (login, repo_spec))

    # 2. create the repo if it is not there yet
    status, info = call("GET", "/repos/%s" % repo_spec, args.token, allow=(200, 404))
    if status == 404:
        payload = {"name": name, "private": bool(args.private), "description": args.description,
                   "auto_init": False, "has_issues": True, "has_wiki": False}
        status, info = call("POST", "/user/repos", args.token, payload, allow=(201, 422))
        if status == 422:
            print("repo exists but is not readable — check the name, or the token's permissions")
            return 2
        print("created repo %s" % info.get("full_name"))
    else:
        print("repo exists: %s" % info.get("full_name"))

    # 3. blobs
    tree = []
    bootstrapped = False
    for rel, _ in files:
        with open(os.path.join(root, rel), "rb") as fh:
            blob = base64.b64encode(fh.read()).decode()
        status, res = call("POST", "/repos/%s/git/blobs" % repo_spec, args.token,
                           {"content": blob, "encoding": "base64"}, allow=(201, 409))
        if status == 409 and not bootstrapped:
            # A repository with no commits answers 409 "Git Repository is empty" to the
            # blobs endpoint. Land one commit through the contents API first; it is not
            # part of the snapshot below, so it disappears with the final tree.
            print("  empty repo — bootstrapping an initial commit")
            call("PUT", "/repos/%s/contents/.bootstrap" % repo_spec, args.token,
                 {"message": "init", "branch": args.branch,
                  "content": base64.b64encode(b"litparse\n").decode()},
                 allow=(200, 201, 422))
            bootstrapped = True
            status, res = call("POST", "/repos/%s/git/blobs" % repo_spec, args.token,
                               {"content": blob, "encoding": "base64"})
        tree.append({"path": rel, "mode": "100644", "type": "blob", "sha": res["sha"]})
        print("  blob %s" % rel)

    # 4. tree (no base_tree: this is a full snapshot, so deleted files disappear)
    status, res = call("POST", "/repos/%s/git/trees" % repo_spec, args.token, {"tree": tree})
    tree_sha = res["sha"]

    # 5. commit, keeping history if the branch already exists
    parents = []
    status, ref = call("GET", "/repos/%s/git/ref/heads/%s" % (repo_spec, args.branch), args.token,
                       allow=(200, 404))
    if status == 200:
        parents = [ref["object"]["sha"]]
    status, commit = call("POST", "/repos/%s/git/commits" % repo_spec, args.token,
                          {"message": args.message, "tree": tree_sha, "parents": parents})
    commit_sha = commit["sha"]

    # 6. move the branch
    if parents:
        call("PATCH", "/repos/%s/git/refs/heads/%s" % (repo_spec, args.branch), args.token,
             {"sha": commit_sha, "force": True})
    else:
        call("POST", "/repos/%s/git/refs" % repo_spec, args.token,
             {"ref": "refs/heads/" + args.branch, "sha": commit_sha})

    status, info = call("GET", "/repos/%s" % repo_spec, args.token)
    url = info.get("html_url") or "https://github.com/" + repo_spec
    print("commit %s" % commit_sha)
    print("URL %s" % url)

    # 7. verify it is visible to a logged-out browser
    status, anon = call("GET", "/repos/%s" % repo_spec, None, allow=(200, 404))
    print("anonymous GET /repos/%s -> %s (private=%s)" % (repo_spec, status, info.get("private")))
    if status != 200:
        print("WARNING: the repo is not publicly readable; the 5-point GitHub item needs public")
    return 0


if __name__ == "__main__":
    sys.exit(main())
