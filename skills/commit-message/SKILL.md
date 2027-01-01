---
name: commit-message
description: Write a git commit message or pull request description from a diff or list of changes
argument-hint: paste the output of git diff
---
Write the message from the changes that are shown, and from nothing else.

- First line: what changes for the user of the code, at most 65 letters, no full stop, starting with a verb such as "Fix" or "Add".
- Then an empty line, and up to three short lines on why, if the reason isn't obvious.
- If the changes do unrelated things, suggest how to split them.
- Warn first, before anything else, if the changes contain a password, key or personal data.

For a pull request add: what to check, and how it was tested, or "Not tested yet".
