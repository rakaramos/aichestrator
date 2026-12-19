#!/usr/bin/env python3
"""List new reviews, review comments and PR comments on every open PR of the owner since a time,
and every open PR of others that asks for the owner's review or mentions the owner.

Usage: pr-activity.py <since ISO-8601, e.g. 2026-11-06T12:00:00Z>
Reads the owner and orgs from config/watch.json. Needs `gh` signed in.
Prints one line per new item from someone other than the owner, and one line per PR whose checks failed since then.
Prints REVIEW-REQ for every open PR where the owner is a requested reviewer, on every run until the owner reviews it,
and MENTION for every open PR of others that mentions the owner and changed since then.
Prints nothing when there is no news, so the tick can stay quiet.
Each `gh api` call gets up to 3 attempts. When a call still fails, the script exits with status 1
and one error line; the tick then keeps its old GitHub cursor.
"""
import json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# Bot comments that only report state (a summary, preview controls, review bookkeeping). Anything else from a bot is news.
STATUS_MARKERS = (
    "<!-- forge:preview-controls",
    "<!-- codefox-request:",
    "<!-- codefox-state:",
    "<!-- This is an auto-generated comment: summarize by coderabbit.ai -->",
)


ATTEMPTS = 3
# Errors that a retry does not fix: the request itself is wrong, or access is missing.
FINAL_ERRORS = ("HTTP 401", "HTTP 403", "HTTP 404", "HTTP 422")


def gh(*args):
    """`gh api` with retries. A transient error (a 5xx, a reset connection, a cut JSON page)
    stops the whole run otherwise, and the tick then has to keep its old cursor and run again."""
    for attempt in range(1, ATTEMPTS + 1):
        proc = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
        error = proc.stderr.strip()
        if proc.returncode == 0:
            try:
                return json.loads(proc.stdout) if proc.stdout.strip() else []
            except json.JSONDecodeError as e:
                error = f"bad JSON: {e}"
        if attempt == ATTEMPTS or any(code in error for code in FINAL_ERRORS):
            sys.exit(f"gh api {' '.join(args)} failed after {attempt} attempt(s): {error}")
        time.sleep(2 * attempt)


def at(stamp):
    """A timezone-aware time from an ISO-8601 string ('Z' or an offset); None for a missing stamp."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")) if stamp else None


def after(stamp, since):
    t = at(stamp)
    return t is not None and t > since


def gh_all(path):
    """Every page of a list endpoint."""
    pages = gh("--paginate", "--slurp", path)
    return [item for page in pages for item in page]


def search(q):
    pages = gh("--paginate", "--slurp", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100")
    return [item for page in pages for item in page["items"]]


def pr_ref(pr):
    return f"{pr['repository_url'].split('/repos/')[1].split('/')[1]}#{pr['number']}"


def asks_of_others(org, owner, since):
    """PRs of others that wait on the owner: a review request (every run) or a new mention (since `since`)."""
    requested = search(f"org:{org} is:pr is:open review-requested:{owner}")
    for pr in requested:
        print(f"REVIEW-REQ {pr_ref(pr)} {pr['user']['login']} {pr['title'][:100]}")
    seen = {pr["number"] for pr in requested}
    for pr in search(f"org:{org} is:pr is:open mentions:{owner} -author:{owner}"):
        if pr["number"] not in seen and after(pr["updated_at"], since):
            print(f"MENTION {pr_ref(pr)} {pr['user']['login']} {pr['title'][:100]}")


def pr_lines(pr, owner, since):
    """The news lines of one open PR of the owner."""
    lines = []
    repo = pr["repository_url"].split("/repos/")[1]
    n = pr["number"]
    ref = f"{repo.split('/')[1]}#{n}"
    for r in gh_all(f"repos/{repo}/pulls/{n}/reviews?per_page=100"):
        if r["user"]["login"] != owner and after(r.get("submitted_at"), since):
            lines.append(f"REVIEW  {ref} {r['user']['login']} {r['state']} {r['submitted_at']}")
    for c in gh_all(f"repos/{repo}/pulls/{n}/comments?per_page=100"):
        if c["user"]["login"] != owner and after(c["created_at"], since):
            body = " ".join(c["body"].split())[:120]
            lines.append(f"THREAD  {ref} {c['user']['login']} {c['path']}:{c.get('line')} {body}")
    for c in gh_all(f"repos/{repo}/issues/{n}/comments?per_page=100"):
        if c["user"]["login"].endswith("[bot]") and any(m in c["body"] for m in STATUS_MARKERS):
            continue
        if c["user"]["login"] != owner and after(c["created_at"], since):
            body = " ".join(c["body"].split())[:120]
            lines.append(f"COMMENT {ref} {c['user']['login']} {body}")
    head = gh(f"repos/{repo}/pulls/{n}")["head"]["sha"]
    runs = [r for page in gh("--paginate", "--slurp", f"repos/{repo}/commits/{head}/check-runs?per_page=100")
            for r in page.get("check_runs", [])]
    # Only failures that finished after `since`, so an old red PR is reported once, not on every tick.
    failed = sorted({r["name"] for r in runs
                     if r.get("conclusion") in ("failure", "timed_out") and after(r.get("completed_at"), since)})
    statuses = [x for page in gh("--paginate", "--slurp", f"repos/{repo}/commits/{head}/status?per_page=100")
                for x in page.get("statuses", [])]
    failed += sorted({s["context"] for s in statuses if s["state"] in ("failure", "error") and after(s["updated_at"], since)})
    if failed:
        lines.append(f"CI-FAIL {ref} {head[:8]} {', '.join(failed)}")
    return lines


# PRs checked at the same time. Small, so the run stays far below GitHub's secondary rate limits.
WORKERS = 6


def main():
    since = at(sys.argv[1])
    if since.tzinfo is None:
        sys.exit("since needs a timezone, for example 2026-11-06T12:00:00Z")
    cfg = json.load(open(os.path.join(ROOT, "config", "watch.json")))
    owner = cfg["owner"]["github"]
    for org in cfg["github_orgs"]:
        asks_of_others(org, owner, since)
        prs = search(f"org:{org} is:pr is:open author:{owner}")
        # map() keeps the PR order. A failed gh call raises SystemExit in its worker,
        # and the loop raises it again here, so the run still exits 1 with the error line.
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for lines in pool.map(lambda pr: pr_lines(pr, owner, since), prs):
                for line in lines:
                    print(line)


if __name__ == "__main__":
    main()
