---
name: gh
description: GitHub CLI for PRs, issues, Actions CI workflows, releases, and raw GraphQL/REST queries. Use gh pr create, gh pr diff, gh run view --log-failed, gh issue list --json, or gh api --paginate --slurp.
---

# GitHub CLI (`gh`) Capabilities Reference

Non-interactive GitHub CLI for PRs, issues, Actions CI triage, releases, SLSA attestations, and authenticated REST/GraphQL API queries.

---

## 1. Execution Primitives, Better-Fit Redirects & Circuit Breakers

| Primitive / Redirect / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirect** | Searching local code or git history via GitHub hits API limits | Use `rg`, `ck`, `ast-grep`, or `git` locally; reserve `gh` for remote PRs, CI, issues, and APIs |
| **Auth & Multi-Host Pre-Flight** | Missing auth exits with code 4; stored tokens may target the wrong host | Run `gh auth status --active` (`--hostname HOST`); env precedence: `GH_TOKEN` over `GITHUB_TOKEN` (GHE Server: `GH_ENTERPRISE_TOKEN` over `GITHUB_ENTERPRISE_TOKEN`); set `GH_HOST` or `-R HOST/OWNER/REPO` |
| **Interactive TUI Hang** | Bare PR or issue creation opens an interactive prompt or editor | Always pass `--title "..." --body-file FILE` (or `--body-file -`) or `--fill`; set `GH_PROMPT_DISABLED=1` |
| **Multi-Line Body Quoting** | Inline Markdown quotes and backticks break in PowerShell and bash | Pass body text via `--body-file FILE` or stdin `--body-file -` on `gh pr create`, `gh issue create`, and `gh pr review` |
| **Pager & PowerShell Quirks** | Default pager hangs subshells; inline env prefixes are POSIX-only; unquoted curly braces break PowerShell | On PowerShell set `$env:GH_PAGER=""` and quote `'repos/{owner}/{repo}'`; on POSIX prefix `GH_PAGER="" gh ...` |
| **`--json` Field Discovery** | Guessing field names (id vs databaseId vs fullDatabaseId) causes runtime errors | Run `gh pr view --json` or `gh issue list --json` with no fields to list valid names; format with `--jq EXPR` or `--template TMPL` |
| **Paginated JSON Trap** | Paginated API output without slurp concatenates separate JSON arrays into invalid single JSON | Always pair `--paginate --slurp` (wraps pages into one JSON array for `jq`) or stream per page with `--paginate --jq EXPR` |
| **Context Log Flood** | Unbounded workflow logs exhaust context windows | Always pass `--log-failed` to `gh run view RUN_ID` to print only failed step lines |
| **Ambiguous Repo Context** | Running outside a git clone fails with no origin error | Explicitly pass `-R OWNER/REPO` (or `-R HOST/OWNER/REPO`) or set `GH_REPO` |
| **Rate Limit Circuit Breaker** | Rapid API loops trigger primary or secondary rate limits | If rate-limited, inspect quotas with `gh api rate_limit` before retrying |

---

## 2. Core PR, Issue & Release Matrix

| Resource | Operation / Subcommand | Key Flags & Parameters | Capabilities & Behavior |
| :--- | :--- | :--- | :--- |
| **Pull Requests** | `gh pr create` | `--title`, `--body-file FILE` (or `-`), `--base`, `--head`, `--draft`, `--reviewer`, `--fill` | Creates PR headlessly; `--body-file` avoids shell quoting bugs. |
| | `gh pr list` | `--state open`, `--author "@me"`, `--limit 20`, `--json FIELDS`, `--jq EXPR` | Lists and filters PRs with structured JSON output. |
| | `gh pr view PR_NUM` | `--comments`, `--json number,title,reviewDecision`, `--jq`, `--template` | Displays PR metadata, review state, and comments. |
| | `gh pr diff PR_NUM` | `--name-only`, `--patch`, `--exclude GLOB` | Returns unified git diff or changed file list without checkout. |
| | `gh pr checks PR_NUM` | `--watch`, `--required`, `--fail-fast`, `--json name,bucket,state` | Checks CI outcomes per commit (exit code 8 if checks pending). |
| | `gh pr checkout PR_NUM` | `--recurse-submodules`, `--worktree PATH` | Checks out PR branch locally or into an isolated worktree. |
| | `gh pr review PR_NUM` | `--approve`, `--request-changes`, `--body-file FILE` | Submits PR code review verdict non-interactively. |
| | `gh pr merge PR_NUM` | `--squash`, `--auto`, `--delete-branch` | Merges PR immediately or once required checks pass. |
| **Issues** | `gh issue list` | `--label "bug"`, `--assignee "@me"`, `--limit 10`, `--json FIELDS` | Searches and filters repository issues. |
| | `gh issue create` | `--title "..."`, `--body-file FILE`, `--label "bug"` | Creates issues headlessly (supports `--body-file -` stdin). |
| | `gh issue close ISSUE_NUM` | `--reason "completed"`, `--reason "not planned"`, `--comment "..."` | Closes issue with resolution status. |
| **Releases** | `gh release list`, `download TAG` | `--limit 5`; `--pattern "*.tar.gz" --dir ./dist` | Lists releases or downloads matching assets headlessly. |

