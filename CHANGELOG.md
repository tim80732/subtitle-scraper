# Changelog

What changed in each release. The Docker image is `ghcr.io/tim80732/subtitle-scraper`; release pages are on the
[Releases page](https://github.com/tim80732/subtitle-scraper/releases).

## 1.1.0 — 2026-12-27

- New setting `FLARESOLVERR`: when r3sub only lets browsers in, FlareSolverr opens that page once and the app goes
  on with its cookies and browser name, still one request every 5 seconds. Without it, the app waits as before. A
  request to take a break is always honoured.

## 1.0.0 — 2026-12-27

First public release.

- Saves the built-in Traditional Chinese and English subtitles next to each video after an import.
- Searches r3sub when Chinese is missing, corrects the timing, and lets an AI or you decide.
- Direct links and one box for all files when a site only lets browsers download. The app finds out which title each file is for.
- Corrects unclear labels of Chinese tracks inside `.mkv` files, with History and Undo.
