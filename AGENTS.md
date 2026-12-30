# Repository workflow

- Read [BUILDS.md](BUILDS.md) for the build history and release workflow.
- Start work on a feature branch from `dev` and target `dev` with the PR.
- Increment the minor version for new features. Use the PR number as the build number. Stamp and check the build with `scripts/stamp_build.py`, then update the build history.
- Reserve `main` for selected releases. Tag those releases with major.minor only. Do not publish a release automatically.
