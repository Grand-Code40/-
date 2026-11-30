# Text format settings implementation plan

> Implement inline with the executing-plans workflow; use the existing project and runtimes.

**Goal:** «Транскрипция» lets the user choose TXT with timestamps or readable paragraphs without timestamps, from a separate small settings page.

**Architecture:** The GUI persists one boolean on D: and captures it when a job starts. The anonymization worker adds that choice to safe output metadata. `write_outputs` keeps SRT/JSON timestamps and formats the anonymized TXT according to the choice. Paragraphs use pauses, sentence endings and a length limit; no additional model or dependency.

**Tech Stack:** Existing Python/Tkinter, stdlib JSON and regular expressions.

**Spec:** PRODUCT.md, DESIGN.md and the user's request for a settings button with two output formats.

## Constraints and review focus

- Keep the accepted square graphite/blue IBM Plex design and two primary actions.
- A small «Настройки» button opens a separate page; «Назад» returns. Changes save immediately. Default remains timestamps.
- Format only already anonymized text; preserve every word, placeholder and original segment timestamp.
- Long input with no punctuation still becomes paragraphs, without cutting words or placeholders.
- Missing/corrupt preferences use the default. A running job retains its initial choice.
- All runtime artifacts and tests' temporary directories remain on D:. Only a minute of the source video may be tested.

## Tasks

- [x] Add failing output tests for timestamp-free paragraphs, word/placeholder preservation, long input, unchanged default and empty input.
- [x] Implement `text_output.paragraph_text(segments)` and the metadata choice in `transcribe.write_outputs`; pass `text_timestamps` through pipeline and worker.
- [x] Implement persisted preferences and a separate settings page in app.py; include the new modules in build_app.ps1 and update documentation.
- [ ] Run the project tests and check both settings states in the real GUI code. Build the app and verify a minute through the full pipeline with automatic TXT opening, plus real Metrika replacement on synthetic PII.
