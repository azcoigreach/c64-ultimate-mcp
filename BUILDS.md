# Build history

The project baseline is **0.1**. Each completed GitHub milestone advances the minor version once. Starting a feature or opening a PR changes only the build number. The build number is the GitHub PR number.

Completed milestone IDs: 1, 2, 3, 4

| Build | Pull request | Changes |
| --- | --- | --- |
| 0.5.37 | [#37](https://github.com/azcoigreach/c64-ultimate-mcp/pull/37) | Reconcile helper commands on shutdown and reserve exclusive assembly trace access. |
| 0.5.36 | [#36](https://github.com/azcoigreach/c64-ultimate-mcp/pull/36) | Guard helper staging and require speed restoration after interrupted register writes. |
| 0.5.35 | [#35](https://github.com/azcoigreach/c64-ultimate-mcp/pull/35) | Protect pending checkpoint actions and all REU staging and readback paths. |
| 0.5.34 | [#34](https://github.com/azcoigreach/c64-ultimate-mcp/pull/34) | Stop inactive watch reads before DMA dispatch and validate source-specific image paths for release #33. |
| 0.5.32 | [#32](https://github.com/azcoigreach/c64-ultimate-mcp/pull/32) | [Phase 4](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/4) completed. Verify installed tools and PAK fault diagnosis in Chrome. |
| 0.4.31 | [#31](https://github.com/azcoigreach/c64-ultimate-mcp/pull/31) | Station 64 multi-bank transfer fixture, source diagnosis and complete image checks in VICE. |
| 0.4.30 | [#30](https://github.com/azcoigreach/c64-ultimate-mcp/pull/30) | Opt-in Turbo settings and device-timed CPU, FETCH and COMPARE benchmarks. |
| 0.4.29 | [#29](https://github.com/azcoigreach/c64-ultimate-mcp/pull/29) | ld65 symbols, inspector source locations and cooperative assembly checkpoints |
| 0.4.28 | [#28](https://github.com/azcoigreach/c64-ultimate-mcp/pull/28) | [Phase 3](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/3) completed. Verify installed tools, browser replay and hardware cleanup. |
| 0.3.27 | [#27](https://github.com/azcoigreach/c64-ultimate-mcp/pull/27) | Bounded REU watches, timestamped changes, gaps and inspector controls |
| 0.3.26 | [#26](https://github.com/azcoigreach/c64-ultimate-mcp/pull/26) | Repeatable REU captures, protected baselines and bank-aware differences |
| 0.3.25 | [#25](https://github.com/azcoigreach/c64-ultimate-mcp/pull/25) | DMA history, 6502 ring buffer, trace export and inspector replay |
| 0.3.24 | [#24](https://github.com/azcoigreach/c64-ultimate-mcp/pull/24) | [Phase 2](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/2) completed. Verify packaged viewer, browser checksums, bookmark persistence and cross-bank export. |
| 0.2.23 | [#23](https://github.com/azcoigreach/c64-ultimate-mcp/pull/23) | Region metadata, hex and ASCII search, bookmarks, raw export and sprite previews |
| 0.2.22 | [#22](https://github.com/azcoigreach/c64-ultimate-mcp/pull/22) | Optional loopback inspector, shared device ownership and capture freshness |
| 0.2.21 | [#21](https://github.com/azcoigreach/c64-ultimate-mcp/pull/21) | Saved-image navigation, CRC32 and comparison tests |
| 0.2.20 | [#20](https://github.com/azcoigreach/c64-ultimate-mcp/pull/20) | [Phase 1](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/1) completed. Added interactive DMA readback and interrupt checks in VICE and a host verification regression test. |
| 0.1.19 | [#19](https://github.com/azcoigreach/c64-ultimate-mcp/pull/19) | REU detection, reads, verified writes, hardware comparison, scratch diagnostics and offline memory inspector |

## Development

1. Create a `feature/<name>` branch from the latest `dev`. Open a pull request against `dev`.
2. Run `python3 scripts/stamp_build.py 19` with your actual PR number. The script uses the GitHub CLI to fetch closed milestones and records their IDs above. It updates the package, server and inspector together. Add a history row and prefix the PR title with that build.
3. Run `python3 scripts/stamp_build.py 19 --check` and the test suite before merging. If another milestone closed during development, refresh the stamp, PR title and history row. Keep the same PR number for every commit on that PR.
4. Close a milestone when its work is complete. The next stamp counts that milestone once. Reopening and closing it again leaves the count unchanged. A failed lookup stops the script. Use `--offline` for a local check against the recorded IDs.

PR #19 shipped to `dev` as **0.1.19** while Phase 1 was open. Closing Phase 1 advanced the minor version to **0.2**, first stamped on PR #20 as **0.2.20**. PRs #21–23 completed the inspector under **0.2**. Closing [Phase 2](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/2) advanced the minor version to **0.3**.

PRs #25–27 implemented DMA history, snapshots and live watches under **0.3**. Closing [Phase 3](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/3) advanced the minor version to **0.4**.

PRs #29–31 added assembly checkpoints, Turbo profiling and the Station 64 fixture under **0.4**. Closing [Phase 4](https://github.com/azcoigreach/c64-ultimate-mcp/milestone/4) advanced the minor version to **0.5**.

The MCP initialization response and startup log identify the build. The connected device's REST API has its own version, returned by `get_version`.

## Releases

Promote selected work from `dev` to `main` when a release is requested. Minor versions may be skipped. Tag a release with only `major.minor`, for example `0.2`. Keep the full build number in the code for traceability. Closing a milestone, stamping a build and merging into `dev` never publish a release or tag.
