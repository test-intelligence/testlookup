# How launch content is reviewed

[Launch content](README.md)

Every page, post and guide in this folder is checked against the code before it is merged. This page says how, and what record the check leaves. It adds two rules (8 and 9) to the seven in the [README](README.md#rules-for-everything-in-this-folder).

## Who reviews

A reviewer who did not write the piece. The reviewer gets the text and the repository, not the writer's notes or conclusions.

## What the reviewer does

1. **Lists the claims.** Every sentence that states what the product does, a number, a default, a role, a setting name, a limit or a status code is one claim. Words such as "only", "every", "never" and "always" make a claim of their own.
2. **Opens the code for each claim.** A claim is confirmed by a path and line in the repository at the commit the piece describes. Another page of documentation is not evidence.
3. **Reads around the edit.** A corrected sentence can leave the old fact two lines further down, in a table, in a caption or in the alternative text of a picture.
4. **Searches for the same fact elsewhere.** A fact corrected on one page is searched for in the rest of this folder, the user guide and the in-app guide.
5. **Checks the lists of what not to say.** Nothing in the [claims checklist](inventory/README.md#claims-checklist) or in "What we do not say" in the [messaging guide](marketing/messaging.md) is said.

## The review record

The record is a table kept in the pull request. One row for each claim:

| Column | Contents |
|---|---|
| Where | File and line of the sentence |
| Claim | The claim in a few words |
| Verdict | **Confirmed**, **Wrong**, **Partly** or **Could not verify** |
| Evidence | Path and line in the code, with a short quote |

A piece is merged when no row reads **Wrong** or **Partly**. A row that reads **Could not verify** is either removed from the piece or stated in the piece as not verified.

## Rule 8: say how the piece was checked

Each piece states one of these at its top, or in its row of the folder's README:

| Label | Meaning |
|---|---|
| **Walked on a running instance** | The steps were done on an instance of the named commit, and the screenshots come from it |
| **Checked in code only** | The behaviour was read in the code and not seen running. This is usual for steps that need a language model, Jira or another outside service the test instance does not have |
| **Not tested** | A cloud provider or an integration was not run at all. The piece says so where the reader will see it |

A deployment guide may say "tested on" a cloud only after a real install on that cloud.

## Rule 9: name the version

Each piece names the release it describes. It is checked against the tagged commit of that release, not against a moving `main`. When a later release changes a fact, the piece is corrected and its version line with it.

## When a page and the code disagree

The page is wrong. Correct the page, add the fact to the claims checklist if readers are likely to assume the opposite, and record the correction in `CHANGELOG.md`.
