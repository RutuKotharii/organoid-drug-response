# Submission Checklist

We will evaluate the commit you send us, from a **fresh clone of your public
repo**, on a Mac (Apple Silicon) with Docker Desktop or a compatible runtime
(OrbStack, Colima, Podman). We won't install Python, R, or anything else on
the host.

## The commands we'll run

Your repo must support exactly these commands from the repo root:

```bash
docker compose build
docker compose run --rm pipeline   # raw files -> curated tables -> DuckDB
docker compose run --rm sql        # runs Challenge 2 queries -> outputs/sql/
docker compose run --rm tests      # runs the full test suite
docker compose up app              # starts the app at http://localhost:8080
```

- Each command must succeed without manual steps, network access to private
  resources, or credentials.
- Outputs (database, logs, CSVs) must be written to mounted folders so we can
  inspect them on the host after the container exits.
- The app must work on a fresh database built by the `pipeline` command.
- Images must build on both `arm64` and `amd64`.

## Files we expect

- [ ] `README.md` (yours): setup, run commands, pipeline overview, schema,
      app user guide, known limitations
- [ ] `data/` exactly as you received it
- [ ] `DECISIONS.md`: your judgment calls about the data and the design
- [ ] `AI_USAGE.md`: how you used AI tools
- [ ] `docker-compose.yml` and `Dockerfile`(s)
- [ ] Pipeline source code
- [ ] App source code
- [ ] Tests
- [ ] `sql/q1.sql` … `sql/q4.sql` and `sql/README.md`
- [ ] `open_problem/memo.md` (with at least one figure) and
      `open_problem/notes.md`
- [ ] `logs/` produced by a pipeline run (or created on first run)

## Before you submit

- [ ] Clone your repo **from its public URL** into a new folder, without
      being logged in (for example `git clone https://github.com/<you>/<repo>.git`),
      check out the commit you'll send, and run every command above from
      scratch.
- [ ] `shasum -a 256 -c data/MANIFEST.sha256` reports every file `OK`.
- [ ] Open the app, register a run, exclude a well, and confirm the figures
      and tables update. If you built the stretch upload feature, upload a
      reader export too.
- [ ] Check that `DECISIONS.md` lists the data problems you found but didn't
      fix, and what you'd do next.
- [ ] Confirm no secrets, personal credentials, or large generated files are
      committed.
- [ ] The repo doesn't name the company you're applying to.
- [ ] Reply to the invitation email with the repo URL and the full commit hash.
