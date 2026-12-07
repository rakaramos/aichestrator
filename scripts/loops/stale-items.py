#!/usr/bin/env python3
"""List open ledger items older than N days whose linked work is finished.

Rule (rules/request-loops.md, "Weekly staleness check"): an item stays open
only while its work is open. When every PR linked to an old item is merged
or closed, or its card is archived or in a done list, the item is a close
candidate. The tick checks the candidate, posts the completion reply when
one is due, and closes the item.

The script reads PR, card and thread references from the item fields
(pr, prs, card, url, links, thread, thread_ts, channel, source, ask, title,
blocked_on, waiting_on, next_step). It checks PRs with `gh` and cards with
the Trello API (TRELLO_API_KEY and TRELLO_TOKEN in the environment). It
cannot read Slack, so it prints the thread of each item for the tick to read
with conversations_replies.

Usage:
  stale-items.py [--days 7] [--ledger P] [--json]
  stale-items.py --due      run only when the last completed check is 7 or
                            more days ago (time kept in state/stale-check.json);
                            print "NOT DUE" and exit 0 otherwise
  stale-items.py --mark-done
                            record the check as completed. Run it only after
                            every listed item is closed or has its next step,
                            so an interrupted tick shows the list again.

Exit status: 0 always, unless the ledger cannot be read. Each line that
cannot be checked says why.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEDGER = os.path.join(ROOT, "state", "open-requests.json")
DUE_FILE = os.path.join(ROOT, "state", "stale-check.json")
WATCH = os.path.join(ROOT, "config", "watch.json")

CLOSED = {"done", "closed", "merged", "parked", "cancelled", "dropped"}
DATE_FIELDS = ("asked_at", "created", "created_at", "opened", "opened_at")
REF_FIELDS = ("pr", "prs", "card", "url", "links", "source", "ask", "title",
              "blocked_on", "waiting_on", "next_step")
THREAD_FIELDS = ("thread", "thread_ts", "channel", "card", "source", "url")
# A list name that means the work is finished, for example "Done", "Live 11/2026" or "✅ Release 12.0".
DONE_LIST = re.compile(r"(\b(done|released|shipped|live|closed|archive)\b|^\W*✅)", re.I)
# Words that turn a done word into work still to do: "Not Done", "Ready for Release", "To be Shipped".
NOT_DONE_LIST = re.compile(r"\b(not|to|ready|pending|awaiting|waiting|before|next|todo|planned)\b", re.I)
# Words before "#N" that are not repository names.
NOT_REPOS = {"pr", "prs", "issue", "issues", "pull", "build", "ticket", "step", "item"}

PR_URL = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)/(?:pull|issues)/(\d+)")
PR_FULL = re.compile(r"(?<![\w/.-])([\w.-]+)/([\w.-]+)#(\d+)\b")
PR_SHORT = re.compile(r"(?<![\w/.-])([A-Za-z][\w.-]*[A-Za-z0-9])#(\d+)\b")
TRELLO_URL = re.compile(r"trello\.com/c/([A-Za-z0-9]{8})")
TRELLO_ID = re.compile(r"\bTRELLO-([A-Za-z0-9]{8})\b")
CARD_SHORT = re.compile(r"^[A-Za-z0-9]{8}$")
CHANNEL = re.compile(r"\b([CDG][A-Z0-9]{8,})\b")
TS = re.compile(r"\b(\d{10}\.\d{6})\b")
# A Slack permalink: /archives/<channel>/p<ts without the dot>.
PERMALINK = re.compile(r"/archives/([CDG][A-Z0-9]{8,})/p(\d{10})(\d{6})\b")
DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)")


def text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def default_org():
    """The org of a short "repo#N" reference: only when exactly one org is configured.
    With more orgs the reference stays unresolved, so a same-named repo cannot decide it."""
    try:
        with open(WATCH) as f:
            orgs = json.load(f).get("github_orgs") or []
    except (OSError, ValueError):
        orgs = []
    return orgs[0] if len(orgs) == 1 else None


def item_date(item):
    """The first date in the date fields, else the first date in source or ask."""
    for field in DATE_FIELDS + ("source", "ask"):
        for found in DATE.findall(text(item.get(field))):
            try:
                return datetime.strptime(found, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                continue  # a date-shaped text that is not a date, for example 2026-11-31
    return None


def pr_refs(item, org):
    refs = set()
    for field in REF_FIELDS:
        value = text(item.get(field))
        for owner, repo, num in PR_URL.findall(value):
            refs.add((owner, repo, int(num)))
        value = PR_URL.sub(" ", value)
        for owner, repo, num in PR_FULL.findall(value):
            refs.add((owner, repo, int(num)))
        value = PR_FULL.sub(" ", value)
        for repo, num in PR_SHORT.findall(value):
            if repo.lower() not in NOT_REPOS:
                refs.add((org or "?", repo, int(num)))
    return sorted(refs)


def card_refs(item):
    refs = set()
    for field in REF_FIELDS + ("id",):
        value = text(item.get(field))
        refs.update(TRELLO_URL.findall(value))
        refs.update(TRELLO_ID.findall(value))
    card = item.get("card")
    if isinstance(card, str) and CARD_SHORT.match(card) and text(item.get("source")).startswith("trello"):
        refs.add(card)
    return sorted(refs)


def thread_ref(item):
    """channel/ts of the request thread, when the item names one."""
    channel = item.get("channel") if isinstance(item.get("channel"), str) else None
    ts = None
    # Read every field first: the ts and the channel can be in different fields.
    for field in THREAD_FIELDS:
        value = text(item.get(field))
        m = PERMALINK.search(value)
        if m and not ts:
            channel = channel or m.group(1)
            ts = f"{m.group(2)}.{m.group(3)}"
        if not channel:
            m = CHANNEL.search(value)
            if m:
                channel = m.group(1)
        if not ts and field != "channel":
            m = TS.search(value)
            if m:
                ts = m.group(1)
    return f"{channel or '?'}/{ts}" if ts else None


def pr_state(ref):
    """merged, closed, open, or error text. Uses the issues API: it answers for PRs and issues."""
    owner, repo, num = ref
    if owner == "?":
        return "error: short repo name and more than one org in config/watch.json"
    err = ""
    for _ in range(3):
        try:
            proc = subprocess.run(
                ["gh", "api", f"repos/{owner}/{repo}/issues/{num}",
                 "--jq", "{state: .state, merged: .pull_request.merged_at}"],
                capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"error: gh: {e}"[:100]
        if proc.returncode == 0:
            data = json.loads(proc.stdout)
            if data.get("merged"):
                return "merged"
            return data.get("state") or "unknown"
        err = proc.stderr.strip()
        if any(code in err for code in ("HTTP 404", "HTTP 401", "HTTP 403", "HTTP 410")):
            return "error: " + err.splitlines()[-1][:80]
    return "error: " + err.splitlines()[-1][:80] if err else "error"


def trello_get(path):
    key, token = os.environ.get("TRELLO_API_KEY"), os.environ.get("TRELLO_TOKEN")
    if not key or not token:
        raise RuntimeError("TRELLO_API_KEY or TRELLO_TOKEN is not set")
    req = urllib.request.Request(
        "https://api.trello.com/1/" + path,
        headers={"Authorization": f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def card_state(card):
    """archived, done list <name>, open list <name>, or error text."""
    try:
        data = trello_get(f"cards/{card}?fields=closed,name&list=true&list_fields=name")
    except (urllib.error.URLError, RuntimeError, ValueError) as e:
        return f"error: {e}"[:100]
    if data.get("closed"):
        return "archived"
    name = (data.get("list") or {}).get("name") or "?"
    done = DONE_LIST.search(name) and not NOT_DONE_LIST.search(name)
    return ("done list " if done else "open list ") + repr(name)


def verdict(prs, cards):
    """close (all linked work finished), open (some work open), check (nothing to decide on,
    or a reference that could not be read: it could still be open)."""
    states = [s for _, s in prs] + [s for _, s in cards]
    finished = [s for s in states if s in ("merged", "closed", "archived") or s.startswith("done list")]
    unfinished = [s for s in states if s == "open" or s.startswith("open list")]
    if unfinished:
        return "open"
    if finished and len(finished) == len(states):
        return "close"
    return "check"


def is_due():
    try:
        with open(DUE_FILE) as f:
            last = datetime.fromisoformat(json.load(f)["last_run"])
    except (OSError, ValueError, KeyError):
        return True
    return datetime.now(timezone.utc) - last >= timedelta(days=7)


def mark_run():
    os.makedirs(os.path.dirname(DUE_FILE), exist_ok=True)
    with open(DUE_FILE, "w") as f:
        json.dump({"last_run": datetime.now(timezone.utc).isoformat(timespec="seconds")}, f)


def main():
    args = sys.argv[1:]
    days = int(args[args.index("--days") + 1]) if "--days" in args else 7
    ledger = args[args.index("--ledger") + 1] if "--ledger" in args else LEDGER
    if "--mark-done" in args:
        mark_run()
        print("Staleness check recorded as completed")
        return 0
    if "--due" in args and not is_due():
        print("NOT DUE: the last staleness check is less than 7 days old")
        return 0
    try:
        with open(ledger) as f:
            items = json.load(f)
    except FileNotFoundError:
        items = []  # a fresh install has no ledger yet (prompts/tick.md starts it as [])
    org = default_org()
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    rows = []
    for item in items:
        if (item.get("status") or "") in CLOSED:
            continue
        when = item_date(item)
        if when and when > cutoff:
            continue
        rows.append({
            "id": item.get("id") or "(no id)",
            "status": item.get("status"),
            "date": when.date().isoformat() if when else "unknown",
            "prs": pr_refs(item, org),
            "cards": card_refs(item),
            "thread": thread_ref(item),
        })

    all_prs = sorted({p for r in rows for p in r["prs"]})
    all_cards = sorted({c for r in rows for c in r["cards"]})
    with ThreadPoolExecutor(max_workers=8) as pool:
        pr_states = dict(zip(all_prs, pool.map(pr_state, all_prs)))
        card_states = dict(zip(all_cards, pool.map(card_state, all_cards)))

    for r in rows:
        r["prs"] = [(f"{o}/{n}#{k}", pr_states[(o, n, k)]) for o, n, k in r["prs"]]
        r["cards"] = [(c, card_states[c]) for c in r["cards"]]
        r["verdict"] = verdict(r["prs"], r["cards"])

    if "--json" in args:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0

    groups = (
        ("close", "CLOSE CANDIDATES (all linked work is merged, closed or archived: check, reply if due, close)"),
        ("open", "STILL OPEN (linked work is open)"),
        ("check", "NO DECIDING LINK (no link, or a link that could not be read: read the thread or card by hand)"),
    )
    print(f"Open items older than {days} days (or with no date): {len(rows)}")
    for key, title in groups:
        group = [r for r in rows if r["verdict"] == key]
        if not group:
            continue
        print(f"\n{title}: {len(group)}")
        for r in group:
            links = [f"{ref} {state}" for ref, state in r["prs"] + r["cards"]]
            if r["thread"]:
                links.append(f"thread {r['thread']}")
            print(f"- {r['id']} [{r['status']}, since {r['date']}]: " + ("; ".join(links) or "no link"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
