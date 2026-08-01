# Repository rulesets

`protect-main.json` is the reviewed, importable definition for DoseHearth's default-branch ruleset.

It protects the default branch by:

- blocking branch deletion and force pushes;
- requiring changes to arrive through a pull request;
- requiring every review conversation to be resolved;
- requiring the branch to be current with the default branch;
- requiring the unique `CI required` status check; and
- allowing `Varun-SV` to bypass rules only from a pull request for emergency recovery.

Zero approving reviews are required while the repository has one maintainer. Increase the review count when another regular maintainer is available; a pull-request author cannot approve their own change.

## Import

Import this file only after the `CI required` job has completed successfully at least once:

1. Open **Settings → Rules → Rulesets**.
2. Select **New ruleset → Import a ruleset**.
3. Upload `protect-main.json` and verify that the bypass actor resolves to `Varun-SV`.
4. Confirm the target is the default branch and enforcement is active.
5. Save the ruleset, then verify the effective rules for `main`.

Keeping this JSON in the repository documents the intended settings; it does not activate the ruleset by itself.
