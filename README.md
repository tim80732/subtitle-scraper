# <img src="app/page/icon.png" width="36" align="top" alt=""> ZHanter

**zh-Hant + er**, said like *hunter*: it hunts down Traditional Chinese subtitles, and gets them right on time.

Keeps one Traditional Chinese (`.zh-TW`) and one English (`.en`) subtitle next to every film and episode in a Plex or Jellyfin library.

> **Built by AI.** The code and docs in this repository were written by Claude (Anthropic's AI model), directed and tested by [@tim80732](https://github.com/tim80732). It's used on a real library, but review it yourself before trusting it with files you can't replace, and keep backups.

- **After an import** it saves the built-in subtitles next to the video. The words decide which Chinese it is, not the label.
- **When Chinese is missing** it searches r3sub by itself, for every title that was never searched for, again after 1, 3, 7 and 14 days for new imports, and once a month for everything that is still missing, compares the timing of what it finds with the video, corrects it if it is off, and lets an LLM compare its lines with the built-in subtitle. If timing and words both fit, it is used; if not, the next one is tried, and it searches again later. Without an LLM, or if you prefer that in Settings, you choose yourself.
- **When a site only lets browsers download**, such as SubHD, you get a direct link to the best match for each title. Drop all your downloads in one box: the app finds out which title each file is for, by its name or by its timing, and does the rest.
- **For a Blu-ray video** a Blu-ray subtitle comes first, unless its timing shows that it is for another version.
- **To check a choice yourself**, the preview puts built-in lines next to the Chinese, with when each starts after the correction. It picks lines after a pause, because a new line then starts at the same moment in both languages. **All checks** lists every part that was compared. Every episode of a season pack is judged by itself, never by the rest of the pack, and can be used by itself, also if it doesn't seem to fit.
- **Unclear track labels** ("Chinese", "Chinese-PGS" or nothing) are corrected in the video itself. Text tracks are judged by their words. Picture tracks (PGS) are read by an LLM, if you connect one. Only when several tracks are Traditional do you have to say which one is Taiwanese; the page shows the same moments of each side by side.
- **Overview** shows how many movies and episodes are clean, what runs now, what is planned, what was finished last and what is new in your library. Clean means: it has Chinese, the subtitle isn't known to be out of sync, and players don't start with a dub. Library shows what runs now as well, and on the other pages a bar at the bottom does.
- **Library** has every title, and for each one the same three steps: trim tracks, find a subtitle, fix the timing. **To do** in it has what needs you, in six groups. See below.
- **History** lists every subtitle that was added or cleaned up, every timing that was fixed and every label that was corrected, and can undo them. You can search it and pick one kind of change. It also lists what was trimmed, which can't be undone.
- **What you handed in** is kept and tried again when a video is replaced by another version, or when a season arrives that a pack already has. **Uploaded subtitles** in History lists it with its size, and can delete it.
- **When the breaks for adverts differ**, as they do between web services, it finds each break and how far off each part is. If nothing else fits as it is, it shows you that, and one press moves every part to its place. For that it compares the lines with the voices in the video, in small groups from start to end. It does this when the subtitle inside the video leaves a doubt or there is none, because it has to read the sound of the whole video.
- **The English inside a video is checked first**, by listening to three short pieces, because a download is compared with it. If it is out of step with the voices, they take its place, and the English file is corrected.

A label is a few bytes at the start of an `.mkv`. Changing it never touches picture, sound or subtitles, and the app compares the track list and index before and after. A label that already says which Chinese it is stays, even if it is wrong. A video that a torrent still uses (more than one hard link) waits until the torrent is gone. This can be switched off in Settings; then videos are only read.

Text subtitles are always saved as SRT, because many players can't draw ASS. Adverts, and the name of whoever made a file if it is shown in the first half, are left out.

A subtitle that gets replaced is first copied to `backups` in the config folder and stays there for 30 days, so that you can undo it. What the app downloaded itself is deleted a day after it was needed.

## How it works

Blue is what the app does by itself, yellow waits for you.

**From a new video to its subtitle**

```mermaid
flowchart TD
  new(["A new film or episode arrives"]) --> english["Save the English subtitle<br/>inside it as a file<br/>next to the video"]
  english --> has{{"Is there a Traditional Chinese<br/>subtitle inside as well?"}}
  has -->|"yes"| copy["Save it next to the video,<br/>exactly as it is"]
  copy --> ready(["Done"])

  has -->|"no"| search["Search r3sub and SubHD"]
  search -->|"nothing there"| later["Try again after<br/>1, 3, 7 and 14 days,<br/>then once a month"]
  search -->|"only people may<br/>download it"| link["You get a link,<br/>and drop the file on the page"]
  search -->|"found"| fits{{"Is it for this video?<br/>Compare its times with the<br/>English subtitle inside,<br/>or with the voices"}}
  link --> fits

  fits -->|"no"| next["Try the next one"]
  fits -->|"yes"| words{{"Does it say the same?<br/>An LLM compares some lines"}}
  words -->|"no"| next
  fits -->|"not sure"| decide["You look at the lines<br/>and decide"]
  words -->|"not sure"| decide

  words -->|"yes"| timing["Check the timing<br/>(second diagram)"]
  decide -->|"use it"| timing
  timing --> save["Save it next to the video,<br/>tell Plex and Jellyfin"]
  save --> added(["Done"])

  classDef app fill:#1f4468,stroke:#6ea1f7,color:#ffffff
  classDef ask fill:#4a4f57,stroke:#a0a4ab,color:#ffffff
  classDef you fill:#7a5510,stroke:#f2c470,color:#ffffff
  classDef done fill:#1d5a3a,stroke:#8adba9,color:#ffffff
  class english,copy,search,later,next,timing,save app
  class has,fits,words ask
  class link,decide you
  class new,ready,added done
```

**How the timing of a download is checked**

```mermaid
flowchart TD
  start(["A downloaded subtitle"]) --> breaks{{"Are the breaks for adverts<br/>where the video has them?<br/>Compare with the English<br/>subtitle inside"}}
  breaks -->|"no"| parts["You see how far off<br/>each part is. One press<br/>moves all of them"]
  breaks -->|"yes"| rate{{"Is it made for the<br/>same frame rate?"}}
  rate -->|"no"| stretch["Stretch all times<br/>to the video"]
  rate -->|"yes"| voice{{"How long before the voice<br/>do lines appear?<br/>Listen to a few short pieces"}}
  stretch --> voice

  voice -->|"0 to 0.25 s,<br/>as on a Blu-ray"| good["It is right.<br/>Leave the times alone"]
  voice -->|"earlier or later"| move["Move all lines by<br/>the same amount"]
  voice -->|"can't tell"| self["You can move it yourself,<br/>or leave it as it is"]

  good --> saved(["Saved. Every change<br/>can be undone"])
  move --> saved
  self --> saved
  parts --> saved

  classDef app fill:#1f4468,stroke:#6ea1f7,color:#ffffff
  classDef ask fill:#4a4f57,stroke:#a0a4ab,color:#ffffff
  classDef you fill:#7a5510,stroke:#f2c470,color:#ffffff
  classDef done fill:#1d5a3a,stroke:#8adba9,color:#ffffff
  class stretch,good,move app
  class breaks,rate,voice ask
  class parts,self you
  class start,saved done
```

- A subtitle that came inside the video is never checked or moved by itself.
- Without an LLM, or if you want that, you choose between the downloads that fit.
- The English subtitle inside shows the breaks and the frame rate, but it often appears half a second early itself. That is why the exact timing is measured with the voices.
- If a video has no subtitle inside at all, the voices are used for everything.

## Library

Pick a title on the left. For a season you can press one or more episodes, and everything below is then only for those; green ones are clean, yellow ones aren't, and it says why. Under **All**, tick what you want and press Start. The other lists only show what they are for, and **More tools** opens the same title under All. Titles with an issue come first. On a phone, a title opens right in the list.

### To do

| Group | What it has |
|---|---|
| Needs review | The app isn't sure and lets you decide: a subtitle that was found, adverts inside one that you have, with the exact lines, timing that isn't off by the same everywhere, or you have to say which of several Traditional tracks is Taiwanese |
| Manual download | Links that only a person may open, best first, and episodes to download again because another release of the season has Chinese inside. Drop the files there as they are |
| Wrong sound | Players start with a dub. Fix all only makes the original sound the default and removes nothing |
| Not searched | What was never searched for, if you switched that off in Settings, and built-in subtitles that aren't saved yet |
| Extra tracks | Titles with sound or subtitles that you don't need, unticked already. They do no harm, so they aren't counted |
| Errors | What went wrong, with a button to try again, and subtitles that are out of sync but couldn't be corrected right away |

**Not found** has what neither site has, with the day of the next try, and **Skipped** what you don't want to be asked about. The box for files under the list takes several files at once (zip, rar, 7z, srt, ass or sup) and finds out which title each one is for.

### Trim tracks

What is ticked is kept. Subtitles in files next to the video are listed as External; tick one to put it into the video as well, the file stays. The rest goes now or at a time you pick. A planned job waits while someone is watching, if Plex or Jellyfin is connected, and a video that someone is watching is never replaced. New videos can be trimmed right after the import, before their subtitles are looked at; that is off until you switch it on in Settings.

- **Sound:** every track in the original language stays, whatever its format, and can't be removed. English stays unless you untick it. Sonarr and Radarr tell the app the original language; for a title they don't know, no sound is suggested.
- **Subtitles:** English and Traditional Chinese stay. English with sound descriptions is extra if there is ordinary English as well, and so are tracks that only have the foreign-language parts. A track without a label stays. The others are hidden until you ask for them, and you can keep any of them.
- **How:** the app writes a new file next to the old one, compares the picture and every track that stays with the original, and only then replaces it. If anything differs, or there isn't room for a second copy, the original stays as it was. **What was removed can't be brought back.** A torrent that still uses the video keeps its own file.

### Find subtitle, or Subtitle found

It says which languages there are, and whether the Chinese was extracted from the video, is from r3sub or was uploaded by you. Below it stands what you can do, one at a time:

- **Clean up**, if there are adverts or the name of whoever made the subtitle inside. It shows the lines, each with a tick, and takes them out. It only knows fixed patterns, such as websites and "translated by", and doesn't guess. The name of the translator after the last line stays.
- **Search again**. If there is Chinese already, that stays until you choose another one, and the search goes on with subtitles that you didn't have yet.
- **Upload to replace**. Drop a file, or several for a season, and press Start. If a file fits it takes the place of the old one right away, if it doesn't the old one stays, and if it isn't clear you have a look at it.

### Fix timing automatically

On Blu-rays, a line appears 0 to 0.25 s before somebody says it. A subtitle in that range is right, and **the app never touches it**. One that is clearly outside is moved as a whole, to 0.15 s before the voices. That goes for every download when it is added, and for what is there already if you tick this or press **Check all timing** on the Settings page, which takes hours. Every correction can be undone in History.

- **How:** the app listens to ten pieces of two minutes and only looks at lines that come after a silence, because nothing else tells when a line should start. Averaged over many lines, the voices begin at one clear moment, while music and noise cancel out. That is exact to about 0.05 s and mostly takes less than a minute, for a large 4K film a few. Whether an episode has other ad breaks shows the subtitle inside the video, without any listening. That one isn't used for the exact timing, because it is often half a second early itself.
- **What isn't off by the same everywhere** waits for you in To do, under Needs review. If the pieces don't agree, or an episode has nothing inside to compare with, the app listens to all of it first.
  - **Different ad breaks:** every part with how far off it is. Change the amounts if you like, and press Adjust.
  - **Timing drift:** the same for a film, which has no ad breaks. Its subtitle is from another edition and slowly runs ahead or behind. Find another looks for one that fits, and if there is none, you can adjust it.
  - **Another speed:** a drift that isn't one of the usual frame rates. Those (25, 24 and 23.976 fps) are corrected by themselves.
  - **Timing unclear:** too few lines, or voices that can't be told apart from the rest. Nothing is changed, and you can move it yourself. A new download is only moved then if it is more than 0.6 s away from the subtitle inside the video.
- **Chinese that came with the video** is never moved by itself, and Check all timing leaves it out. If you tick it for a title, the app measures it and lets you decide.
- If a video is replaced by another one with the same name, its built-in subtitles are saved again, and one that was added is checked once by itself.
- What you left as it is, or took back, isn't asked about again. Checking everything once more only looks at files that changed.
- **Or adjust it yourself**, if you saw that a Chinese subtitle is early or late: choose how many seconds, and press Start. It moves the whole file by the same amount.

## Install

The page has no login, so keep it inside your own network.

The media folder must hold `movies` and `tv`. The container runs as nobody:users (99:100), as usual on Unraid, and that user must be able to write to the config folder and next to the videos.

```sh
mkdir -p /path/to/config && chown 99:100 /path/to/config
docker run -d --name zhanter -p 7790:7790 \
  --read-only --tmpfs /tmp:rw,size=512m,mode=1777 --cap-drop ALL --security-opt no-new-privileges --memory 2g \
  -e TZ=Asia/Taipei \
  -v /path/to/config:/config \
  -v /path/to/media:/media \
  ghcr.io/tim80732/zhanter:latest
```

If you had it as Subtitle Scraper, stop that container and give the new one the same config folder.

On Unraid, use the template in [`unraid/`](unraid/zhanter.xml). With several servers, run one container on each: every one works on its own disks and has its own page and settings.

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

## The LLM

Optional. Any OpenAI-compatible API with a model that can see pictures works, also one on your own computer. It has two jobs:

- **Unclear picture tracks:** it gets eight pictures and copies their text. The characters in that text and the LLM's own answer have to agree. If it isn't sure after three looks, the label stays as it is, and History says so.
- **Downloads whose timing fits:** it gets up to 16 moments with the built-in line and the Chinese line, translates each and says whether they mean the same. At least three in four have to. It also notices mainland wording in Traditional characters; then another subtitle that fits goes first, if there is one. Without a built-in subtitle, it only checks that nothing speaks against the title.

If it doesn't answer, the app tries again every 15 minutes. Without an LLM, the app shows you the pictures and the choices.

Whether ordinary written Chinese is from Taiwan or Hong Kong can't be told reliably, so a single Traditional track is simply labelled "Chinese (Traditional)".

## Your own agent

Optional. If you have an agent that can be started through a webhook, every link for a manual download gets a button that sends it there. The app only sends the link; what the agent does with it is up to you, and so are the rules of the site. The app can't see what your agent does, but it shows when a file for that link comes in through `/api/drop`, and whether it fits. The same episode can't be sent twice meanwhile; after 30 minutes without a file you can send it again. On the Settings page you give it a name, an address, a secret and your own prompt, in which `{title}`, `{episodes}`, `{downloadlink}` and `{version}` are filled in.

It gets a `POST` with JSON: `event_type` is `subtitles`, `prompt` is your text, and `title`, `episodes`, `downloadlink` and `version` are there by themselves as well. **Save and test** sends `event_type` `test`, which your agent should ignore. With a secret, `X-Webhook-Signature-V2` has the HMAC-SHA256, in hex, of the number in `X-Webhook-Timestamp`, a dot and the body.

## For other programs

An assistant on your network can see what is pending and hand in files. Like the page, this has no login.

| Request | Answer |
|---|---|
| `GET /api/pending` | The titles that need a download by a person: missing episodes, links (best first), other links, and which release has Chinese inside |
| `POST /api/drop?name=FILE` with the file as body and the header `X-Scraper: 1` | `{"drop": 12}`. srt, ass, sup, zip, rar or 7z |
| `GET /api/drop?id=12` | `done`, and for each title a `state` (`busy`, `added`, `look`, `ask` or `problem`) with the reason in words |

## Limits

- r3sub gets one request every 5 seconds, openly as this app. If it asks for a break, the app waits. SubHD's search page is read when r3sub has nothing good, one page every 6 seconds, and the list of files on the pages of the best results, so that you aren't sent to a file from Hong Kong; its download pages are never opened, because the site asks programs to stay out of them. If r3sub only lets browsers in, the app waits too, unless FlareSolverr is set up on the Settings page: then FlareSolverr's browser opens that page once, and the app goes on with its cookies and browser name, at the same pace. Cloudflare ties those cookies to your internet address, so use a FlareSolverr on the same connection as the app, not behind a VPN the app doesn't use. Subtitles belong to their makers, so only download what you may use.
- Labels can only be corrected in `.mkv` files, and only those can be trimmed.
- Without any subtitle in the video, timing is compared with the sound, in English if the video has that. That takes one full read of the video, and only happens when a download has something for it. If there is one, a few minutes of sound are read to check it.
- A downloaded PGS gets an empty entry at 0:00, because Plex otherwise shows it too early when it converts the video.

## Licence

[MIT](LICENSE). The image also contains Alpine Linux, Python, NumPy, FFmpeg, libarchive and MKVToolNix, each under its own licence.
