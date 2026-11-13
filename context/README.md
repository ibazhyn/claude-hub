<!-- hub:context-readme -->
# context/ — what the hub should know about your projects

Put files about your projects here — everything a good new colleague should read on their first day.
On first run the hub reads them **once**, builds a project profile (`project/`) and relies on it from then
on. The hub does not ingest this README as context.

## What to put here
Any number of files, on any topic, for example:
- what the product is, who it is for, which modules it consists of;
- architecture: services, databases, how they connect, where things live;
- rules and conventions: code style, commit and branch naming, code review;
- **what must never break** (access rights, customer data, payments…);
- how to test and what counts as "green";
- environments (local, staging, production) and **what cannot be verified locally** (paid services,
  production-only data, devices);
- the terms and abbreviations your team uses;
- any "special cases" — everything you would explain to a person before their first task.

## Formats
- Best: `.md`, `.markdown`, `.txt`. The hub reads PDF if it can. Other formats (images, docx, xlsx) are
  reported as skipped — move their text into `.md`.
- Subfolders are fine. File names can be anything.
- **Do not put passwords, tokens or keys here.** If the hub finds one, it does not copy it into `project/`
  and tells you which file it is in.

## How to update
Added, changed or removed a file? Tell the hub **"update context"** (the Russian alias «обнови контекст»
also works). It compares the files with `project/CONTEXT_MANIFEST.md` by checksum and re-reads only the new
and changed ones. If you forget, it notices the drift at the start of the next conversation by itself.
