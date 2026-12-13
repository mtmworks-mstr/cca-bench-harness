---
name: "yeet"
description: "Use only when the user explicitly asks to stage, commit, push, and open a GitHub pull request in one flow using the GitHub CLI (`gh`)."
---

## Prerequisites

- Require GitHub CLI `gh`. Check `gh --version`. If missing, ask the user to install `gh` and stop.
- Require authenticated `gh` session. Run `gh auth status`. If not authenticated, ask the user to run `gh auth login` (and re-run `gh auth status`) before continuing.

## Naming conventions

- Branch: `{branch-name}` when starting from main/master/default.
- Commit: subject `{subject}` plus optional body `{body}`; see "Commit Message".
- PR title: `<type>(<scope>): <subject>` summarizing the full diff; see "PR Title".

## PR template discovery

Before creating the PR, resolve the repository root and look for the active GitHub PR template from there:

```shell
repo_root="$(git rev-parse --show-toplevel)"
```

Template candidates, in order:

- `.github/pull_request_template.md`
- `.github/PULL_REQUEST_TEMPLATE.md`
- One `*.md` file under `.github/pull_request_template/`
- One `*.md` file under `.github/PULL_REQUEST_TEMPLATE/`

Use paths as emitted from the repository root, such as `.github/pull_request_template.md`, not `./.github/pull_request_template.md`.

If exactly one template is found, read it before composing the final PR body and pass it to `gh pr create` with `--template "$template"`.

If multiple template files are found, stop before PR creation and ask which template to use. If no template exists, use the fallback body shape in this skill.

## Workflow

