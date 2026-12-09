# Each new request gets its own loop

A new request in a watched channel gets three things **on the tick that first reads it**, before any other work:

1. **Reaction:** add `hourglass_flowing_sand` to the original message (`rules/slack-status-reactions.md`).
2. **Ledger:** add an item with the request ID (for example `SAMI-069`), the channel, the thread `ts`, the ask, and a `loop` field.
3. **Loop:** start a detached loop that owns the request until it is done. Record it in the item's `loop` field: `{kind, id, progress}`.

The owner gave standing approval for these loops. Do not ask first, and do not show a card.

**Why:** on 11 Nov the ticks read new requests and added the reaction (and once, not even that), but no loop started, so nothing happened. Ticks are automated turns, and the app refuses `start_session` on them. Loops started only when the owner typed the request in chat.

## How to start the loop

1. Call `start_session` with `initiation: "user_asked"`, `context: "fresh"`, a full brief (below) and a `background`.
   - **Pick the start folder by the repos that the task changes.**
     - **One repo, with a checkout at `/Volumes/HD/Developer/<repo>`:** pass `cwd: "/Volumes/HD/Developer/<repo>"` and `use_worktree: true`. The app makes the worktree, shows its branch and PR in the sidebar, and removes it when the session is archived. The app cuts the worktree from the checkout's current commit, which can be an old branch. So the brief says: "before the first edit, run `git fetch origin` and `git switch -C <user>/<area>-<what-changes> origin/<default branch>` in your worktree".
     - **More than one repo, or no checkout of the repo:** pass `cwd: "/Volumes/HD/Developer"` and `use_worktree: false`. That folder is not a Git repository, so the app cannot make a worktree there; with `true` it only warns the owner that both sessions work on the same files. The loop makes its own worktrees under `/Volumes/HD/Developer/worktrees/` (see "The brief").
     - Never switch the branch of a checkout at `/Volumes/HD/Developer/<repo>`, and never edit files in it: it is the owner's checkout.
   - A loop that starts a session of its own follows the same rule. The brief says: "do not edit files in another session's worktree".
2. If the app refuses it (an automated turn, Remote Control, or an untrusted repository), start the session through a one-time scheduled task. The app starts every scheduled-task run as a new session, also when a tick asks for it:
   - Call `create_scheduled_task` with `taskId: "loop-<request-id>"` (lower case), `fireAt` set to 1 minute from now (ISO 8601 with the local offset), a `description`, and a `prompt` that is the full brief plus the background. The run starts fresh, so the prompt must stand alone.
   - Record `kind: "scheduled_task"` and the task ID in the item's `loop` field.
   - On the next tick, call `list_task_runs` for that task, take the run's session ID, and record it as `kind: "session"` with `hidden: true`. If no run started, call `run_scheduled_task` once.
   - **A scheduled-task run is hidden.** The sidebar shows it only under its task, not as its own row. The app also refuses to pin it, group it or link it to this session, so `list_sessions` with `linked: true` does not list it. Check it with `get_session` by its ID.
   - **Promote it on the next owner turn.** On the first turn that has a message from the owner (a chat message, or a message that arrives during a tick), the app accepts `start_session`. For each open item with `hidden: true`:
     1. Start a new session with `start_session` (`initiation: "user_asked"`, `context: "fresh"`) and the same brief, plus the line "resume from `PROGRESS.md`" and the ID of the hidden run.
     2. Archive the hidden run with `archive_session`, and delete the `loop-<request-id>` scheduled task if it still exists.
     3. Record the new session in the item's `loop` field, without `hidden`.
     4. Tell the owner in one line, with a link to the new session.
   - Until then, list each hidden loop at the top of every tick output, with a link to its session (`[title](#local_<id>)`) and the line "hidden: under the scheduled task `loop-<request-id>`".
3. If the scheduled task also fails, start a background `Agent` with the same brief and `run_in_background: true`. Record `kind: "agent"` and the agent ID. A background agent is the last resort: the owner cannot open, steer or review it as a session.
4. If all of these fail, put the item at the top of the tick output with the reason. Repeat it every tick until a loop runs.

## The brief