---

## 3. Auth, Actions CI, Security & Raw API Matrix

| Resource | Operation / Subcommand | Key Flags & Parameters | Capabilities & Behavior |
| :--- | :--- | :--- | :--- |
| **Auth & Hosts** | `gh auth status` | `--active`, `--hostname HOST`, `--json hosts` | Verifies active accounts, token scopes, and GHE hosts. |
| **CI Actions** | `gh run list` | `--workflow ci.yml`, `--branch main`, `--status failure`, `--json databaseId` | Lists workflow runs with status and database IDs. |
| | `gh run view RUN_ID` | `--log-failed`, `--job JOB_ID`, `--exit-status` | Inspects failed step logs or specific job output. |
| | `gh run rerun RUN_ID` | `--failed`, `--job JOB_ID` | Reruns failed jobs (get `JOB_ID` via `--json jobs`). |
| | `gh run watch RUN_ID` | `--exit-status`, `--compact` | Streams live CI status until completion. |
| **Security & Attest** | `gh attestation verify FILE` | `--owner ORG`, `--repo OWNER/REPO`, `--format json` | Cryptographic SLSA artifact provenance verification. |
| | `gh ruleset list`, `view ID` | `--parents`, `--org ORG` | Inspects repository or org branch protection rulesets. |
| **Search & Cache** | `gh search code "QUERY"` | `--language ts --limit 10`, `--repo OWNER/REPO` | Searches remote GitHub code (use `rg` or `ck` locally). |
| | `gh cache list`, `delete KEY` | `--key PREFIX`, `--all --succeed-on-no-caches` | Lists or deletes GitHub Actions build caches. |
| **Raw API** | `gh api ENDPOINT` | `-X POST`, `-f k=v`, `-F k=v`, `--paginate --slurp`, `--jq`, `--hostname HOST` | Authenticated REST calls (`-f` string, `-F` typed/file). |
| | `gh api graphql` | `-f query='...'`, `-F var=val`, `--paginate --slurp`, `--jq` | Authenticated GraphQL queries with typed variables. |

---

## 4. High-Leverage Composite Examples

```powershell
# PowerShell: disable pager, verify auth, paginate safely with --slurp, and create a draft PR via stdin
$env:GH_PAGER = ""; $env:GH_PROMPT_DISABLED = "1"
gh auth status --active
gh api --paginate --slurp 'repos/{owner}/{repo}/releases' | jq 'add | length'
@("Summary of fix.", "", "- Verified unit tests") | gh pr create --title "Fix auth retry" --base main --draft --body-file -
```

```bash
# POSIX: Stage 1 — Inspect latest failed CI workflow log (discover fields first with gh run list --json)
FAILED_RUN=$(GH_PAGER="" gh run list --status failure --limit 1 --json databaseId --jq '.[0].databaseId')
GH_PAGER="" gh run view "$FAILED_RUN" --log-failed | head -n 50

# Stage 2 — Non-interactive PR check & review with structured decision verification
GH_PAGER="" gh pr checks 142 --required
GH_PAGER="" gh pr review 142 --approve --body-file review.md
GH_PAGER="" gh pr view 142 --json number,reviewDecision --jq '{number, reviewDecision}'

# Stage 3 — Bounded GraphQL query for open PR draft status
GH_PAGER="" gh api graphql -F owner='example-org' -F repo='service' -f query='
  query($owner: String!, $repo: String!) {
    repository(owner: $owner, name: $repo) {
      pullRequests(first: 5, states: OPEN) { nodes { number title isDraft } }
    }
  }' --jq '.data.repository.pullRequests.nodes[]'
```
