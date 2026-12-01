#!/usr/bin/env python3
"""Print the Slack threads that open ledger items name, as fab-mcp read commands.

Usage: open-threads.py [--oldest TS] [--json]

Why: `conversations_history` returns only top-level messages, and the 48-hour
`reply_count` check only sees threads whose parent message is less than 48 hours
old. A reply in an older thread (for example a request thread from last week)
is missed by both. Search finds it only after Slack indexes it. So each tick
reads the replies of every thread that an open ledger item names, directly.

A thread is named by an item when the item text holds a watched channel ID
followed closely by a Slack ts. Items with status done, closed or merged are
skipped. The channel list comes from config/watch.json.

Output: one "<channel> <ts>" line per thread, or with --json a list of fab-mcp
`slack_read conversations_replies` commands (with `oldest` when given).
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLOSED = {"done", "closed", "merged"}


def watched_channels():
    with open(os.path.join(ROOT, "config", "watch.json")) as f:
        return {c["id"] for c in json.load(f).get("slack_channels", [])}


def open_threads():
    path = os.path.join(ROOT, "state", "open-requests.json")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        items = json.load(f)
    watched = watched_channels()
    found = set()
    for item in items:
        if item.get("status") in CLOSED:
            continue
        text = json.dumps(item)
        for ch, ts in re.findall(r"(C[A-Z0-9]{8,})[^0-9]{1,40}?(1\d{9}\.\d{6})", text):
            if ch in watched:
                found.add((ch, ts))
    return sorted(found)


def main(argv):
    oldest = None
    if "--oldest" in argv:
        oldest = argv[argv.index("--oldest") + 1]
    threads = open_threads()
    if "--json" in argv:
        cmds = []
        for ch, ts in threads:
            args = {"operation": "conversations_replies", "channel": ch, "ts": ts, "limit": 50}
            if oldest:
                args["oldest"] = oldest
            cmds.append({"tool": "slack_read", "args": args})
        print(json.dumps(cmds))
    else:
        for ch, ts in threads:
            print(ch, ts)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
