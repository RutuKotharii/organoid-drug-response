---
output:
  html_document: default
  pdf_document: default
---
# Computational Biologist Take-Home: Organoid Drug Response

Welcome, and thank you for spending time on this. This exercise mirrors the
day-to-day work of the role: turning raw laboratory instrument output into
trustworthy, structured data products and building tools that scientists
actually use.

## The scenario

You've joined the informatics team at **Meridian Organoid Core**, a lab that
grows patient-derived tumor organoids and screens them against cancer drugs.

A technician has just finished a batch of 384-well drug-response plates. The
plate reader exported its raw luminescence files, the plate layouts live in a
spreadsheet, the run sheet was filled in by hand, and the bench notes are
free text. Today, someone copies all of this into a spreadsheet by hand, and
nobody fully trusts the results.

Your job is to replace that process with:

1. A **pipeline** that ingests the raw files, cleans and transforms them, and
   produces curated tables and dose-response results.
2. A **web app** where technicians register new plate runs, upload reader
   exports, flag bad wells, and review QC and results.
3. A small set of **SQL queries** against a genomics + drug-response database
   to answer questions the scientific team cares about.
4. A **recommendation** on a real-world puzzle: a model whose drug response
   changed between screens, and what the lab should do about it.

## What's in this packet

| Path | Contents |
|---|---|
| `START_HERE.md` | This file |
| `docs/challenge_1_pipeline_and_app.md` | **Challenge 1 (required):** pipeline + data-entry/visualization app |
| `docs/challenge_2_sql.md` | **Challenge 2 (required):** SQL queries on a DuckDB database |
| `docs/challenge_3_open_problem.md` | **Challenge 3 (required):** an open-ended investigation and memo; no code required |
| `docs/data_guide.md` | What each raw file is and the assay background |
| `docs/ai_policy.md` | How you may use AI tools (short version: you may, openly) |
| `docs/submission_checklist.md` | Everything we'll check, and the exact commands we'll run |
| `templates/DECISIONS.md` | Template for your decision log (required) |
| `templates/AI_USAGE.md` | Template for your AI-usage notes (required) |
| `data/raw/` | Raw inputs for Challenge 1 |
| `data/genomics.duckdb` | Database for Challenge 2 |
| `data/open_problem/` | Files for Challenge 3 |
| `data/PACKET_ID`, `data/MANIFEST.sha256` | Identify your copy of the data and let you check it's unchanged |
| `.gitignore` | A starting point for your repo; extend it as you like |

Your dataset was generated for you. Other candidates' data has the same
structure but different values.

## Time budget

Plan for **about 6 hours of focused work**, completed within **7 days** of
receiving this packet. A suggested split:

| Activity | Time |
|---|---|
| Reading the materials and exploring the data | 30 min |
| Challenge 1 core: pipeline, tests, logging | 2.25 h |
| Challenge 1 core: app | 1 h |
| Challenge 2: SQL | 30 min |
| Challenge 3: investigation and memo | 1 h |
| Docs, decision log, AI-usage notes | 45 min |

**Challenge 1 has more work in it than fits in 6 hours, on purpose.** Its
instructions mark a core and some stretch items. Finish and test the core
before touching stretch work. You're expected to *find* the problems in the
data, not to fix all of them; see "Scope" in the Challenge 1 instructions.

Please don't go far past 6 hours. When you reach the budget, stop and write
down what you would do next in `DECISIONS.md`. **How you prioritize is part
of what we evaluate.** A working, well-tested core is worth more than many
half-finished features, and extra hours don't earn extra credit.

We weigh **problem solving** (how you understand the data, spot what's
wrong, weigh evidence, and explain your reasoning) more heavily than
programming technique. Clean code matters, but a thoughtful answer to the
right question matters more.

## Language and tools

- **Python or R** are both fine. Use whatever libraries you like.
- **Any app framework** is fine (e.g., Streamlit, Dash, Shiny, FastAPI + a
  front end). Pick one you can explain and modify.
- **AI coding tools are allowed and expected.** See `docs/ai_policy.md`.
- Everything must run inside **Docker** (or a Docker-compatible runtime) with
  `docker compose`. We will not install anything else on our machines.

## Getting started

1. Unzip the packet. The `compbio-takehome/` folder becomes the root of your
   repo.
2. Make the untouched packet your first commit, so we can see your changes
   against it:

   ```bash
   cd compbio-takehome
   git init
   git add -A
   git commit -m "Initial packet"
   ```

3. Read everything in `docs/` before writing code.
4. Copy `templates/DECISIONS.md` and `templates/AI_USAGE.md` to the root of
   your repo and fill them in as you go, not only at the end.
5. Write your own `README.md` at the root (see the Challenge 1
   instructions). Keep `START_HERE.md` as it is.
6. Commit early and often. We read the commit history.

## Hosting your solution

We evaluate from a **public** Git repository on your personal account
(GitHub, GitLab, or Bitbucket). You can push as you go or only at the end.
Either way, push your full commit history, not a single squashed commit.

- Everything in this packet is synthetic, so it's fine to publish.
- **Commit `data/` exactly as you received it.** We run your code on that
  data from a fresh clone. Write anything your pipeline produces somewhere
  else (for example `outputs/`). Check with
  `shasum -a 256 -c data/MANIFEST.sha256` (on Linux, `sha256sum -c`).
- Don't commit secrets, credentials, or personal information.
- Please don't name the company you're applying to anywhere in the repo, its
  description, or its commit messages.
- Once we've told you our decision, you're welcome to make the repo private
  or delete it.

## Submitting

Reply to the invitation email with:

1. the URL of your public repo, and
2. the **full commit hash** you want evaluated (`git rev-parse HEAD`).

We evaluate that commit. Anything you push after it is ignored, so you don't
need to freeze the repo. Before you send, make sure
`docs/submission_checklist.md` passes on a fresh clone of the public URL.

If you can't publish code publicly (for example, your current employer
doesn't allow it), tell us in your reply and attach a Git bundle instead.
A bundle keeps your history:

```bash
git bundle create submission.bundle --all
```

## What happens next

We'll schedule a 60–75 minute follow-up conversation. You'll walk us through
your code, explain your choices, predict how your pipeline behaves on a new
input file, make a small change to your app live, and talk through your
Challenge 3 memo as if we were the lab director. Come ready to talk about
both the code and the biology.

## Questions

If something is unclear, email us. If you can't wait for an answer, make a
reasonable assumption, write it down in `DECISIONS.md`, and keep going.
Handling ambiguity well is part of the job.
