# Subtitle Scraper

Keeps one Traditional Chinese (`.zh-TW`) and one English (`.en`) subtitle next to every film and episode in a Plex or Jellyfin library.

> **Built by AI.** The code and docs in this repository were written by Claude (Anthropic's AI model), directed and tested by [@tim80732](https://github.com/tim80732). It's used on a real library, but review it yourself before trusting it with files you can't replace, and keep backups.

- **After an import** it saves the built-in subtitles next to the video. The words decide which Chinese it is, not the label.
- **When Chinese is missing** it searches r3sub by itself, for every title that was never searched for, again after 1, 3, 7 and 14 days for new imports, and once a month for everything that is still missing, compares the timing of what it finds with the video, corrects a shift or another speed, and lets an AI compare its lines with the built-in subtitle. If timing and words both fit, it is used; if not, the next one is tried, and it searches again later. Without an AI, or if you prefer that in Settings, you choose yourself.
- **When a site only lets browsers download**, such as SubHD, you get a direct link to the best match for each title. Drop all your downloads in one box: the app finds out which title each file is for, by its name or by its timing, and does the rest.
- **For a Blu-ray video** a Blu-ray subtitle comes first, unless its timing shows that it is for another version.
- **To check a choice yourself**, the preview puts built-in lines next to the Chinese, with when each starts after the correction. It picks lines after a pause, because a new line then starts at the same moment in both languages. **All checks** lists every part that was compared. Every episode of a season pack is judged by itself, never by the rest of the pack, and can be used by itself, also if it doesn't seem to fit.
- **Unclear track labels** ("Chinese", "Chinese-PGS" or nothing) are corrected in the video itself. Text tracks are judged by their words. Picture tracks (PGS) are read by an AI, if you connect one. Only when several tracks are Traditional do you have to say which one is Taiwanese; the page shows the same moments of each side by side.
- **Overview** shows how many movies and episodes have Chinese, and what is new in your library. A bar at the bottom of every page shows what the app is working on and how far it is: search, download, timing, AI check. Search your library on Overview to look for a subtitle for any title, also one that has Chinese already: that stays until you choose another. **Clean up** takes adverts and marks out of a file you have; type "clean" to find those. **To do** has what only you can decide, and episodes to download again because another release of the same season has Chinese inside. Its filters show what neither site has, and what you skipped.
- **Tools** checks and fixes the timing of subtitles you already have, sets a delay by hand, and leaves out sound and subtitles that you don't need. See below.
- **History** lists every subtitle that was added or cleaned up, every timing that was fixed and every label that was corrected, and can undo them. You can search it and pick one kind of change. It also lists what was trimmed, which can't be undone.
- **What you handed in** is kept and tried again when a video is replaced by another version, or when a season arrives that a pack already has. **Uploaded subtitles** in History lists it with its size, and can delete it.
- **When the breaks for adverts differ**, as they do between web services, it finds each break and moves what comes after it. For that it compares the lines with the voices in the video, in small groups from start to end, and only saves a subtitle by itself if they all match. It does this when the subtitle inside the video leaves a doubt or there is none, because it has to read the sound of the whole video.
- **The English inside a video is checked first**, by listening to three short pieces, because a good download would be moved to fit it even if it is late itself. If it is out of step with the voices, they take its place, and the English file is corrected.

A label is a few bytes at the start of an `.mkv`. Changing it never touches picture, sound or subtitles, and the app compares the track list and index before and after. A label that already says which Chinese it is stays, even if it is wrong. A video that a torrent still uses (more than one hard link) waits until the torrent is gone. This can be switched off in Settings; then videos are only read.

Text subtitles are always saved as SRT, because many players can't draw ASS. Adverts and marks of whoever made a file are left out.

A subtitle that gets replaced is first copied to `backups` in the config folder and stays there for 30 days, so that you can undo it. What the app downloaded itself is deleted a day after it was needed.

## Tools

### Fix sub timing

Search a title and press an episode, or check a season: what is clearly off is corrected right away. Checking the whole library only lists what is off, with a Fix button for each and one for all.

- **How:** the subtitle inside the video comes first, if it is in step with the voices itself. If there is none, or it leaves a doubt, the app listens to the whole video. An episode takes up to a minute, a large 4K film several.
- **Fix** moves the Chinese file to the voices, and the English one next to it if that is off as well. Another speed and breaks for adverts that differ are corrected too. It can be undone there or in History.
- Less than 0.4 s is in sync. Up to 0.75 s is hard to notice: it can be fixed, but isn't listed for the whole library.
- Checking the whole library once more only looks at files that changed.

### Set sub delay

For when you saw yourself that a Chinese subtitle is early or late: pick the episode, choose how many seconds earlier or later, and save. It moves the whole file by the same amount and can be undone.

### Trim file tracks

Lists all `.mkv` files with sound or subtitles in other languages, and finds any other one by name. What is ticked is kept. Subtitles in files next to the video are listed as External; tick one to put it into the video as well, the file stays. The rest goes now or at a time you pick. A planned job waits while someone is watching, if Plex or Jellyfin is connected, and a video that someone is watching is never replaced. New videos can be trimmed right after the import, before their subtitles are looked at; that is off until you switch it on in Settings.

- **Sound:** every track in the original language stays, whatever its format, and can't be removed. English stays unless you untick it. Sonarr and Radarr tell the app the original language; for a title they don't know, no sound is suggested.
- **Subtitles:** English and Traditional Chinese stay. English with sound descriptions goes if there is ordinary English as well, and so do tracks that only have the foreign-language parts. A track without a label stays. The others are hidden until you ask for them, and you can keep any of them.
- **How:** the app writes a new file next to the old one, compares the picture and every track that stays with the original, and only then replaces it. If anything differs, or there isn't room for a second copy, the original stays as it was. **What was removed can't be brought back.** A torrent that still uses the video keeps its own file.

## Install

The page has no login, so keep it inside your own network.

The media folder must hold `movies` and `tv`. The container runs as nobody:users (99:100), as usual on Unraid, and that user must be able to write to the config folder and next to the videos.

```sh
mkdir -p /path/to/config && chown 99:100 /path/to/config
docker run -d --name subtitle-scraper -p 7790:7790 \
  --read-only --tmpfs /tmp:rw,size=512m,mode=1777 --cap-drop ALL --security-opt no-new-privileges --memory 2g \
  -e TZ=Asia/Taipei \
  -v /path/to/config:/config \
  -v /path/to/media:/media \
  ghcr.io/tim80732/subtitle-scraper:latest
```

On Unraid, use the template in [`unraid/`](unraid/subtitle-scraper.xml). With several servers, run one container on each: every one works on its own disks and has its own page and settings.

All settings are optional:

| Setting | Meaning |
|---|---|
| `SERVER` | Name shown on the page |
| `ADDRESS` | Address of this page, used in the link for Radarr and Sonarr |
| `JELLYFIN` | First address of Jellyfin, so that new subtitles show up without a scan. Better set it on the Settings page, with its key |
| `JELLYFIN_MEDIA` | First value for how Jellyfin sees the media folder. On the Settings page the app can find it by itself |
| `FLARESOLVERR` | First address of [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr), for example `http://flaresolverr:8191`. See Limits |

The last three can also be set, tested and changed on the Settings page. What you save there counts for more.

Then open `http://your-server:7790`. The Settings page has the link for Radarr and Sonarr; without it, new videos are found once a day.

## Plex and Jellyfin

Optional, both on the Settings page. New subtitles and trimmed videos then show up there right away, and a video that someone is watching is never replaced.

- **Plex:** press Sign in with Plex and allow the app on Plex's own page. It finds the address of your server by itself. The app talks to plex.tv only for that, and never sees your password. You can take its access away under Authorized Devices in your Plex account.
- **Jellyfin:** an address and an API key.

## The AI

Optional. Any OpenAI-compatible API with a model that can see pictures works, also one on your own computer. It has two jobs:

- **Unclear picture tracks:** it gets eight pictures and copies their text. The characters in that text and the AI's own answer have to agree. If it isn't sure after three looks, the label stays as it is, and History says so.
- **Downloads whose timing fits:** it gets up to 16 moments with the built-in line and the Chinese line, translates each and says whether they mean the same. At least three in four have to. It also notices mainland wording in Traditional characters; then another subtitle that fits goes first, if there is one. Without a built-in subtitle, it only checks that nothing speaks against the title.

If it doesn't answer, the app tries again every 15 minutes. Without an AI, the app shows you the pictures and the choices.

Whether ordinary written Chinese is from Taiwan or Hong Kong can't be told reliably, so a single Traditional track is simply labelled "Chinese (Traditional)".

## For other programs

An assistant on your network can see what is pending and hand in files. Like the page, this has no login.

| Request | Answer |
|---|---|
| `GET /api/pending` | The titles that need a download by a person: missing episodes, links (best first), other links, and which release has Chinese inside |
| `POST /api/drop?name=FILE` with the file as body and the header `X-Scraper: 1` | `{"drop": 12}`. srt, ass, sup, zip, rar or 7z |
| `GET /api/drop?id=12` | `done`, and for each title a `state` (`busy`, `added`, `look`, `ask` or `problem`) with the reason in words |

## Limits

- r3sub gets one request every 5 seconds, openly as this app. If it asks for a break, the app waits. SubHD's search page is read when r3sub has nothing good, one page every 6 seconds, and the list of files on the pages of the best results, so that you aren't sent to a file from Hong Kong; its download pages are never opened, because the site asks programs to stay out of them. Zimuku asks programs to stay out altogether, so it is only linked. If r3sub only lets browsers in, the app waits too, unless FlareSolverr is set up on the Settings page: then FlareSolverr's browser opens that page once, and the app goes on with its cookies and browser name, at the same pace. Cloudflare ties those cookies to your internet address, so use a FlareSolverr on the same connection as the app, not behind a VPN the app doesn't use. Subtitles belong to their makers, so only download what you may use.
- Labels can only be corrected in `.mkv` files, and only those can be trimmed.
- Without any subtitle in the video, timing is compared with the sound, in English if the video has that. That takes one full read of the video, and only happens when a download has something for it. If there is one, a few minutes of sound are read to check it.
- A downloaded PGS gets an empty entry at 0:00, because Plex otherwise shows it too early when it converts the video.

## Licence

[MIT](LICENSE). The image also contains Alpine Linux, Python, NumPy, FFmpeg, libarchive and MKVToolNix, each under its own licence.