- The request ID, the channel and thread `ts`, and the ask in the requester's own words.
- The worktree: the app worktree (one-repo task), or a worktree under `/Volumes/HD/Developer/worktrees/<request-id>-<topic>` that the loop creates with `git worktree add` (other tasks). The progress file is always `/Volumes/HD/Developer/worktrees/<request-id>-PROGRESS.md`, outside every repo: the app removes its worktree on archive, and a file in the repo can be committed by mistake. The loop updates the file after each step, so a new loop can resume from it, and names in it every worktree and scratch folder it creates (the cleanup reads these paths).
- What done looks like, and what needs the owner's yes first: a production deploy or release, a post in the owner's name that is not a completion reply, and a review that the owner must sign.
- Report to the orchestrator session with `SendMessage`. The loop does not post to Slack; the orchestrator replies in the thread.
- The global rules: never push to main or master, never force-push, write in Simplified Technical English.
- Codex review before every push (`rules/codex-review.md`): commit, run `/Volumes/HD/Developer/aichestrator/scripts/codex/codex_gate.py review --dir <worktree>`, fix real findings, then push and write the result in the PR body. A hook blocks the push without it; when the Codex usage is gone, the script opens a 3-hour skip window.

## Each tick

- For every open item with a `loop`, check that the loop still runs. A `session` loop: `list_sessions` with `linked: true`, or `get_session` by ID for a `hidden: true` loop. An `agent` loop: its task status.
- A `hidden: true` loop: promote it on the first owner turn (see "Promote it on the next owner turn" above). Until then, list it at the top of the tick output.
- Run `scripts/loops/hidden-loops.py` on every tick. It lists each open item without a visible child session: a hidden scheduled-task run, a background agent, no loop at all (status `open`, `new` or `in_progress`), a loop session that is archived or deleted, and each item that waits for the owner without a live session (see "Items that wait for the owner"). It exits 1 when the list is not empty. Put the list at the top of the tick output, and send a `PushNotification` for each new entry that asks the owner to reply "promote", so an owner turn comes soon.
  - The script reads the session state from the app's local session store, because a script cannot call the app's session tools. When it cannot tell (no store, or an id that the store does not list), its line says "check with get_session" and its last line lists those ids. Check each of them with `get_session` on the same tick. An id that `get_session` does not find is a session that is gone.
  - A loop session that is archived or gone: when its work is done, close the item (completion reply first). Otherwise start a new session with the brief and the line "resume from `PROGRESS.md`".
- An item that the orchestrator owns on purpose (for example a thread it only relays) gets `loop: {kind: "orchestrator", reason}`. The script then skips it, unless the item waits for the owner. Do not use this for work that a session can do.

## Items that wait for the owner

**Why:** on 2026-12-07 the owner asked "what waits for me" and got about 15 items. Most were stale: their PRs had merged or closed in November. Several had no session, no id, or a session that was archived or gone, although `hidden-loops.py` said "OK". A loop of kind `orchestrator` was accepted for an item that waited for the owner. The owner cannot act on an ask that has no session to open.

An item waits for the owner when its status is `waiting_owner` or `needs_<owner name>`, or when its `blocked_on` or `waiting_on` names the owner (the word "owner", and `owner.names` and `owner.github` in `config/watch.json`). "Answers to the owner's questions" does not count: that item waits for someone else.

Each such item has:

1. An `id`.
2. A `loop` of kind `session` with a session id that is live: not hidden, not archived, not deleted. A loop of kind `orchestrator` is not enough.
3. In that session, the details and the **exact step for the owner**: what to decide or do, where (a link), and what happens after. The session's last report starts with that step.

When the tick sets an item to wait for the owner, it makes sure the session exists. On a tick, the app refuses `start_session`: use the scheduled-task path above, and promote the run on the next owner turn. Before you start a session, check the live state of the linked PR, card or thread: when the work is already done, close the item instead.

### Answering "what waits for me"

Before the answer, run `scripts/loops/hidden-loops.py` and fix each line it prints for an item that waits for the owner. Then, for each item that waits for the owner, check its live state on this turn (the PR with `gh`, the card, the thread with `conversations_replies`, the session with `get_session`). Close the items whose work is done. List only what is left, one line per item:

- The id, and the session link: `[title](#local_<id>)`.
- The live state checked on this turn, with the time or link of the check.
- The exact action for the owner, in one sentence.

An item without a session link is a defect: start the session first, then answer. Do not list an item from the ledger text alone.

## Weekly staleness check

