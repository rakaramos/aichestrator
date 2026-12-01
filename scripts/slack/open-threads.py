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
`slack_read conversations_replies` commands.

The thread map (state/thread-map.json, local, never committed) keeps what earlier
ticks learned, so each tick reads each thread once and no read fails:
- "dead": a ts that Slack answers with `thread_not_found` in that channel (a ts
  paired with the wrong channel, or a deleted message). fab-mcp stops a command
  list at its first error, so one dead ts hides every read after it. The script
  skips dead ts values.
- "parents": "<channel> <ts>" -> the thread parent ts. The script prints the
  parent in place of a reply ts, and each parent only once. A parent maps to itself.
Record what a read shows with:
  open-threads.py --dead <channel> <ts>
  open-threads.py --parent <channel> <ts> <parent ts>

`--oldest <ts>` adds an `oldest` filter, but only to threads whose parent is in
the map. Slack then returns the parent plus the newer replies. A ts that is not
in the map gets no filter: it can be a reply, and the read must show its
`thread_ts` first. The tick keeps only replies newer than the last tick itself.
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLOSED = {"done", "closed", "merged"}
TS_RE = r"\d{10}\.\d{6}"
CHANNEL_RE = r"[CDG][A-Z0-9]{8,}"


def map_path():
    return os.path.join(ROOT, "state", "thread-map.json")


def load_map():
    try:
        with open(map_path()) as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    return {"dead": [list(x) for x in data.get("dead", [])], "parents": dict(data.get("parents", {}))}


def save_map(data):
    data["dead"] = sorted({tuple(x) for x in data["dead"]})
    os.makedirs(os.path.dirname(map_path()), exist_ok=True)
    tmp = map_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, map_path())


def resolve(threads, data):
    """Drop dead ts values, swap a known reply ts for its parent, keep each thread once.
    Returns (channel, ts, parent_known) tuples."""
    dead = {tuple(x) for x in data["dead"]}
    parents = data["parents"]
    out = {}
    for ch, ts in threads:
        if (ch, ts) in dead:
            continue
        parent = parents.get(f"{ch} {ts}")
        if parent:
            if (ch, parent) not in dead:
                out[(ch, parent)] = True
        else:
            out.setdefault((ch, ts), False)
    return sorted((ch, ts, known) for (ch, ts), known in out.items())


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
    ts_re = TS_RE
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


def record(argv):
    """--dead <channel> <ts> | --parent <channel> <ts> <parent ts>: update the thread map."""
    kind, vals = argv[0], argv[1:]
    want = 2 if kind == "--dead" else 3
    if len(vals) != want or not re.fullmatch(CHANNEL_RE, vals[0]) \
            or not all(re.fullmatch(TS_RE, v) for v in vals[1:]):
        print(f"usage: open-threads.py {kind} <channel> <ts>" + (" <parent ts>" if want == 3 else ""),
              file=sys.stderr)
        return 2
    data = load_map()
    if kind == "--dead":
        data["dead"].append(vals)
    else:
        ch, ts, parent = vals
        data["parents"][f"{ch} {ts}"] = parent
        data["parents"][f"{ch} {parent}"] = parent
    save_map(data)
    return 0


def main(argv):
    if argv and argv[0] in ("--dead", "--parent"):
        return record(argv)
    oldest = None
    if "--oldest" in argv:
        i = argv.index("--oldest")
        oldest = argv[i + 1] if i + 1 < len(argv) else ""
        if not re.fullmatch(rf"{TS_RE}|\d{{10}}", oldest):
            print("usage: open-threads.py [--json] [--oldest <ts>]", file=sys.stderr)
            return 2
    threads = resolve(open_threads(), load_map())
    if "--json" in argv:
        cmds = []
        for ch, ts, known in threads:
            args = {"operation": "conversations_replies", "channel": ch, "ts": ts, "limit": 200}
            if oldest and known:
                args["oldest"] = oldest
            cmds.append({"tool": "slack_read", "args": args})
        print(json.dumps(cmds))
    else:
        for ch, ts, known in threads:
            print(ch, ts, "parent" if known else "unknown")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
