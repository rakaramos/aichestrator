#!/usr/bin/env python3
"""List open ledger items whose request has no visible child session.

Rule (rules/request-loops.md): every open request is owned by a child
session of the orchestrator that the owner can open and steer. A loop
that is a scheduled-task run (hidden), a background agent, or missing
breaks that rule. Ticks cannot fix it, because the app refuses
start_session on automated turns. The first owner turn must fix it.

An item that waits for the owner (status waiting_owner or needs_<owner>,
or a blocked_on / waiting_on that names the owner) needs more: an id and
a live session that holds the details and the exact step for the owner.
A loop of kind "orchestrator", an archived session or a session that is
gone does not count, because the owner has nothing to open.

The script cannot call the app's session tools. It reads the app's local
session store instead (one JSON file per session, with isArchived, and a
deleted_<uuid> marker for a deleted session). When the store is missing
or does not know an id, the line says "check with get_session", and the
tick checks that id with get_session.

Usage:
  hidden-loops.py            print the list (exit 1 when it is not empty)
  hidden-loops.py --json     print the list as JSON (same exit code)
  hidden-loops.py --ledger P read the ledger at P (default: state/open-requests.json)
  hidden-loops.py --hook     UserPromptSubmit hook: read the hook JSON on
                             stdin and inject the list as context, only in
                             the orchestrator folder

Environment:
  AICHESTRATOR_SESSION_STORE  the app's session store folder (default:
                              ~/Library/Application Support/Claude/claude-code-sessions)
"""
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEDGER = os.path.join(ROOT, "state", "open-requests.json")
WATCH = os.path.join(ROOT, "config", "watch.json")
SESSION_STORE = os.environ.get(
    "AICHESTRATOR_SESSION_STORE",
    os.path.expanduser("~/Library/Application Support/Claude/claude-code-sessions"),
)

CLOSED = {"done", "closed", "merged", "parked", "cancelled", "dropped"}
# Statuses where work is still to do, so a missing loop is a defect.
ACTIVE = {"open", "new", "in_progress"}
# Statuses that say the item waits for the owner. "needs_<owner name>" counts too.
OWNER_STATUSES = {"waiting_owner", "needs_owner"}
# Words after "<owner>'s" that name an action of the owner, so the item waits for the owner.
OWNER_ACTIONS = (r"(approval|approve|decision|decide|review|ok|okay|go|go-ahead|sign-off|signoff|yes|"
                 r"input|reply|answer|call|confirmation|confirm|test|run|action|choice|merge|release|deploy)\b")
# Fields that name who the item waits for.
WAIT_FIELDS = ("blocked_on", "waiting_on")
# A loop kind the owner cannot open as a session.
NOT_VISIBLE = {"scheduled_task", "agent"}
TICK_PREFIX = "Orchestrator tick:"
# Prompts that come from automation, not from the owner. The app refuses
# start_session on these turns too, so they get the tick text.
AUTOMATED_MARKERS = (
    "Another Claude session sent a message",
    "<cross-session-message",
    "<task-notification",
    "<side-sessions-event",
    "[SYSTEM NOTIFICATION",
)


def owner_names():
    """Names that mean the owner in a blocked_on text: owner.names and the GitHub login."""
    try:
        with open(WATCH) as f:
            owner = json.load(f).get("owner") or {}
    except (OSError, ValueError):
        owner = {}
    # "owner" itself counts: a blocked_on text often says "owner decision".
    names = ["owner"] + list(owner.get("names") or [])
    if owner.get("github"):
        names.append(owner["github"])
    return [n for n in names if n]


def waits_for_owner(item, names):
    status = (item.get("status") or "").lower()
    if status in OWNER_STATUSES:
        return True
    lowered = {n.lower() for n in names}
    if status.startswith("needs_") and status[len("needs_"):] in lowered:
        return True
    for field in WAIT_FIELDS:
        value = item.get(field)
        if not value:
            continue
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        for name in names:
            # "Rafael", "Rafael: date", "Wojtek/Rafael" count. A possessive counts only before
            # an action of the owner ("Rafael's approval", "the owner's decision"). Other
            # possessives ("answers to Rafael's questions") wait for someone else.
            if re.search(rf"(?<![\w']){re.escape(name)}\b(?!['’]s)", value, re.I):
                return True
            if re.search(rf"(?<![\w']){re.escape(name)}['’]s\s+{OWNER_ACTIONS}", value, re.I):
                return True
    return False


