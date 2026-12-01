#!/usr/bin/env python3
"""Print the Slack threads that open ledger items name, as fab-mcp read commands.

Usage: open-threads.py [--json]

Why: `conversations_history` returns only top-level messages, and the 48-hour
`reply_count` check only sees threads whose parent message is less than 48 hours
old. A reply in an older thread (for example a request thread from last week)
is missed by both. Search finds it only after Slack indexes it. So each tick
reads the replies of every thread that an open ledger item names, directly.

A thread is named by an item when one object holds a "channel" key with a
watched channel and "ts" or "thread" keys with Slack ts values, or when one
string value holds one watched channel ID and Slack ts values, or a Slack
permalink. Items with status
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
    found = set()
    for item in items:
        if item.get("status") in CLOSED:
            continue
        # 1. separate fields in one object: a key with "channel" holding a watched
        #    channel, and keys with "ts" or "thread" holding Slack ts values
        for obj in objects(item):
            chans = {v for k, v in obj.items() if "channel" in k.lower() and v in watched}
            if len(chans) != 1:
                continue
            ch = chans.pop()
            for k, v in obj.items():
                if re.search(r"(^|_)ts$|thread", k.lower()) and isinstance(v, str):
                    for ts in re.findall(rf"(?<![\d.])({ts_re})(?![\d])", v):
                        found.add((ch, ts))
        # 2. each string value on its own, so a ts never pairs with the channel
        #    of another reference in the same item
        for s in strings(item):
            # Slack permalinks: /archives/<channel>/p<16 digits>[?thread_ts=<ts>]
            for m in re.finditer(rf"/archives/({ids})/p(\d{{10}})(\d{{6}})(\?thread_ts=({ts_re}))?", s):
                found.add((m.group(1), m.group(5) or f"{m.group(2)}.{m.group(3)}"))
            plain = re.sub(r"https?://\S+", " ", s)
            chans = set(re.findall(rf"\b({ids})\b", plain))
            if len(chans) == 1:
                ch = chans.pop()
                for ts in re.findall(rf"(?<![\d.])({ts_re})(?![\d])", plain):
                    found.add((ch, ts))
    return sorted(found)


def objects(value):
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from objects(v)
    elif isinstance(value, list):
        for v in value:
            yield from objects(v)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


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
