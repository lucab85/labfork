# Working on LabFork
- Never invent a Virtax API. Check the pinned SDK in `.venv` and https://docs.virtax.dev.
- Evidence is a real run. Label anything mocked, skipped or run in disk start mode as such.
- Everything created carries `owner=labfork`. Never touch a resource without that label.
- Every wait has a deadline.
- New defects go in `BUGS.md` with cause, proof and status.
- Not without the owner's approval: publishing the repository, submitting, spending money.
- Before a commit: `uv run ruff check . && uv run pytest -q`.