**Why:** open items stayed `waiting_owner` for weeks after their PRs merged or closed, because the tick only read new activity.

- On every tick, run `scripts/loops/stale-items.py --due`. It prints "NOT DUE" when the last completed check is less than 7 days old. It keeps that time in `state/stale-check.json`.
- When every listed item is closed or has its next step, run `scripts/loops/stale-items.py --mark-done`. Until then, `--due` prints the list again on the next tick, so an interrupted tick loses nothing.
- It lists each open item that is older than 7 days, or has no date, in three groups:
  - **Close candidates:** every linked PR is merged or closed, or the card is archived or in a done list. Check the item. Post the completion reply when one is due (`rules/open-requests.md`), close the item, then archive its session and remove its worktrees ("When the item is done").
  - **Still open:** some linked work is open. Keep the item.
  - **No deciding link:** no link, or a link that the script could not read. Read the thread or card that the line names, then close the item or write its next step.
- A reference that the script cannot resolve (a short repo name, a card without access) shows its error on the line. Fix the reference in the ledger item, so the next check can read it.
- Report the result in the tick output: the items closed and the items kept, one line each.

## The guard on owner turns

**Why:** for weeks, requests got the ⏳ reaction and a hidden scheduled-task run, but no owner turn promoted the run. The rule above existed, but nothing enforced it, so the owner saw no session for the request.

A `UserPromptSubmit` hook in `~/.claude/settings.json` runs `scripts/loops/hidden-loops.py --hook` on every prompt. It acts only when the session folder is this repo. When the list is not empty:

- On an owner turn (a prompt that does not start with "Orchestrator tick:"), it injects "ORCHESTRATOR GUARD — DO THIS FIRST" with the list. Promote every item before you answer the message: `start_session`, archive the hidden run, delete its task (or stop the agent), and record `{kind: "session", id, progress, child_of}`. For an item that waits for the owner or has a dead loop session, first check whether its work is done; close it when it is, else start its session ("Items that wait for the owner").
- On a tick, it injects the list and the reminder to show it at the top and to send the push notification.
- **One session per request.** Do not route a new request, or a follow-up that got its own ⏳, into the session of another request. That session has another request's name, so the owner sees the ⏳ and no session for it (2026-11-23, SAMI-082 follow-up sent into the SAMI-167 session). The guard lists two open items with the same session id. Start a session named for the new request and move the shared PR to it. Only when one request is part of another on purpose (the same PR, a sub-task of a larger task) set `loop.folded_into` to the other request's id.
- A loop that stopped before the item is done: start a new loop with the same brief and the line "resume from `PROGRESS.md`".
- Relay each loop report: completion replies go to the thread at once; asks for the owner go to the top of the tick output.

## When the item is done: close the loop and reclaim disk space

On each tick, after the completion reply is posted and the item is closed, clean up its loop. The owner gave standing approval for this.

1. **Stop and archive the loop.** A `session` loop: when `list_sessions` with `linked: true` shows it idle or done, call `archive_session`. A session that still works or waits for the owner stays. A `scheduled_task` loop: call `delete_scheduled_task` for `loop-<request-id>`. An `agent` loop: nothing to do once it has finished.
2. **Remove its worktrees.** Run, from this repo:

   ```bash
   python3 scripts/loops/cleanup-worktrees.py --allow-local-head --include-plain \
     --from-progress <PROGRESS.md of each closed item> \
     --protect <PROGRESS.md of each open item>
   ```

   First without `--apply` (dry run), then with `--apply`. The script removes only folders directly under `/Volumes/HD/Developer/worktrees` that have no uncommitted change to a tracked file. It never touches a path that an open item's notes name. It copies each `PROGRESS.md` and the review notes next to it into `state/archive/`, deletes the logs next to it, and deletes the Xcode DerivedData of each removed worktree.
   A notes path that does not exist gets a `WARN` line and is skipped. With `--apply`, an unreadable `--protect` path stops the run (`REFUSED`): fix or drop that path in the ledger item, then run again.
3. **Report it in one line** in the tick output: the folders removed, the space reclaimed, and each `KEEP` line with its reason. A `KEEP` for uncommitted changes needs the owner's look; leave it.

So that step 2 finds every folder, each brief tells the loop to name, in its `PROGRESS.md`, every worktree and scratch folder it creates under the worktrees root.
