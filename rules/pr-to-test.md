# PR "To Test" sections

Owner rule (2026-12-10): a "To Test" section that lists steps nobody did lies to the reviewer. Apply it to every PR an agent opens, reviews or briefs.

1. `## To Test` lists the exact steps that were really done on a device, so a reviewer can repeat them. Never list local CI runs (test suites, lint, compile checks): CI shows those.
2. Use the house style of the app repo:
   - `### RC Setup` with one `<details><summary>config_key</summary>` block per remote config key, with the full JSON.
   - Numbered test cases (`### T. C. 1.`) with plain steps: the build to install, onboarding, deep links, and so on.
   - Each expected result as an unticked `- [ ]` box under its step. The reviewer ticks the boxes; agents never tick them.
3. Name any temporary setup plainly: QA branch, tester build, tunnel, host map.
4. If a behavior was not tested on a device, write one line: "Not tested on a device: ...".
5. Link an existing case in the team's test-cases repository when one applies. Do not open a new test-cases PR unless the case is special.

Child-session briefs that open or update PRs must include this rule.
