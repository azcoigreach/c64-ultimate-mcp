# Build history

The project baseline is **0.1**. Build tracking begins with pull request 19. Historical commits keep their original metadata.

| Build | Pull request | Changes |
| --- | --- | --- |
| 0.2.19 | [#19](https://github.com/azcoigreach/c64-ultimate-mcp/pull/19) | REU detection, range reads, verification, experimental FETCH reader and offline memory inspector |

## Development

1. Create a `feature/<name>` branch from the latest `dev`. Open a pull request against `dev` to obtain its number.
2. Increment the minor version for a new feature. Keep the current feature series for fixes. The last number is the GitHub PR number. It stays the same for every commit on that PR.
3. Stamp the package, MCP server and inspector. For example, run `python3 scripts/stamp_build.py 0.2 19` for PR #19. Add a row to the table above for each new build and include the build number in the PR title.
4. Check the stamp with `python3 scripts/stamp_build.py 0.2 19 --check`, substituting the intended series and actual PR number. Run the tests before merging to `dev`.

The MCP initialization response and startup log identify the build. The device's REST API has its own version, returned by `get_version`.

## Releases

Promote selected work from `dev` to `main` when a release is requested. A minor version can be skipped. Tag the release commit with only `major.minor`. For example, a selected build `0.2.19` would use tag `0.2`. Keep the full build number in the code for traceability. Stamping a build or merging to `dev` creates no release or tag.