- If on main/master/default, create a branch: `git checkout -b "{branch-name}"`
- Otherwise stay on the current branch.
- Write the commit message (see "Commit Message") to a UTF-8 (no BOM) file in a temporary directory outside the repository, using a file-write method that guarantees the encoding. PowerShell 5.1 `Set-Content` writes ANSI and `>` may add a BOM, which garbles Japanese.
- Before staging, compare the contents of the working tree and staged changes with the requested scope. Stage only in-scope paths explicitly. If a file mixes in-scope and out-of-scope edits, stop and ask rather than splitting it; do not use interactive staging such as `git add -p`. List files already staged (`git diff --cached --name-only`) and, except memory files (handled in the next item), compare each with the records of [confirmed versions](../../../.repository-docs/conventions.md#確認済みの版の固定) (blob ID and result in the chat reply or session summary). If a staged file is out of scope, has a recorded result of "findings pending", differs from its recorded blob ID, or has no record, report it and ask the user before committing; do not unstage it or stage over it on your own.
- If the changes include memory files (`.repository-state/memory/`), unstage them before the main commit (commit rule in [repository-memory](../repository-memory/SKILL.md)). Before that, ask whether the memory commit should be included in the push and PR; if not, leave the memory files uncommitted.
- After staging, inspect the complete `git diff --cached` against the requested scope, including mixed edits within files. If any other out-of-scope changes are staged, stop and ask without unstaging them. Do not commit mixed or out-of-scope changes.
- Commit from the file: `git commit -F "$msg_file"`. Delete the file afterward (also on failure) and confirm with `git status -sb` that it was not staged.
- If memory files were unstaged and are to be included, stage only them and make a separate memory-only commit right after the main commit, again passing the message from a UTF-8 file and deleting it afterward.
- Run checks if not already. If checks fail due to missing deps/tools, install dependencies and rerun once.
- Before push or PR creation or update, compare all branch commits and the net diff against the intended base with the requested scope. If any are out of scope, stop and ask before publication.
- Push with tracking: `git push -u origin $(git branch --show-current)`
- If git push fails due to workflow auth errors, pull from master and retry the push.
- Discover and read the repository PR template, if any.
- Check whether the current branch already has a PR: `gh pr view "$(git branch --show-current)" --json number,isDraft,url`
- If a PR already exists, update that PR in place. Do not create another PR, and do not change whether the existing PR is draft or ready for review.
- If no PR exists, open a new draft PR:
  - With one template: `GH_PROMPT_DISABLED=1 GIT_TERMINAL_PROMPT=0 gh pr create --draft --fill --template "$template" --head "$(git branch --show-current)"`
  - Without a template: `GH_PROMPT_DISABLED=1 GIT_TERMINAL_PROMPT=0 gh pr create --draft --fill --head "$(git branch --show-current)"`
- Immediately after creating a new PR, rewrite its title and body from the net diff of the whole branch. `--fill` reuses the commit body for a single-commit branch, so never leave that copy (including attribution lines) as the PR body. Do the same when updating an existing PR.
- Write the PR description to a temp file outside the repository with real newlines and pass it via `--body-file` or `gh pr edit --body-file` to avoid `\n`-escaped markdown.

## Determining the PR

When updating a PR created earlier in the flow, infer the PR from the current branch when possible:

```shell
git branch --show-current
gh pr view "$(git branch --show-current)" --json number --jq '.number'
```

If this finds an existing PR, preserve its current review state. Never convert an existing ready-for-review PR back to draft as part of `yeet`; only new PRs created by this flow should start as draft.

## Commit Message

Subject: `<type>[optional scope][optional !]: <description>`. The type is required; an optional scope is a noun describing the affected area, enclosed in parentheses. Place an optional `!` immediately before `:`, and follow `:` with a space. Write the description in plain Japanese prose, about 35 full-width characters at most, excluding the prefix.

- Use `feat` for a new feature in an application or library, `fix` for a bug fix, and an appropriate type such as `docs` for other changes.
- Mark breaking changes with `!` immediately before `:` or a `BREAKING CHANGE: <description>` footer. When using `!`, explain the breaking change in the subject description.

Body (optional, separated from the subject by a blank line): plain prose in Japanese.

- State _why_ first, then _what_ only when the diff does not make it obvious.
- Break lines at natural phrase boundaries. Bullets and plain-text sub-headings are fine; do not use Markdown `##` headings, and do not start a line with `#` (git strips it).
- Add verification only with behavioral evidence (a reproduced bug, a before/after check), in one or two lines. Never list generic test or lint runs.
- Do not mention attempts that were undone, and do not use absolute local paths.
- A subject alone is enough for trivial changes: typo fixes, one-line edits, regenerated artifacts.

Attribution: if the agent environment or session instructions require an attribution line such as `Co-Authored-By: ...`, put it at the very end after a blank line, exactly as given. Add nothing otherwise.

The commit body is not the PR body. Write the PR body separately from the net diff of the whole branch.

## PR Title

Format: `<type>(<scope>): <subject>`

`<scope>` is optional. A scope consist of a noun describing a section of the codebase (component, service or subsytem).

### Example

```
feat: add hat wobble
^--^  ^------------^
|     |
|     +-> Summary in present tense.
|
+-------> Type: chore, docs, feat, fix, refactor, style, or test.
```

More Examples:

- `feat`: (new feature for the user, not a new feature for build script)
- `fix`: (bug fix for the user, not a fix to a build script)
- `docs`: (changes to the documentation)
- `style`: (formatting, missing semi colons, etc; no production code change)
- `refactor`: (refactoring production code, eg. renaming a variable)
- `test`: (adding missing tests, refactoring tests; no production code change)
- `chore`: (updating grunt tasks etc; no production code change)


## PR Body Contents

When invoked, use `gh` to edit the pull request body and title to reflect the contents of the specified PR. Make sure to check the existing pull request body to see if there is key information that should be preserved. For example, NEVER remove an image in the existing pull request body, as the author may have no way to recover it if you remove it.

When a repository PR template exists, adapt the final PR body to that template. Preserve meaningful headings, required checklists, and repo-specific prompts, but replace placeholder text with net-diff-specific content or `N/A` where the template asks for it. Do not discard template sections just because the fallback shape below is shorter.

It is critically important to explain _why_ the change is being made. If the current conversation in which this skill is invoked has discussed the motivation, be sure to capture this in the pull request body.

The body should also explain _what_ changed, but this should appear after the _why_.

Limit discussion to the _net change_ of the commit. It is generally frowned upon to discuss changes that were attempted but later undone in the course of the development of the pull request. When rewriting the pull request body, you may need to eliminate details such as these when they are no longer appropriate / of interest to future readers.

Avoid references to absolute paths on my local disk. When talking about a path that is within the repository, simply use the repo-relative path.

Default to omitting `Verification`. Add it only when you have behavioral evidence worth preserving for reviewers: a reproduced bug, a before/after check, a targeted test that exercises the changed behavior, or a manual scenario with input and observed outcome. Do not use it for generic commands or automation results such as package tests, type checks, linters, formatters, pre-commit/pre-push hooks, or CI status.

If the repository template requires a validation or verification section, keep that section and avoid generic filler: include meaningful commands/results, a targeted manual scenario, or `Not run` with a reason.

Use professional Markdown:

- Put code, paths, commands, flags, and identifiers in backticks.
- Use fenced code blocks for shell transcripts or multi-line examples.
- Use GitHub permalinks when citing existing code relevant to the change.
- Reference relevant issues or related PRs, but do not reference the PR in its own body.

### Suggested PR Body Shape

Use this as a fallback when the repository does not have a PR template:

```markdown
## Why

Describe the user-facing or maintainer-facing problem, including cause and effect where useful.

## What Changed

Describe the net implementation change in concise prose.
```
