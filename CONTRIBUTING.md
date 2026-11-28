# Contributing

Open an issue for a bug or a change you want to discuss. Include the affected version and steps using sample data. Keep tokens, private URLs, system logs, signing material, and extracts from your own deployment out of public issues and pull requests.

Fork the GitHub mirror and open a pull request with a focused change. Maintainers review and land changes in Forgejo. The next validated mirror update includes the resulting commit.

GitHub Actions runs the fixture tests and scans on pull requests. The checks use public sample data and run on a GitHub-hosted runner. Run `uv run --locked ruff check .` and `uv run --locked pytest -q` before opening your PR.

Forgejo Actions validates maintainer pushes before merging or mirroring. Apply reviewed contributions to a maintainer branch to run this check. Keep external pull request execution on GitHub.

For security reports, follow the [security policy](SECURITY.md).