class SessionStore:
    """Read-only view of the app's local session store."""

    def __init__(self, root):
        self.files = {}
        self.deleted = set()
        self.archived = set()
        self.found = False
        for folder in glob.glob(os.path.join(root, "*", "*")):
            if not os.path.isdir(folder):
                continue
            self.found = True
            for path in glob.glob(os.path.join(folder, "local_*.json")):
                self.files[os.path.basename(path)[: -len(".json")]] = path
            for path in glob.glob(os.path.join(folder, "deleted_*")):
                self.deleted.add("local_" + os.path.basename(path)[len("deleted_"):])
            try:
                with open(os.path.join(folder, "archived-sessions.idx")) as f:
                    self.archived.update(json.load(f).get("archived") or [])
            except (OSError, ValueError):
                pass

    def state(self, sid):
        """live, archived, deleted, or unknown (the store cannot tell, or does not list the id:
        the store can be incomplete, so the tick checks it with get_session)."""
        if not self.found or not sid.startswith("local_"):
            return "unknown"
        if sid in self.deleted:
            return "deleted"
        path = self.files.get(sid)
        if path:
            try:
                with open(path) as f:
                    data = json.load(f)
            except (OSError, ValueError):
                return "unknown"
            return "archived" if (data.get("isArchived") or sid in self.archived) else "live"
        if sid in self.archived:
            return "archived"
        return "unknown"


SESSION_PROBLEM = {
    "archived": "session {sid} is archived",
    "deleted": "session {sid} is deleted",
    "unknown": "session {sid}: state unknown, check with get_session",
}


def problem(rid, status, what, loop=None, kind="loop", sid=None):
    return {"id": rid, "status": status, "what": what, "loop": loop, "kind": kind, "session": sid}


def find_problems(ledger=LEDGER, store=None):
    with open(ledger) as f:
        items = json.load(f)
    store = store or SessionStore(SESSION_STORE)
    names = owner_names()
    problems = []
    for item in items:
        status = item.get("status") or ""
        if status in CLOSED:
            continue
        loop = item.get("loop") or None
        rid = item.get("id") or "(no id)"
        if waits_for_owner(item, names):
            # The owner must have a session to open, with the details and the step.
            reasons = []
            sid = (loop or {}).get("id")
            if not item.get("id"):
                reasons.append("no id")
            if not loop:
                reasons.append("no loop")
            elif loop.get("kind") != "session" or not sid:
                reasons.append(f"loop kind '{loop.get('kind')}' is not a session with an id")
            elif loop.get("hidden") or loop.get("kind") in NOT_VISIBLE:
                reasons.append("hidden scheduled-task run" if (loop.get("hidden") or loop.get("kind") == "scheduled_task") else "background agent")
            else:
                state = store.state(sid)
                if state != "live":
                    reasons.append(SESSION_PROBLEM[state].format(sid=sid))
            if reasons:
                problems.append(problem(rid, status, "waits for the owner: " + "; ".join(reasons), loop, "owner_wait", sid))
            continue
        if not loop:
            if status in ACTIVE:
                problems.append(problem(rid, status, "no loop"))
            continue
        kind = loop.get("kind")
        if kind == "orchestrator":
            # Declared on purpose: the orchestrator itself owns it (for
            # example a thread it only relays). Needs a "reason".
            continue
        if loop.get("hidden") or kind in NOT_VISIBLE:
            what = "hidden scheduled-task run" if (loop.get("hidden") or kind == "scheduled_task") else "background agent"
            problems.append(problem(rid, status, what, loop))
            continue
        sid = loop.get("id")
        if kind == "session" and sid:
            state = store.state(sid)
            if state != "live":
                problems.append(problem(rid, status, "loop " + SESSION_PROBLEM[state].format(sid=sid), loop, "dead_loop", sid))
    # A request routed into the session of another request has no session
    # named for it: the owner sees the hourglass and no session. Each open
    # request gets its own session, unless the item says on purpose that it
    # is part of another request (loop.folded_into = that request's id).
    owners = {}
    for item in items:
        if (item.get("status") or "") in CLOSED:
            continue
        loop = item.get("loop") or {}
        if loop.get("kind") == "session" and loop.get("id") and not loop.get("folded_into"):
            owners.setdefault(loop["id"], []).append(item.get("id") or "(no id)")
    for sid, rids in owners.items():
        if len(rids) > 1:
            for rid in rids[1:]:
                problems.append(problem(rid, "shared", f"shares session {sid} with {rids[0]} (start its own session, or set loop.folded_into)", kind="shared", sid=sid))
    return problems


