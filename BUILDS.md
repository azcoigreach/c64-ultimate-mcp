# Build history

The project baseline is **0.1**. Each completed GitHub milestone advances the minor version once. Starting a feature or opening a PR changes only the build number. The build number is the GitHub PR number.

Completed milestone IDs: none

| Build | Pull request | Changes |
| --- | --- | --- |
| 0.1.19 | [#19](https://github.com/azcoigreach/c64-ultimate-mcp/pull/19) | REU detection, reads, verified writes, hardware comparison, scratch diagnostics and offline memory inspector |

## Development

1. Create a `feature/<name>` branch from the latest `dev`. Open a pull request against `dev`.
2. Run `python3 scripts/stamp_build.py 19` with your actual PR number. The script uses the GitHub CLI to fetch closed milestones and records their IDs above. It updates the package, server and inspector together. Add a history row and prefix the PR title with that build.
3. Run `python3 scripts/stamp_build.py 19 --check` and the test suite before merging. If another milestone closed during development, refresh the stamp, PR title and history row. Keep the same PR number for every commit on that PR.
4. Close a milestone when its work is complete. The next stamp counts that milestone once. Reopening and closing it again leaves the count unchanged. A failed lookup stops the script. Use `--offline` for a local check against the recorded IDs.

PR #19 is **0.1.19** while Phase 1 is open, even though it includes early Phase 2 work. After Phase 1 closes, builds use **0.2** plus the PR number. After Phase 2 closes they use **0.3**, and so on.

The MCP initialization response and startup log identify the build. The connected device's REST API has its own version, returned by `get_version`.

## Releases

Promote selected work from `dev` to `main` when a release is requested. Minor versions may be skipped. Tag a release with only `major.minor`, for example `0.2`. Keep the full build number in the code for traceability. Closing a milestone, stamping a build and merging into `dev` never publish a release or tag.
