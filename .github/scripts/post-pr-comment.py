#!/usr/bin/env python3
"""Create or update one sticky pull-request comment, found by its first-line marker.

Usage: post-pr-comment.py BODY_FILE
Environment: GH_TOKEN, GITHUB_REPOSITORY, PR_NUMBER. GH_BIN overrides the gh command (used by tests).

Only a comment written by the workflow's own bot account is ever updated, so a person
who pastes the marker into their own comment cannot cause someone else's text to be overwritten
or make the workflow edit it. If the comment cannot be posted (for example the token is
read-only on a pull request from a fork) the script prints why and exits 0: the same text is
also written to the job summary, and the required check does not depend on the comment.
"""
import json
import os
import subprocess
import sys

BOT = "github-actions[bot]"
MAX = 65000  # GitHub's limit is 65,536 characters


def gh(*args, stdin=None):
    cmd = [os.environ.get("GH_BIN", "gh")] + list(args)
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace")


def iter_json(text):
    """Yield every JSON value in text, however `gh --paginate` joined the pages (back to back, with or without newlines)."""
    decoder = json.JSONDecoder()
    i = 0
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            return
        try:
            value, i = decoder.raw_decode(text, i)
        except ValueError:
            return
        yield value


def main(argv):
    if len(argv) != 2:
        print("usage: post-pr-comment.py BODY_FILE", file=sys.stderr)
        return 64
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    pr = os.environ.get("PR_NUMBER", "")
    if not repo or not pr.isdigit():
        print("post-pr-comment: GITHUB_REPOSITORY and a numeric PR_NUMBER are required", file=sys.stderr)
        return 64
    with open(argv[1], encoding="utf-8") as fh:
        body = fh.read()
    marker = body.split("\n", 1)[0].strip()
    if not marker.startswith("<!--"):
        print("post-pr-comment: first line of the body must be an HTML-comment marker", file=sys.stderr)
        return 64
    if len(body) > MAX:
        body = body[:MAX - 200].rstrip() + "\n\n_Comment shortened; the full report is the workflow artifact._\n"

    listed = gh("api", "--paginate", "repos/%s/issues/%s/comments?per_page=100" % (repo, pr))
    if listed.returncode != 0:
        print("post-pr-comment: could not list comments (%s); not posting" % listed.stderr.strip()[:200])
        return 0
    comments = []
    for value in iter_json(listed.stdout):
        comments.extend(value if isinstance(value, list) else [value])
    mine = [c for c in comments if isinstance(c, dict) and (c.get("user") or {}).get("login") == BOT and (c.get("body") or "").startswith(marker)]
    payload = json.dumps({"body": body})
    if mine:
        done = gh("api", "--method", "PATCH", "repos/%s/issues/comments/%s" % (repo, mine[-1]["id"]), "--input", "-", stdin=payload)
        verb = "updated"
    else:
        done = gh("api", "--method", "POST", "repos/%s/issues/%s/comments" % (repo, pr), "--input", "-", stdin=payload)
        verb = "created"
    if done.returncode != 0:
        print("post-pr-comment: could not write the comment (%s); see the job summary instead" % done.stderr.strip()[:200])
        return 0
    print("post-pr-comment: %s the pre-review comment" % verb)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