def format_list(problems):
    lines = []
    for p in problems:
        loop = p["loop"]
        ref = ""
        if loop and p["kind"] == "loop":
            bits = [loop.get("id"), loop.get("task"), loop.get("progress")]
            ref = " — " + ", ".join(str(b) for b in bits if b)
        lines.append(f"- {p['id']} [{p['status']}]: {p['what']}{ref}")
    unknown = sorted({p["session"] for p in problems if p["session"] and "state unknown" in p["what"]})
    if unknown:
        lines.append("Check with get_session: " + ", ".join(unknown))
    return "\n".join(lines)


CHECK_UNKNOWN = (
    "First check each id on the 'Check with get_session' line with get_session: a live session "
    "clears only the session part of its line (fix any other defect on that line, such as 'no id'); "
    "treat an archived or not-found one like the lines below. "
)

OWNER_WAIT_STEPS = (
    "For each 'waits for the owner' item: first check its live state (PR, card, thread); "
    "when the work is done, close the item (scripts/loops/stale-items.py lists close candidates). "
    "Otherwise give it an id and a visible session that holds the details and the exact step "
    "for the owner, and record loop {kind:'session', id, progress, child_of}. "
    "For each 'loop session archived / deleted' item: close it when its work is done, "
    "else start a new session with the brief plus 'resume from PROGRESS.md'."
)


def hook():
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    cwd = data.get("cwd") or os.getcwd()
    if os.path.realpath(cwd) != os.path.realpath(ROOT):
        return 0
    if not os.path.exists(LEDGER):
        return 0
    problems = find_problems()
    if not problems:
        return 0
    listing = format_list(problems)
    prompt = (data.get("prompt") or "").lstrip()
    # The app puts <system-reminder> blocks (session notes, linked-session
    # lists) before the event text, so a side-sessions event can start far
    # beyond the first 400 characters. Remove those blocks first.
    body = re.sub(r"<system-reminder>.*?</system-reminder>", "", prompt, flags=re.S).lstrip()
    automated = body.startswith(TICK_PREFIX) or any(m in body[:400] for m in AUTOMATED_MARKERS)
    if automated:
        text = (
            "ORCHESTRATOR GUARD: these open requests have no visible child session:\n"
            f"{listing}\n"
            + CHECK_UNKNOWN +
            "This turn cannot call start_session (automated turn: a tick or a message from a session or task). Put this list at the top "
            "of the tick output with links, and send one PushNotification per new entry "
            "asking the owner to reply 'promote' so an owner turn can start the child sessions. "
            "Close the items whose work is done now: that needs no session."
        )
    else:
        text = (
            "ORCHESTRATOR GUARD — DO THIS FIRST, before answering the message: these open "
            "requests have no visible child session:\n"
            f"{listing}\n"
            + CHECK_UNKNOWN +
            "This is an owner turn, so start_session works. For each hidden run, background agent, item "
            "with no loop, or item that shares a session: start_session "
            "(initiation 'user_asked', context 'fresh', use_worktree false) with the request "
            "brief plus 'resume from PROGRESS.md'; archive the hidden run and delete its "
            "loop-<id> scheduled task (or stop the agent), if there is one; set the item's loop to "
            "{kind:'session', id, progress, child_of:<orchestrator session id>}; tell the owner "
            "in one line with a link. " + OWNER_WAIT_STEPS + " Only if the orchestrator itself must own "
            "an item that does not wait for the owner, set loop {kind:'orchestrator', reason}. "
            "See rules/request-loops.md."
        )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}))
    return 0


def main():
    args = sys.argv[1:]
    if "--hook" in args:
        return hook()
    ledger = LEDGER
    if "--ledger" in args:
        ledger = args[args.index("--ledger") + 1]
    problems = find_problems(ledger)
    if "--json" in args:
        print(json.dumps(problems, indent=2, ensure_ascii=False))
        return 1 if problems else 0
    if problems:
        print(format_list(problems))
        return 1
    print("OK: every open request has a visible child session")
    return 0


if __name__ == "__main__":
    sys.exit(main())
