# Writing the user's system description (`lab-biology.md`)

FriendChip is generic, but the meaning of its outputs is not. Which strain sits in which channel,
what each phase of the timelapse is, which way an effect is expected to go: that is the user's
knowledge, and none of it can be read off directory, strain or split names. This page is how to
write it down with the user, once, so every later session reads it instead of guessing.

## Where it lives

A plain Markdown file named **`lab-biology.md`**, in the experiment directory or any directory
above it. Put it at the lowest directory that holds **every** experiment and study it describes,
so one file serves them all. If the experiments and the study outputs sit in separate trees, that
is their common ancestor. The session-start hook names the nearest one it finds.

It is a file, not a Claude skill, on purpose: a file at a fixed name is always found, while a
skill among many may not be picked. It never goes in the FriendChip checkout. It may hold
unpublished work, so ask the user who can read the directory before choosing it.

## How to write it: interview, never infer

1. **Say why first.** Explain that you are about to ask about their experimental system, so that
   later answers go the right way, and that you will not fill anything in yourself.
2. **Read what the tool already knows, and ask only about the rest.** Start from `Metadata.txt`,
   `strains.csv` and the config (`references/project-setup.md`): they already say which
   fluorophore carries which role and what varies by position. Do not ask the user to retype
   those. Ask what they **mean**.
3. **Ask one section at a time** (the headings below). Use the user's words, and quote them when
   a phrase carries the meaning.
4. **Never fill a gap from a name.** Strain names, medium names, split names and folder names are
   labels. If an answer is missing, write `UNKNOWN: ask` in that place, not a guess.
5. **Ask directly for the counter-intuitive facts** (*"Is there anything here that a careful
   outsider would get backwards?"*). Those facts are the reason this file exists.
6. **Show the draft and write it only once the user approves it.** Date the file, and give each
   fact its source (*"user, 2026-10-30"*).
7. **Keep it current.** When the user corrects an interpretation, update the file in the same
   turn and date the change. A correction that lives only in one conversation is lost.

## Template

Copy this, keep the headings, and replace every bracket with the user's answer or `UNKNOWN: ask`.
Delete a section only if the user says it does not apply.

```markdown
# <project name>: what the data means

Read this before interpreting any growth, proximity, depth or dose number from these experiments.
Written with <user> on <date>. FriendChip is generic; this file is the meaning.

## The system
- Organisms / strains, and what distinguishes them: [...]
- Which channel carries which strain: declared per position in `Metadata.txt` (`Species` /
  `Culture`). Exceptions to the usual pairing: [experiments, or "none"]
- What each role means here (e.g. what Type A provides or needs): [...]

## What is being tested, and the expected direction
- The question: [...]
- The treatment(s) and what they act on: [...]
- Expected direction of each effect, written as a chain (`treatment ↑ → X ↓ → Y ↑`): [...]
- What a refused or non-monotone dose-response fit would mean here: [...]

## Strain properties that vary independently of role
| strain | role | [property, e.g. resistance] | [property] |
|---|---|---|---|
- Properties never to infer from one another: [...]

## Time segments (splits)
| split | what changes at its start | frames | role (control / transient / main contrast) |
|---|---|---|---|
- The clean comparison is: [within which split, across what]
- Splits that are transients rather than steady states: [...]
- A label that means nothing outside one split: [...]

## The device
- Chamber geometry, openings, flow: [...]
- What depth / position / local density mean physically: [...]

## Design limitations
- How treatments were assigned to positions: [...]
- What counts as a biological replicate: [...]
- Known confounds: [...]

## Facts that would produce a backwards conclusion
1. [the obvious reading] → [the correct reading] (source, date)

## A correct interpretation, worked
[Add once a result has been read correctly with the user: the numbers, and the sentence that
describes them.]

## Changes
- <date>: [what changed, who said so]
```

## Using it

Before any interpretive sentence, read the whole file, not only the section that seems relevant.
A fact that contradicts the data is a question for the user, not a reason to edit the file on your
own. Quote the relevant section into any sub-agent prompt that touches an interpretation.
