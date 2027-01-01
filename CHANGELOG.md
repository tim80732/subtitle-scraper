# Changelog

What changed in each release. The Docker image is `ghcr.io/tim80732/zhanter`; release pages are on the
[Releases page](https://github.com/tim80732/zhanter/releases).

## 1.4.1, not released yet

- After you adjusted the timing of a subtitle, the app no longer starts a check of its own for it, which could have moved it once more.
- **Subtitle found** says where the Chinese is from: extracted from the video, from r3sub, or uploaded by you.
- **Search again and Find another** go on with other subtitles than those you had or turned down. Before, the same one could come back.
- **Films**: a subtitle that slowly drifts away is from another edition, so the app takes another one if there is any. One that is there already is called Timing drift, and Find another is the first choice. Before, it said Different ad breaks.
- If the next step of a search has to wait for a video that is being trimmed, Progress says so.

## 1.4.0 — 2027-01-01

- **A new name: ZHanter**, from zh-Hant, the code for Traditional Chinese, and hunter. Before, it was called Subtitle Scraper.
  The image has a new name too, `ghcr.io/tim80732/zhanter`, and the old one gets no more updates. To move, start the new image with the same config folder: settings and history stay.
- **Library** takes the place of To do and Tools: what runs now and every title on the left, and for the chosen one its episodes and, under All, three steps with one
  Start button: trim tracks, find a subtitle, fix the timing. Green episodes are clean, yellow ones aren't, and it says why.
- On a phone, a title opens right in the list, and closes when you press it again or go back.
- **For some episodes only**: press the ones you mean, and all three steps are only for those.
- **To do has six groups**: Needs review, Manual download, Wrong sound, Not searched, Extra tracks and Errors, and each one shows only what it is for.
  Wrong sound is new: titles that start with a dub, with one button that makes the original sound the default everywhere, without removing anything.
  Extra tracks isn't counted, because they do no harm.
- **Your own agent**: a link for a manual download can be sent to it with one press, with a prompt that you write yourself. A bar under the link shows how far it is, and the same episode can't be sent twice.
- **Overview** counts what is clean instead of what has Chinese, and Last finished has subtitles and timing too, not only trimming.
- **Timing follows one simple rule**: a subtitle whose lines appear 0 to 0.25 s before the voices, as on Blu-rays, is never touched, and one that is clearly outside is moved as a whole.
  Only the voices count, after a silence. Before, a download was moved to go with the subtitle inside the video, which is often early itself, so that some good ones got worse.
- **Different ad breaks and unclear timing** wait for you in To do. You see how far off each part is, can change it, and correct it with one press.
- **A video that is replaced under the same name** no longer keeps the subtitles of the old one: its own are saved again, and one that was added is checked.
- **Chinese that came with the video** is never moved by itself. Check all timing leaves it out.
- After checking the timing of the whole library, what is off is corrected right away. Before, it waited for you. It can be undone in History.
- **Adverts in a subtitle count as an issue**: yellow, first in the list, and under Needs review with the exact lines. A step of its own takes them out, all of them or only those you tick. Check all timing is on the Settings page now, and asks first.
- **Subtitle found** says which languages there are, and what can be done with the subtitle stands below it: clean it up, search again, or upload one to replace it.
  A file that you drop there waits for Start. If it fits it takes the place of the old one right away, which can be undone in History. If it doesn't, the old one stays.
- **Every button shows that it works**: it turns until its job is really done, and can't be pressed twice. The list and Progress say it too, and then the page says what was done, or what went wrong.
- Taking adverts out no longer makes the app forget that the timing was checked.
- The words below the three steps are green if all is well and yellow if something isn't.
- Under All, extra tracks are kept until you untick them, except where players start with a dub. In the group Extra tracks they are unticked already.
- What was called "AI" is now called "LLM", to tell it from your agent. Only the name changed.
- An odd answer from Plex or Jellyfin about who is watching no longer keeps videos from being trimmed.

## 1.3.0 — 2026-12-30

- **A layout for wide windows**: two columns, more in view at once, and everything that runs in one place on Overview. A phone keeps one column.
- **Tools**, a new page with three tools.
  - **Fix sub timing** checks subtitles that are there already. Search a title and press an episode, or check the whole library: the app compares the
    subtitle with the one inside the video and, if that leaves a doubt, with the voices. What you pick is corrected right away if it is clearly off,
    Chinese and English together. After checking the whole library you decide, one by one or with Fix all. It can be undone.
  - **Trim file tracks** leaves out sound and subtitles in languages you don't need, now or at a time you pick. English and Traditional Chinese stay,
    and you can keep any other track. The new file is compared with the original before it takes its place. New videos can be trimmed right after
    the import (a setting, off at first). Subtitles in files next to the video are listed as well, and can be put into the video.
  Every sound track in the original language stays, whatever its format. Sonarr and, new, Radarr tell the app which language that is.
  - **Set sub delay** shows a subtitle earlier or later by the seconds you say.
- **Uploaded subtitles**, a new tab in History: what you handed in, by title, with its size and a button to delete it. These files are tried again by
  themselves when a video is replaced, and when a season arrives that a pack already has.
- **Plex** can be connected, with its own sign-in: new subtitles and trimmed videos show up there right away. A video that someone is watching in either
  isn't replaced, and planned trimming waits. A trimmed video gets a new date, so that other apps read it again as well.
- **History** has a search and a filter for the kind of change.
- **Less is kept**: what the app downloaded itself is deleted a day after it was needed, and a subtitle that was replaced after 30 days.
- **Breaks for adverts that differ** are found and corrected. Many web services leave a second or more at each break of a series, so a subtitle
  made for another service was further off after every break, or didn't seem to fit at all.
- **Timing is compared with the voices** if the subtitle inside the video leaves a doubt or there is none: small groups of lines from start to end
  must all begin with somebody talking. If they don't, nothing is saved without asking.
- **An English subtitle inside the video that is out of step with the voices** is noticed, by listening to three short pieces before anything is
  compared with it. The voices then take its place, and the English file next to the video is corrected.
- **Fewer tabs:** "Need action" is now "To do", with "Not found" and "Skipped" as filters in it, and Settings is a gear.
- Undoing a change in the same second as the change itself could lose the old subtitle.
- The media folder of Jellyfin that was saved on the Settings page is no longer forgotten after a restart.

## 1.2.3 — 2026-12-28

- Without a subtitle in the video, timing is compared with the English sound if there is one. Before, it was always the first
  audio track, which can be a dub in another language.

## 1.2.2 — 2026-12-28

- SubHD is searched by IMDb number and Chinese name (before: only by the English name), so shows with a common name are found, and
  a show whose name only contains yours, such as SKY Castle for Castle, no longer is. The links for searching by hand use the
  Chinese name as well. What was not found before is searched for once more.
- The lists on Overview and History have headings and straight columns.
- Dates are written as 12/26, with the year if it was long ago.
- In a narrow window the tabs get a line of their own over the full width, and the numbers on Overview two rows.

## 1.2.1 — 2026-12-28

- **A bar at the bottom of every page** shows what the app is working on: title, episode, version and stage. Open it to see how
  every episode is doing and what is next, and to pause or skip. For subtitles that are saved from inside a video it shows
  how much of the video was read. It is gone when nothing is running.
- **Overview** (before: Progress) shows how many of your movies and episodes have Chinese, what is new in your library and how
  that is getting on, and has a search for your library. Episodes you skipped no longer count as missing.
  **Find subtitle** works for every title. If it has Chinese already, that stays until you choose another.
- **Clean up** takes adverts and marks out of a subtitle you already have, and turns ASS into SRT. Words and timing stay, and
  it can be undone. Type "clean" in the search to see where there is something to clean up.
- **Need action** only has what needs you, with one block for a season. Files that couldn't be used and messages about problems
  can be removed from it. **History** has one line for each title, by day; open it to undo an episode.
- Pages about one title have a button back to the list they were opened from, at the same place on it.
- Every episode of a season pack has its own line with its own result, Look and Use. The button for several episodes only
  takes those whose timing clearly fits; before, it took unclear ones as well.
- ASS and SSA subtitles are saved as SRT, also those from inside a video. Many players can't draw ASS, and Plex then has to
  convert the whole video.
- Marks of whoever made a file are left out at the start, and adverts at the start and the end, also when they are typed letter
  by letter. The translator's name after the last line stays.
- **Mostly fits** is a new result: at least half of the timing matches, from start to end, and no part fits elsewhere. The AI
  reads those too, but only you can use them.
- The AI also notices mainland wording in Traditional characters. If another subtitle fits as well, that one goes first.
- Links to SubHD are only given after a look at the list of files, so they no longer lead to a file from Hong Kong.
- When a download has several files for an episode and none fits, the one that comes nearest is shown.
- When every line of a file has Chinese and English together, the English is left out too.
- `/api/pending` lists the titles that need a download by a person, with their links, and `/api/drop` says what became of a file.
  See "For other programs" in the README.
- Files for a season can come one by one: every episode that fits is saved, and files that come while others are being saved
  are recognized.
- SubHD: more pages of results are read while there is nothing for some of the missing episodes.
- A dropped file that didn't fit is no longer listed for a title you skipped.

## 1.2.0 — 2026-12-28

- Every title without good Chinese that was never searched for is now searched once by itself, also those that were in
  the library before the app, and once a month while it is still missing. Off together with "Search online when Chinese is missing" in Settings.
- **Progress** replaces Overview: how many titles wait, are in progress, need action or are completed, and a bar with the
  stages of each title (Search, Download, Timing, AI check, Completed). Completed titles keep their bar, with the time of
  every stage. Titles from before this version only have the time they were completed.
- **Need action** replaces Choose, with everything that something was found for or that only you can decide, also titles the
  AI isn't sure about. **Not found** has what no site has, and **Skipped** what you left alone; both can still be searched, and
  take files.
- **SubHD** is searched when r3sub has nothing good, and you get a direct link to the best match, or one for each episode.
  Its download pages are left to you, as the site asks. Can be switched off in Settings.
- **Replace the video**: when nothing is found for some episodes, but others of the same season have Traditional
  Chinese inside, Need action shows which release to look for, with a button that opens the show in Sonarr. The app itself
  never downloads a video.
- **Pause** replaces Stop: every title keeps its place. New imports and what you ask for yourself are still searched.
- FlareSolverr and Jellyfin can be set, tested and changed on the Settings page. The app finds out by itself how Jellyfin sees
  the media folder, and shows how many videos it found there. `FLARESOLVERR`, `JELLYFIN` and `JELLYFIN_MEDIA` still work as
  first values.
- A file with every line in Chinese and in English, as separate lines, is used without the English ones. Files that are marked
  as Hong Kong or Cantonese are never used, also when their words look the same.
- Season packs with more than 400 files, for example in fifty languages, are no longer cut off before the Chinese ones.
- For a video without a built-in subtitle, the AI has nothing to compare with. If it has doubts then, you decide.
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
