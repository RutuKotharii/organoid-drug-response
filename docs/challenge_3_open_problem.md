# Challenge 3: The Discordant Model (required, about 1 hour)

This challenge is about how you **think through a problem**, not how you
write code. There isn't a single correct answer. Use whatever tools you like:
code, a spreadsheet, a notebook, pen and paper, or AI.

Please keep to about one hour. If you run out of time, tell us where you'd
go next. That counts.

## The request

You get this message from Dr. Ana Reyes, who directs the screening program:

> Hi, quick one before Thursday's partner meeting. ORG-CR-031 came out
> clearly sensitive to trametinib in the spring screen, but in this
> autumn's batch it looks resistant. The partner picked this model
> *because* of the spring result. Which result should we believe? Do we
> tell them, and what should we do next? I need something I can act on,
> not a lecture. Thanks, Ana

## What you have

Everything Ana's team could find is in `data/open_problem/`:

| File | Contents |
|---|---|
| `run_history.csv` | Every drug-response run on ORG-CR-031: dates, plate barcodes, layouts, compound results, plate QC |
| `culture_log.csv` | Passage history for the model: passage number, split dates, seeding density, viability at harvest, media and reagent lots, who handled it |
| `sequencing_snapshots.csv` | Variant calls from the model sequenced at two different passages |
| `instrument_log.csv` | Plate reader maintenance and calibration events |
| `lab_messages.md` | A few related messages and notes from the team over the same period |

Some of this is relevant, some isn't, and some may point in different
directions.

## What to deliver

Put everything in `open_problem/` in your repo.

1. **A memo to Ana** (`open_problem/memo.md`, **one page at most**). Write it
   for a scientist who isn't a programmer and is short on time. It should
   cover:
   - what you think is going on, and how confident you are
   - the evidence for and against each explanation you considered
   - what she should tell the partner now
   - the next one to three experiments or checks you'd run, in priority
     order, and what result would change your mind
2. **At least one figure** that would help Ana see the key point quickly.
   Include it in the memo.
3. **One idea to prevent this from happening again.** It could be a QC rule,
   a dashboard view, an alert, a change to lab practice, or something else.
   Sketch it however you like (a short description, a wireframe, a mock
   figure, pseudocode). **You don't need to build it.**
4. **Your working** (`open_problem/notes.md` plus any code or notebook). It
   can be rough. We want to see the paths you tried, including dead ends.

## What we're looking for

- **Framing:** Did you work out what Ana actually needs to decide?
- **Breadth:** Did you consider both technical and biological explanations
  before settling on one?
- **Evidence:** Did you weigh the data in support of each explanation,
  including the data that doesn't fit your favorite?
- **Judgment:** Did you separate what you know from what you suspect, and
  recommend something proportionate?
- **Creativity:** Is your prevention idea practical, specific, and something
  a lab would actually adopt?
- **Communication:** Could Ana act on your memo in five minutes?

Code quality isn't scored in this challenge.
