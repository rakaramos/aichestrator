# Weekly summary of delivered work

Each week the owner tells the team what was done since the last meeting. The orchestrator keeps a log of the delivered work and writes a very short summary on the summary day.

**Why:** on 2026-12-09 the owner asked for it. The weekly meeting is on Thursday. The summary must use the owner's solution skills (the "Solution skills" tables in the owner's global `CLAUDE.md`, for example Reliability, Security, Reviewing AI Code, Authenticity).

## The settings

`config/watch.json` holds `weekly_summary`:

- `weekday`: the summary day, for example `"thursday"`.
- `utc_offset_hours`: the owner's time zone, for example `-3`.
- `from_hour`: the first local hour at which the summary is due.

## Log each delivered piece of work

Add one entry when work is **delivered**, not when it starts. Delivered means that evidence exists:

- A PR of the owner merged, or a stacked part of it merged.
- A review that the orchestrator or a loop posted as the owner (approve or request changes).
- A device test or a check with a result that was posted.
- A report, an investigation or a decision note that was sent to the requester.
- A fix to the orchestrator itself (rules, scripts) that merged.

Add the entry on the tick that closes the ledger item, or that sees the merge, or that gets the session's final report:

```
scripts/loops/weekly-log.py add --id <ledger id or repo#PR> --date <YYYY-MM-DD> \
  --text "<what was done, 3 to 10 words>" --skills "<Skill>,<Skill>" --link <URL>
```

- `--text`: what was done, in plain words. No details, no SHAs, no test counts.
- `--skills`: 1 to 3 names from the owner's skill tables, spelled as there.
- `--id`: the ledger id or `repo#PR`. An entry with the same id is replaced, so a second add does no harm.
- Do not log work that only waits (a review request sent, a PR opened, a question asked).
- An honest result counts too: a test that failed and was reported, or a PR that a reviewer closed.

## Write the summary on the summary day

Run `scripts/loops/weekly-log.py due` on every tick. When it prints `DUE <since> <until>`:

1. Run `scripts/loops/weekly-log.py list`. Check the list against the ledger items closed since `<since>`, and add any delivered work that is missing.
2. Write the summary. Keep it very short:
   - 5 to 10 bullets. Group similar work in one bullet (for example "Reviewed 12 PRs: …").
   - Each bullet: what was done, in a few words, then the skills in brackets.
   - No details, no links, no SHAs, no names of the people who asked.
   - Last line: `Skills:` and the skills used this week, most used first.
3. Save it as `state/weekly/<until>.md`.
4. Show it to the owner in the tick output, and send a `PushNotification` that it is ready.
5. Run `scripts/loops/weekly-log.py mark-sent`.

The summary is for the owner to share. Never post it in Slack or anywhere else.

## Example

```
Weekly summary, 3–10 Dec
- Reviewed and merged the release-train PRs after device tests [Reviewing AI Code, Reliability]
- Reviewed 14 dependency and pipeline PRs across the apps [Reviewing AI Code, Security]
- Ran production smoke tests on two phones [Reliability, Authenticity]
- Investigated a store rejection and wrote a fix plan [Prod Debugging, Product Sense]
- Added a guard for requests without a live session [Harness Engineering, Observability]
Skills: Reviewing AI Code, Reliability, Security, Prod Debugging, Harness Engineering
```
