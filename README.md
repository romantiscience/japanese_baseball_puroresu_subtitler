# Chinese / Japanese Sports English Subtitler

Turns a **Japanese or Chinese sports broadcast** into English subtitles that keep the timing,
the register and — most of all — the vocabulary. Sport modes are **baseball** and **pro
wrestling** (Japanese) and **football** and **basketball** (Chinese), each with its own style
guide and its own dictionary, so 送りバント becomes *sacrifice bunt* and 挡拆 becomes
*pick-and-roll* instead of a plausible-sounding guess.

It ships with **dictionaries** (beta, updated continuously — see
[Dictionaries](#dictionaries-beta)), runs on your own PC, and tells you which lines a human
should look at.

---

## Why this exists — the long and the locked

A Japanese baseball broadcast is three and a half hours long. The season is 143 games. The
summer Koshien tournament puts 49 schools on national television in fifteen days. Chinese
basketball runs 46 rounds of regular season before the playoffs even start, and a Wrestle
Kingdom card is five hours of talking. This is an enormous amount of sport, and almost all of
the words around it exist only in Japanese or Chinese.

The commentary itself is not "beginner language". Two voices overlap — the play-by-play caller
fires in fragments while the colour commentator explains, jokes, argues with the umpire and
drops in vocabulary the audience is simply assumed to know: pitch names, move names, years of
in-jokes, the fan chants, the ritual phrases. Nothing about it is designed to be understood by
someone outside the language, and no transcript is ever published.

Subtitling it by hand is priced per minute and does not amortise: sports commentary has no
translation memory, because every line is new. So an archive of 400 puroresu shows, twenty
years of NPB, a CBA season, or a single Koshien summer stays locked to anyone who does not
speak the language — not through secrecy, but through cost and sheer length.

This project attacks both halves of that problem. The length problem is automation: a speech
model runs on your own machine, at your own pace, over as many hours as you have. The
vocabulary problem is the dictionary: the terms a fandom uses are pinned once, in a CSV, and
every episode after that inherits the same rendering. What is left is the part only a human
can do — reading the output and fixing the nuance — which the quality report points at
directly.

## What it does, step by step

1. **Gets the audio.** FFmpeg takes the sound out of your video and converts it to a
   small mono WAV file.
2. **Writes down the commentary.** A speech model runs on your own PC and produces a
   Japanese or Chinese transcript with timestamps. Japanese defaults to Kotoba-Whisper;
   Chinese defaults to Whisper large-v3 (Kotoba only speaks Japanese).
3. **(Optional) makes the source readable.** A cleanup pass rewrites the Japanese/Chinese
   into proper subtitles in its own language first — merged fragments, added punctuation,
   corrected mis-heard names — and keeps the untouched transcript. Translating from that
   cleaned text measurably improves English, and the cleaned file can be delivered on its own
   or as a bilingual track.
4. **Translates it.** The transcript text is sent to a translation provider you choose
   (DeepSeek by default). It produces English that reads like sports commentary —
   it fills in the subjects Japanese leaves out and keeps the energy.
5. **Uses the sport's vocabulary.** Each mode has its own style guide and a CSV
   dictionary, so 送りバント becomes *sacrifice bunt* rather than a literal guess.
6. **Makes it readable.** Lines are wrapped to two rows, reading speed is capped,
   overlaps are removed, and tiny fragments are merged.
7. **Checks itself.** A quality report lists leftover Japanese, overlapping cues,
   lines that are too fast to read, and repeated text, with a 0–100 score.
8. **Optionally looks at the video.** If a line depends on what physically happened,
   it can grab a still frame and let a vision model decide. Off unless you turn it on.
9. **Exports.** `.en.srt`, `.en.vtt`, `.en.ass`, the source-language `.ja.srt` / `.zh.srt`
   plus its `.raw.srt`, an optional bilingual `.bilingual.srt`, and the reports.

```mermaid
flowchart TD
    A["Video or audio"] --> B["FFmpeg: audio to WAV"]
    B --> C["Speech model: Japanese or Chinese transcript"]
    S["Or an existing subtitle file"] --> D["Timed source-language lines"]
    C --> D
    G["Sport mode and CSV dictionary"] --> D
    D -. optional .-> K["Cleanup pass: readable source text"]
    K --> E["Translation and rewriting"]
    D --> E
    E --> F["Timing, line wrapping, quality report"]
    E -. flagged lines only .-> V["Optional still-frame check"]
    F --> X["SRT, VTT, ASS and reports"]
    V --> X
```

---

## The leagues and fandoms it is built for

Four modes, four very different vocabularies. The dictionaries were built around what these
leagues actually say on air, and the [subtitle hub](docs/subtitle-hub.html) tracks which of
them have a dictionary and which have subtitle sets yet.

### Baseball — Japanese (NPB and the school game)

| Competition | Shape | Season |
|---|---|---|
| **NPB — Central & Pacific League** | 12 clubs, six per league, 143-game regular season, interleague play in May–June | Mar–Oct |
| **Climax Series + Japan Series** | two-stage postseason, then the best-of-seven championship | Oct–Nov |
| **Koshien — spring invitational (センバツ)** | 32 invited schools | March |
| **Koshien — summer championship (選手権)** | 49 schools out of ~3,800 in the regional qualifiers | August |
| **Samurai Japan** | WBC, Premier12, Asian baseball | March / November |
| **Farm and independents** | Eastern & Western Leagues (二軍), BC League, Shikoku Island League, industrial league | Apr–Oct |

The fandom is where the vocabulary lives: brass bands and 応援団 in the outfield stands, jet
balloons released at the seventh-inning stretch, megaphone-led chants (応援歌) that every
player has their own version of, the ヒーローインタビュー ritual after the game, and the
Koshien mythology that makes a high-school tournament a national event. A subtitle that
renders 応援歌 as "cheer song" is correct and still misses what it is; the dictionary keeps
these terms close to what English-language baseball culture would call them.

### Football — Chinese (CSL and the national team)

| Competition | Shape | Season |
|---|---|---|
| **CSL — Chinese Super League** | 16 clubs, 30 rounds, promotion and relegation with League One | Mar–Nov |
| **China League One / League Two** | professional tiers below the CSL | Mar–Nov |
| **Chinese FA Cup (足协杯)** | knockout cup, lower-division clubs enter the early rounds | May–Dec |
| **AFC Champions League / AFC Cup** | Chinese clubs' continental fixtures | Sep–May |
| **China national team** | AFC Asian Cup, World Cup qualifiers, East Asian Championship | international windows |

The fandom is intensely local and intensely online: 球迷协会 supporter groups with their own
drums and banners, city derbies that dominate the season (上海德比, 京沪德比), 主场 pressure
that Chinese commentary treats as a real tactical factor, and a live-blog culture that
produces the same shorthand the commentators use.

### Basketball — Chinese (CBA and the national team)

| Competition | Shape | Season |
|---|---|---|
| **CBA — Chinese Basketball Association** | 20 clubs, 46-round regular season, playoffs for the top 12 (best-of-3, 3, 5, 7) | Oct–May |
| **CBA Club Cup (俱乐部杯)** | in-season cup competition between league rounds | Nov–Feb |
| **CBA All-Star Weekend** | All-Star game, slam-dunk and three-point contests, Rising Stars | Feb–Mar |
| **CBA Draft (选秀)** | annual draft, first overall pick is 状元 | July |
| **China national team** | FIBA Asia Cup, Asian Games, World Cup and Olympic qualifiers | Jun–Sep |

CBA commentary is the densest of the four: play-by-play, statistics and tactical explanation
all overlap, and the numbers never stop (score, clock, shot clock, foul count). The fandom
argues about 外援 quotas, all-domestic lineups (全华班), and dynasties — 辽粤大战 between
Liaoning and Guangdong is the league's defining rivalry — and its slang (一波流, 打铁, 空切)
is exactly what a literal translator gets wrong.

### Pro wrestling — Japanese (puroresu)

| Promotion | Shape | Calendar |
|---|---|---|
| **NJPW (新日本プロレス)** | Wrestle Kingdom at the Tokyo Dome, New Japan Cup, Best of the Super Juniors, G1 Climax, World Tag League | Jan–Dec |
| **AJPW (全日本プロレス)** | Champion Carnival, Ōdō Tournament | Jan–Dec |
| **NOAH (プロレスリング・ノア)** | N-1 Victory, Destiny | Jan–Dec |
| **Stardom (スターダム)** | joshi promotion: 5★Star Grand Prix, Cinderella Tournament | Jan–Dec |
| **DDT / Dragon Gate / Big Japan** | smaller promotions with their own vocabulary and comedy registers | Jan–Dec |

Puroresu is the hardest dictionary problem of the four and the one with the least public
reference material: move names are inconsistent between promotions, fan wikis contradict each
other, and English-language coverage invents its own names. The fandom speaks in 団体
(promotion) allegiances, 興行 (the show as a business), 煽り (the call-and-response with the
crowd), 場外乱闘, エース and ガイジン — a register that English wrestling coverage translates
only partially. See [Books we are looking for](#books-we-are-looking-for) if you can help.

---

## Subtitle hub

**[docs/subtitle-hub.html](docs/subtitle-hub.html)** is the index of what exists: one table per
sport, listing the leagues and promotions above, when their season runs, whether a dictionary
is available for that competition, and a slot to link the external host that holds the
subtitle file. It is a plain static page — no server needed, no build step — so it can be
updated as a one-line pull request.

| Baseball (Japanese) | Season | Dictionary | Subtitles |
|---|---|---|---|
| NPB — Central League | Mar–Oct | available | not yet |
| NPB — Pacific League | Mar–Oct | available | not yet |
| Koshien (high school) | Aug | partly | not yet |
| Samurai Japan / WBC | Mar (WBC years) | available | not yet |

The same layout covers CSL, China League One, the FA Cup, AFC competitions and the national
team; CBA, its playoffs and the national team; and NJPW, AJPW, NOAH and Stardom.

**"Available" means a dictionary exists in this repository.** "Subtitles" means a
community-made English subtitle file for that competition is linked — none are yet, and the
page says so rather than pretending otherwise. To contribute: add one row and one link, point
at the host that actually serves the file, and do not link anything you do not have the right
to share.

---

## Dictionaries (beta)

**The tool ships with dictionaries** — one per sport plus a shared broadcast list per language.
They are **beta**: continuously updated, still missing terms, and honest about it. Nothing here
is an official league list; entries are only added after a human checks them against a second
source.

| | |
|---|---|
| **Total entries** | **2,564 rows** across 7 files |
| **Unique source terms** | **2,214** (the rest are cross-file duplicates that resolve by priority) |
| **Last updated** | **2 December 2026** |
| **Status** | beta — see [what is still weak](#what-is-still-weak) |

### What ships

| File | Rows | Direction | Priority bands | Covers |
|---|---|---|---|---|
| `baseball_glossary.csv` | 584 | Japanese → English | 120 names/clubs, 110 core, 100 commentary | curated core: pitching, batting, fielding, rules, NPB clubs, players |
| `baseball_ja_en_full.csv` | 617 | Japanese → English | 100 | broad sweep of Kelly (2018) + Mazii's 230-word list |
| `wrestling_glossary.csv` | 168 | Japanese → English | 110 | moves, match state, roles |
| `shared_glossary.csv` | 77 | Japanese → English | 100 | broadcast and commentary words any sport uses |
| `basketball_zh_en.csv` | 902 | Chinese → English | 120 clubs/people, 110 core, 100 colour | CBA + NBA: shots, defence, rules, stats, league, 20 clubs, players |
| `football_zh_en.csv` | 126 | Chinese → English | 110 | CSL/AFC: positions, set pieces, fouls, match state |
| `shared_zh_en.csv` | 90 | Chinese → English | 100 | broadcast and commentary words any sport uses |

Merged per mode (what the translator actually loads):

| Mode | Terms | Files |
|---|---|---|
| `baseball` | **1,018** | shared + core + full |
| `basketball_zh` | **947** | shared_zh + basketball |
| `pro_wrestling` | **242** | shared + wrestling |
| `football_zh` | **203** | shared_zh + football |
| `generic` | 77 | shared |

Two files for baseball on purpose: the **core** is hand-curated and wins on priority, the
**full** file keeps breadth. Where they disagree the core overrides — ベストナイン is
*Best Nine*, not "each position"; 継投 is *the bullpen sequence*, not "pitching rotation";
シュート is *shuuto*, not "sinker".

### Breakdown: baseball core (584)

| Section | Terms | | Section | Terms |
|---|---|---|---|---|
| Pitching and pitch types | 87 | | Competitions and season | 57 |
| Batting | 88 | | Statistics | 54 |
| Fielding | 44 | | Count, inning and game state | 42 |
| Positions, roles and bench | 36 | | Broadcast and commentary | 40 |
| Baserunning | 26 | | Players and managers | 40 |
| Rules and umpiring | 25 | | NPB clubs | 36 |
| | | | Major League references | 13 |

588 section entries; four terms are listed in two sections, so the file ships **584 rows**.

### Breakdown: baseball full (617)

| Source | Candidates | What it contributes |
|---|---|---|
| William W. Kelly, *A Japanese-English Glossary of Terms in Japanese Baseball* (2018 revision) | 620 | the long tail: strategy, training, injuries, stadium, front office |
| Mazii, *Japanese Baseball Vocabulary: 230+ Essential Words* | 176 | modern textbook vocabulary, already subtitle-shaped |
| MLB名鑑 (MLB用語) | 2 | a few MLB-specific coinages |

After de-duplication and filtering, 617 rows ship.

Kelly writes romanised spellings that no broadcast or recogniser produces (ピチャー,
キャチャー, ベストナイヌ, ラニングホーマ); those are normalised to ピッチャー, キャッチャー,
ベストナイン, ランニングホームラン, because a dictionary keyed on the wrong spelling never
fires. 154 rows were deliberately dropped: the press-corps and corporate-accounting sections,
beat-reporter slang, template lines, and glosses the PDF's line wrapping left in fragments.

### Breakdown: basketball (902)

| Section | Terms | | Section | Terms |
|---|---|---|---|---|
| League and season (CBA) | 115 | | Court and equipment | 47 |
| Shots and scoring | 94 | | Game flow and score | 45 |
| CBA clubs | 85 | | Defence | 44 |
| Rules, fouls and violations | 79 | | Statistics | 43 |
| Offence and set plays | 71 | | Ball handling and passing | 40 |
| Positions, people and roles | 70 | | Broadcast and commentary | 19 |
| People (players, coaches) | 66 | | Rebounding | 14 |
| NBA clubs | 64 | | National team | 7 |

903 section entries; one duplicate is merged at build time, so the file ships **902 rows**.

The CBA club block is keyed on the league's own current naming (辽宁本钢, 广东东阳光,
北京控股, 浙江浙商证券…), so sponsor-season names resolve to the right English club rather
than to a guess. Sources: the CBA official site and its league encyclopedia, a 307-term
bilingual term table, WolfUp's 234-noun index and 48-entry stat dictionary, HoopLab's tagged
dictionary, the Mazii and 埃森美語 bilingual lists, and 百度百科's 篮球术语.

### Format and how the dictionary is used

One row per term:

```csv
source,target,notes,priority
大谷翔平,Shohei Ohtani,official spelling,200
```

- `source` — the Japanese/Chinese term as the recogniser will produce it (standard
  orthography, not a romanised spelling that never appears on air).
- `target` — the English you want the subtitle to say.
- `notes` — short human note; it also reaches the translation prompt, so keep it to a
  disambiguation, not an essay.
- `priority` — higher wins when two files disagree. Bundled bands: **120** proper nouns
  (clubs, players, competitions), **110** core vocabulary, **100** colour and commentary;
  your own verified rows belong at **200**, unverified candidates at **50**.

The glossary is used three ways: to bias the speech recogniser, to pin the translator's terms,
and as instruction for the rewriting pass. A tried-and-true term stops being a per-show
expense. Approve corrections into a file with:

```bat
.venv\Scripts\python.exe -m jss glossary add dictionaries/my_terms.csv 切り返し "reversal"
```

### Rules that save you time

- **One sport per file.** Baseball and wrestling share words like 役割 with different meanings.
- **Names come from the club or league**, not from a generic vocabulary list.
- **Specific beats short:** 空振り三振 → *strikeout swinging* is useful; 三振 alone is not enough.
- **Chinese lines are narrower:** the Chinese modes use 18-character lines, because CJK
  glyphs are wide and the reading-speed limit is in characters, not words.
- **Keep it UTF-8 CSV**, and re-run with a fresh `work/` folder after big edits so the cache
  does not hide the change.

### How these lists were built

Every file follows the same process: harvest candidates from published bilingual sources,
then keep only entries a human verified against a second source and the way the term is
actually used in broadcast.

| Step | What happens |
|---|---|
| 1. Collect | read the published glossary or book, write candidates as `source,target` |
| 2. Verify | check a second independent source, or listen for the term in a real broadcast |
| 3. Normalise | choose one English spelling per concept; put the alternatives in `notes` |
| 4. Rank | `priority 200` for verified names/terms you will defend, `50` for unverified candidates |
| 5. Review | open a pull request that names the source in the `notes` column |

That is why these lists are conservative: a short correct dictionary beats a long wrong one,
because the translator is instructed to obey it.

### What is still weak

Beta means these gaps are known, not hidden:

- **Wrestling is the thinnest** (168 rows). Move names contradict each other across
  promotions, and the authoritative Japanese-English sources are print or out of print.
- **Broadcast colour phrases age fast.** Slang that was current five seasons ago already
  sounds wrong; 一波流 and 打铁 will need revisiting.
- **Player and coach names are a snapshot**, not a roster feed. Transfers, promising farm
  players and imports are missing.
- **Chinese rule vocabulary** (违体犯规, 取消比赛资格犯规) still follows FIBA wording rather
  than CBA bulletins in a few places.

### Sources, by sport

**Baseball (Japanese → English)**

| Source | Status |
|---|---|
| [William W. Kelly, *A Japanese-English glossary of baseball terms*](http://professional.wwkelly.net/ht/glossary/) | parsed in full — the backbone of the full list |
| [Mazii — Japanese baseball vocabulary](https://mazii.net/en-US/blog/vocab-japanese-baseball-vocabulary) | harvested; modern orthography |
| 『野球の英語小辞典』 (黒川省三, 創元社 2002) | scanned copy in hand; its OCR text layer is too damaged to mine, so it is used as a cross-check only |
| NPB and club official English pages | official romanisation of players, teams, ballparks |

**Football and basketball (Chinese → English)**

| Source | Status |
|---|---|
| CBA official site, CBA data site, league encyclopedia | club names, season format, awards, rules |
| 307-term bilingual basketball term table; WolfUp 234-noun index and 48-entry stat dictionary; HoopLab; Mazii; 埃森美語; 百度百科 篮球术语 | harvested and merged, conflicts resolved by hand |
| Official CSL / CBA / AFC English-language pages | team, competition and role names |
| Broadcast audio itself | final check for what commentators actually say |

**Pro wrestling (Japanese → English)** — weakest, contributions explicitly wanted.

| Source | Status |
|---|---|
| 『新日本プロレス英語入門』 (NJPW official English primer) | cover on file; text still wanted |
| [プロレス用語一覧 (Japanese Wikipedia)](https://ja.wikipedia.org/wiki/%E3%83%97%E3%83%AD%E3%83%AC%E3%82%B9%E7%94%A8%E8%AA%9E%E4%B8%80%E8%A6%A7) | breadth: named holds, strikes, match types |
| [プロレス用語の解説 — PW Movement](https://pwmovement.web.fc2.com/vocabulary/vocabulary_top.html) | what each term means in the ring |
| [Puroresu Project](https://www.puroresuproject.com/) | English fan terminology as actually used |
| Print move encyclopaedias, bilingual event programmes | the entries no website lists |

### Books we are looking for

These are the references that would move the dictionaries from beta to trustworthy. The covers
we already have are below so contributors can identify exactly which edition is wanted — **if
you own one, transcribing even a single chapter is a real contribution.**

| Cover | Reference | What it unlocks |
|---|---|---|
| <img src="pics/book-njpw-eigo-nyumon.jpg" width="150" alt="Cover of 新日本プロレス英語入門"> | 『新日本プロレス英語入門』 — NJPW's own English primer | the promotion's own English for moves and roles: the authority nothing online replaces |
| <img src="pics/book-puroresu-dic1.jpg" width="150" alt="Cover of a puroresu term dictionary"> | A puroresu term dictionary (cover scanned, edition not yet identified) | ring and match vocabulary; **tell us which edition this is**, or transcribe a chapter |
| <img src="pics/book-yakyu-eigo-shojiten.jpg" width="150" alt="Cover of 野球の英語小辞典"> | 『野球の英語小辞典』 黒川省三 (創元社, 2002) | MLB-broadcast English against Japanese terms — the register, not just the word |
| <img src="pics/book-lanqiu-dacidian.jpg" width="150" alt="Title page of 篮球大辞典"> | 『篮球大辞典』 钟添发 (人民体育出版社) — title page shown, the scan is Chinese-only | canonical Chinese definitions, so the target English stops drifting |
| *cover wanted* | NPB official English media guide / club yearbooks | official romanisation of every player, every season |
| *cover wanted* | CBA bilingual media guide; FIBA Official Interpretations (中英对照) | rule vocabulary as the league itself words it |
| *cover wanted* | 『最新野球規則』 (Japanese official rules) | precise wording for rule explanations |
| *cover wanted* | CSL / AFC bilingual media guides | club names, competition names, stage names |
| *cover wanted* | Print puroresu move encyclopaedias, bilingual event programmes | the move names no website lists |

**"Cover wanted" is itself a contribution.** A phone photo of the front cover is enough to
add it here for identification: drop it in [`pics/`](pics/) as `book-<slug>.jpg` and mention
the title in the pull request. Same for scans and transcriptions — cite the book and page in
the `notes` column and mark verified rows `priority 200`.

---

## What to install

Do these in a terminal. The folder in the commands is this project folder.

| Install | Needed for | Command |
|---|---|---|
| **Python 3.10+** | running everything | [python.org](https://www.python.org/downloads/windows/) — tick *Add python.exe to PATH*, then `python --version` |
| **requests** | talking to the translation APIs | `.venv\Scripts\python.exe -m pip install requests`<br>(slow/blocked network: add `-i https://pypi.tuna.tsinghua.edu.cn/simple`) |
| **FFmpeg** | any video or audio input | `winget install --id Gyan.FFmpeg -e`, then `ffmpeg -version` in a new window |
| **faster-whisper** | speech recognition (Japanese and Chinese) | `.venv\Scripts\python.exe -m pip install -r requirements-asr.txt` |
| **Kotoba-Whisper weights** | speech recognition | nothing to do — downloads (~750 MB) on first use |
| **A translation key** | English subtitles | [DeepSeek](https://platform.deepseek.com/api_keys) is the default; put it in `.env` |

Optional, depending on how you work:

| Install | Why you might want it |
|---|---|
| [DeepL API](https://www.deepl.com/pro-api) | a literal first draft before the rewrite (costs extra) |
| [Ollama](https://ollama.com/download) | fully local translation (`qwen3:8b`) and local frame checks (`qwen2.5vl:7b`), no keys |
| [CrispASR](https://github.com/CrispStrobe/CrispASR/releases/latest) | alternative recognisers: ReazonSpeech, Haas-ja, Whisper large-v3 |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | the human review pass — free, and the best of the bunch |

Older orchestrators such as pysubs2, the DeepL Python SDK, and `python-dotenv`
are **not** used: this app reads/writes subtitle files and `.env` itself, so there
is one dependency instead of four.

---

## Start it

Open **Command Prompt** or **PowerShell** in this folder and run:

```bat
cd /d C:\Users\Administrator\Documents\GitHub\Japan_Sports_Subtitler
.venv\Scripts\python.exe -m jss gui --port 7860
```

Then open:

- **http://127.0.0.1:7860/webgui.html** — the workspace: choose a file, sport, workflow, run it
- **http://127.0.0.1:7860/starthere.html** — setup checklist that lists what is still missing

Leave the terminal open; closing it stops the app. `Start.cmd` does the same thing
(create the environment, install `requests`, open the setup page) if you prefer
double-clicking.

`webgui.html` and `starthere.html` in the folder root are **just notices**: opened
directly they explain that the server must run first, and try to find it.

---

## Choose a workflow

| Workflow | Needs | Upside | Downside |
|---|---|---|---|
| **Kotoba-Whisper + DeepSeek** *(start here)* | faster-whisper, DeepSeek key | One model translates and rewrites in one pass; fixes dropped subjects; one key | Every line costs LLM tokens; it can smooth over a literal detail |
| Kotoba-Whisper + DeepL draft + DeepSeek edit | + DeepL key | DeepL pins meaning and terms, DeepSeek fixes flow | Two paid services, roughly double cost |
| Kotoba-Whisper + DeepL only | faster-whisper, DeepL key | Cheap and fast, literal wording | No rewrite: flat machine phrasing, no ambiguity flags |
| Local model (Ollama) | Ollama + a model | No keys, no cost, nothing leaves the PC | Weaker on Japanese jargon; slow on CPU |
| CrispASR Haas-ja + DeepSeek | CrispASR binary, DeepSeek key | Different recogniser; good on clean speech; hotword support | Manual install; strengths unproven on noisy arena audio |
| Custom | your choice | Try anything | No compatibility checks |

Every workflow can additionally be run with the **cleanup pass** switched on. It is a
separate, optional step: the source-language transcript is rewritten into readable
subtitles (fragments merged, punctuation restored, mis-heard names corrected) while the raw
transcript is preserved. English is then translated from the cleaned text. Switch the
translation steps off to get cleaned subtitles in the original language only; leave
**Bilingual file** on to get source and English stacked in one file.

The GUI also lets you swap the translation provider independently:

| Provider | Key variable | Notes |
|---|---|---|
| DeepSeek | `DEEPSEEK_API_KEY` | default; cheap and good at Japanese |
| Claude (Anthropic) | `ANTHROPIC_API_KEY` | via Anthropic's OpenAI-compatible endpoint; set the model, e.g. `claude-sonnet-4-5` |
| OpenAI | `OPENAI_API_KEY` | `gpt-4.1-mini` default in this app |
| Google Gemini | `GEMINI_API_KEY` | long context, strong Japanese |
| OpenRouter | `OPENROUTER_API_KEY` | one key, many models |
| Ollama / LM Studio | none | local servers on `localhost` |
| Custom | `CUSTOM_API_KEY` | any OpenAI-compatible URL; the key is never borrowed from another provider |

### Chinese audio: which model?

Kotoba-Whisper is Japanese-only, so Chinese modes default to **Whisper large-v3** through
faster-whisper: free, robust, but weak on punctuation — which is exactly why the cleanup
pass exists. If you want a Mandarin specialist, install the CrispASR binary and pick
**Dolphin** (dialects and Mandarin code-switching) or **Paraformer** (very fast, clean
broadcast audio). Compare them on one 3-minute clip; Mandarin commentary mixes in English
loanwords, and models differ a lot there.

The GUI refuses to run a Chinese mode with a Japanese-only model; if you force it, the
pre-flight check flags the mismatch.

### Which speech model?

Kotoba-Whisper v2.0 is the default because it is tuned for Japanese TV audio,
which is what sports commentary sounds like. On its own benchmark it beats
Whisper large-v3 on ReazonSpeech data (CER 11.6 vs 14.9) while being about 6x faster;
on clean read speech (JSUT) large-v3 is slightly ahead. If names or timings look
poor, try Haas-ja through CrispASR on the same 3-minute clip and compare by ear.
Cross-vendor benchmark numbers are not comparable, so test on your own show.

---

## Previewing subtitles over the video (offset problems)

The fastest way to catch bad lines and bad timing is to watch the recording with your
exported subtitle file laid on top, then nudge the timing.

| Tool | What it gives you |
|---|---|
| [VLC](https://www.videolan.org/vlc/) | drag the `.srt`/`.vtt` onto the video; `J`/`K` shift the subtitle delay while playing |
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | video panel, waveform, **Tools → Shift** for a constant offset, point-and-click sync for drift |
| [Globoplay](https://globoplay.io) | streams a video with an external subtitle track and lets you offset it in the browser |
| [DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve) | put the SRT on the timeline and judge reading speed against the picture |

If every cue is the same amount early/late, that is a constant offset, not a translation
problem: shift the whole file once rather than re-running the pipeline.

## Human review

Automation gets structure right, not nuance. Budget one review pass:

| Tool | Use | Cost |
|---|---|---|
| [Subtitle Edit](https://www.nikse.dk/subtitleedit) | open the SRT with the video, fix wording, nudge timings; built-in common-error fixes and CPS checks | free |
| [DaVinci Resolve](https://www.blackmagicdesign.com/products/davinciresolve) | burned-in QC over real footage | free tier |
| [Ollama](https://ollama.com/download) + `qwen2.5vl:7b` | when a line depends on what physically happened, let the model look at the frame | free, local |
| [Stellar](https://www.stellar.tools), [SubtitleNEXT](https://www.subtitlenext.com), [Spot](https://www.spotsoftware.nl), Ooona | what subtitling houses use: QC reports, spotting, style compliance | paid |
| [OmegaT](https://omegat.org) (free) / memoQ / Trados | translation memory and terminology review across episodes | free–paid |

Open `<name>.qc_report.md` first — it lists the exact cues worth your attention,
with timestamps.

---

## Contributing — the two things we need most

**1. Dictionary building.** This is the highest-value work in the project, and it does not need
any programming. Pick a sport, open its CSV, add rows, cite your source in `notes`.

- **Wrestling** needs the most: move names, match types, 煽り and 団体 vocabulary.
- **Names** are always wanted: current rosters, imports, coaches, farm players.
- **Colour phrases** that a native speaker would recognise as dated or wrong — that is a
  correction only a fan can make.

**2. Human review.** Run one broadcast you already know, open the QC report, fix what is
wrong, and open a PR with the corrected lines. Even ten fixed cues from one show is useful,
because corrections go into the dictionary and every later show inherits them.

How to send it:

| Want to contribute | Do this |
|---|---|
| A term or correction | one CSV row in a pull request, with the source in `notes` and `priority 200` if you are sure |
| A whole list | a new CSV in `dictionaries/private/` locally, or a PR that adds a file with a clear name |
| A book scan or cover photo | add it to `pics/` (covers as `book-<slug>.jpg`) and say what it is |
| A subtitle file for a league | add one row and one link to [docs/subtitle-hub.html](docs/subtitle-hub.html) |
| A bug in ASR/translation | open an issue with the mode, the workflow and two or three example cues |

Rules for pull requests: one topic per PR, name your source, keep the CSV UTF-8, and run
`.venv\Scripts\python.exe -m jss glossary lint <file>` before you push — it catches conflicting
duplicates and untranslated targets.

---

## Command line

```powershell
.\.venv\Scripts\python.exe -m jss doctor              # what is installed / missing
.\.venv\Scripts\python.exe -m jss run examples/baseball.srt --mode baseball --workflow kotoba_deepseek --out output
.\.venv\Scripts\python.exe -m jss run "D:\match.mp4" --mode pro_wrestling --out output
.\.venv\Scripts\python.exe -m jss glossary lint dictionaries/baseball_glossary.csv
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

macOS / Linux: `python3 -m venv .venv`, `source .venv/bin/activate`,
`pip install -r requirements.txt`, `cp .env.example .env`, then `python -m jss gui`.
Install FFmpeg and the speech engine separately.

---

## Things to know before trusting the output

- Machine translation of fast, overlapping commentary will always have errors. The tool
  narrows the problem; it does not replace review.
- The dictionaries are **beta**. They are continuously updated and will change under you;
  pin a copy in `dictionaries/private/` if you need a stable rendering for a series.
- Speaker labels are anonymous; the tool does not identify people.
- Frame checks see still images only, and only when you enable them.
- Cached files in `work/` are reused on purpose. After changing a dictionary or model,
  use a fresh work folder so the cache does not hide the change.
- The local server binds to 127.0.0.1 and rejects other hosts, but it can read files
  on this machine by design. Do not expose the port.

## Publishing

```powershell
git remote add origin YOUR_REPOSITORY_URL
git push -u origin main
```

Never commit `.env`, private dictionaries, recordings, or `work/`.
