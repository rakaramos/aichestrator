#!/usr/bin/env python3
"""Print the Slack threads that open ledger items name, as fab-mcp read commands.

Usage: open-threads.py [--json]

Why: `conversations_history` returns only top-level messages, and the 48-hour
`reply_count` check only sees threads whose parent message is less than 48 hours
old. A reply in an older thread (for example a request thread from last week)
is missed by both. Search finds it only after Slack indexes it. So each tick
reads the replies of every thread that an open ledger item names, directly.

A thread is named by an item when its "channel" and "thread_ts" fields hold a
watched channel and a Slack ts, or when its text holds a watched channel ID
(C... or D...) and a Slack ts close together, in either order. Items with status
done, closed or merged are skipped. The channel list comes from config/watch.json.
A ts can be a reply, not the thread parent. Slack then returns only that one
message, with its parent in `thread_ts`. So when a result's first message has a
`thread_ts` that differs from the ts asked, read again with that `thread_ts`
(and use the parent from then on). Each command reads up to 200 replies; when a
result says has_more, read the next page with its cursor before the tick moves on.

Output: one "<channel> <ts>" line per thread, or with --json a list of fab-mcp
`slack_read conversations_replies` commands. They carry no `oldest` filter:
Slack returns only the named message for a reply ts, and an `oldest` filter could
hide it, so the parent could not be found. The tick keeps only replies newer than
the last tick itself.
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
    if not watched:
        return []
    ids = "|".join(re.escape(c) for c in sorted(watched))
    ts_re = r"\d{10}\.\d{6}"
    # channel then ts, or ts then channel, within a short span of text
    pairs = [
        re.compile(rf"({ids})[^\n]{{0,80}}?({ts_re})"),
        re.compile(rf"({ts_re})[^\n]{{0,80}}?({ids})"),
    ]
    found = set()
    for item in items:
        if item.get("status") in CLOSED:
            continue
        # structured fields first: "channel" with "thread_ts"
        ch, ts = item.get("channel"), item.get("thread_ts")
        if ch in watched and isinstance(ts, str) and re.fullmatch(ts_re, ts):
            found.add((ch, ts))
        text = json.dumps(item)
        for m in pairs[0].finditer(text):
            found.add((m.group(1), m.group(2)))
        for m in pairs[1].finditer(text):
            found.add((m.group(2), m.group(1)))
        # Slack permalinks: /archives/<channel>/p<16 digits>, and ?thread_ts=<ts>
        for m in re.finditer(rf"/archives/({ids})/p(\d{{10}})(\d{{6}})", text):
            found.add((m.group(1), f"{m.group(2)}.{m.group(3)}"))
        for m in re.finditer(rf"/archives/({ids})/p\d{{16}}\?thread_ts=({ts_re})", text):
            found.add((m.group(1), m.group(2)))
    return sorted(found)


def main(argv):
    threads = open_threads()
    if "--json" in argv:
        cmds = []
        for ch, ts in threads:
            args = {"operation": "conversations_replies", "channel": ch, "ts": ts, "limit": 200}
            cmds.append({"tool": "slack_read", "args": args})
        print(json.dumps(cmds))
    else:
        for ch, ts in threads:
            print(ch, ts)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
