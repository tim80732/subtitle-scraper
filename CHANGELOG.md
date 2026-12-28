# Changelog

What changed in each release. The Docker image is `ghcr.io/tim80732/subtitle-scraper`; release pages are on the
[Releases page](https://github.com/tim80732/subtitle-scraper/releases).

## 1.2.0 — 2026-12-28

- Every title without good Chinese that was never searched for is now searched once by itself, also those that were in
  the library before the app. Off together with "Search online when Chinese is missing" in Settings.
- **Progress** replaces Overview: how many titles wait, are in progress, need action or are completed, and a bar with the
  stages of each title (Search, Download, Timing, AI check, Completed). Completed titles keep their bar, with the time of
  every stage. Titles from before this version only have the time they were completed.
- **Need action** replaces Choose. Titles the AI isn't sure about are listed there too. **Not found** has what was searched
  without a result, and what you skipped.
- **Pause** replaces Stop: every title keeps its place. New imports and what you ask for yourself are still searched.
- FlareSolverr and Jellyfin can be set, tested and changed on the Settings page. The app finds out by itself how Jellyfin sees
  the media folder, and shows how many videos it found there. `FLARESOLVERR`, `JELLYFIN` and `JELLYFIN_MEDIA` still work as
  first values.
- Skipping the title that is being searched no longer empties the rest of the list.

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
