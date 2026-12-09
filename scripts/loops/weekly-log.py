#!/usr/bin/env python3
"""Keep the log of delivered work for the owner's weekly summary.

Rule: rules/weekly-summary.md. Every tick that closes a piece of work adds
one entry. On the summary day (config/watch.json "weekly_summary"), the first
tick writes a short summary from the entries since the last summary.

Files (local, never committed):
  state/weekly-log.jsonl      one JSON object per line:
                              {"date", "text", "skills": [...], "link", "id", "added"}
                              ("added" is the UTC time of the add: the window
                              of a summary is every entry added after the
                              last summary was sent)
  state/weekly-summary.json   {"last_sent": "YYYY-MM-DD", "sent_at": UTC ISO time, "count": N}
  state/weekly/<date>.md      the summary text of each week

Usage:
  weekly-log.py add --text T --skills "A,B" [--date YYYY-MM-DD] [--link URL] [--id ID]
                    add one delivered piece of work. An entry with the same
                    --id is replaced, so a tick can add an item again safely.
  weekly-log.py due print "DUE <since> <until>" when today (owner's local
                    time) is the summary day, the hour is at or after
                    from_hour, and no summary was sent today. Else "NOT DUE".
  weekly-log.py list [--since YYYY-MM-DD]
                    print the entries since the last summary (or --since),
                    oldest first, one line each: date | skills | text | link
  weekly-log.py mark-sent
                    record that today's summary was sent to the owner.

Exit status: 0, or 2 on a usage error.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATE = os.path.join(ROOT, "state")
LOG = os.path.join(STATE, "weekly-log.jsonl")
SENT = os.path.join(STATE, "weekly-summary.json")
CONFIG = os.path.join(ROOT, "config", "watch.json")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def settings():
    try:
        with open(CONFIG) as f:
            cfg = json.load(f).get("weekly_summary") or {}
    except (OSError, ValueError):
        cfg = {}
    return {
        "weekday": str(cfg.get("weekday", "thursday")).lower(),
        "utc_offset_hours": float(cfg.get("utc_offset_hours", 0)),
        "from_hour": int(cfg.get("from_hour", 6)),
    }


def local_now(cfg):
    return datetime.now(timezone.utc) + timedelta(hours=cfg["utc_offset_hours"])


def read_log():
    entries = []
    try:
        with open(LOG) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        entries.append(json.loads(line))
                    except ValueError:
                        print(f"WARN\tskipped a bad line in {LOG}", file=sys.stderr)
    except FileNotFoundError:
        pass
    return entries


def write_log(entries):
    os.makedirs(STATE, exist_ok=True)
    tmp = LOG + ".tmp"
    with open(tmp, "w") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    os.replace(tmp, LOG)


def sent_record():
    try:
        with open(SENT) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def last_sent():
    return sent_record().get("last_sent")


def in_window(e, since, sent_at):
    """An entry belongs to the next summary when it was added after the last
    summary was sent. Without a send time (first run, or --since given), the
    entry date decides."""
    if sent_at and e.get("added"):
        return e["added"] > sent_at
    return e.get("date", "") >= since


def cmd_add(a, cfg):
    date = a.date or local_now(cfg).strftime("%Y-%m-%d")
    skills = [s.strip() for s in (a.skills or "").split(",") if s.strip()]
    entry = {"date": date, "text": a.text.strip(), "skills": skills,
             "added": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if a.link:
        entry["link"] = a.link
    if a.id:
        entry["id"] = a.id
    entries = read_log()
    if a.id:
        entries = [e for e in entries if e.get("id") != a.id]
    entries.append(entry)
    entries.sort(key=lambda e: e.get("date", ""))
    write_log(entries)
    print(f"ADDED\t{date}\t{entry['text']}")


def window_start(cfg):
    sent = last_sent()
    if sent:
        return sent
    return (local_now(cfg) - timedelta(days=7)).strftime("%Y-%m-%d")


def cmd_due(cfg):
    now = local_now(cfg)
    today = now.strftime("%Y-%m-%d")
    if cfg["weekday"] not in DAYS:
        print(f"NOT DUE (unknown weekday {cfg['weekday']!r} in config)")
        return
    if DAYS[now.weekday()] != cfg["weekday"] or now.hour < cfg["from_hour"] or last_sent() == today:
        print("NOT DUE")
        return
    print(f"DUE {window_start(cfg)} {today}")


def cmd_list(a, cfg):
    since = a.since or window_start(cfg)
    sent_at = None if a.since else sent_record().get("sent_at")
    rows = [e for e in read_log() if in_window(e, since, sent_at)]
    for e in rows:
        print("\t".join([e.get("date", "-"), ",".join(e.get("skills", [])) or "-", e.get("text", ""), e.get("link", "")]))
    print(f"{len(rows)} entries since {since}")


def cmd_mark_sent(cfg):
    today = local_now(cfg).strftime("%Y-%m-%d")
    since, sent_at = window_start(cfg), sent_record().get("sent_at")
    count = len([e for e in read_log() if in_window(e, since, sent_at)])
    os.makedirs(STATE, exist_ok=True)
    with open(SENT, "w") as f:
        json.dump({"last_sent": today, "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "count": count}, f, indent=2)
    print(f"SENT\t{today}\t{count} entries")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--text", required=True)
    add.add_argument("--skills", default="")
    add.add_argument("--date")
    add.add_argument("--link")
    add.add_argument("--id")
    sub.add_parser("due")
    ls = sub.add_parser("list")
    ls.add_argument("--since")
    sub.add_parser("mark-sent")
    a = p.parse_args()
    cfg = settings()
    if a.cmd == "add":
        cmd_add(a, cfg)
    elif a.cmd == "due":
        cmd_due(cfg)
    elif a.cmd == "list":
        cmd_list(a, cfg)
    else:
        cmd_mark_sent(cfg)


if __name__ == "__main__":
    main()
