# tvhub

A personal hub that controls the TV, keeps a film library, diary and playlists in step with Letterboxd, and recommends what to watch.

## Language

### Databases

**Live database**:
The database the app, the phone and every command use by default: Turso when it is configured, otherwise the local database file.
_Avoid_: prod, production, real database, remote database

**Sandbox**:
A separate local database file for trying commands without touching the **Live database**; it is never synced anywhere.
_Avoid_: local database, test database, scratch database

### Library

**Film**:
A feature film tvhub knows about, recognised by any of its TMDB, Letterboxd or JustWatch ids.
_Avoid_: movie, title

**Diary entry**:
A dated record that I watched a **Film**, with an optional rating, review, like and tags, kept in step with Letterboxd.
_Avoid_: log, watch, review

**Seen film**:
A **Film** I have watched at some point but have no **Diary entry** for.
_Avoid_: watched film

**Seen session**:
A round of suggested **Films** where I say which ones I have seen, to fill in what tvhub knows I've watched.
_Avoid_: quiz, survey

**Playlist**:
An ordered list of **Films** I keep, locally or from Letterboxd.
_Avoid_: list, collection

**Watchlist**:
The **Playlist** of **Films** I want to watch.
_Avoid_: want list, wants

### Watching

**Service**:
A streaming service with a Roku app, such as Tubi, Crave or TOU.TV.
_Avoid_: provider, channel, app

**Subscribed service**:
A **Service** I can watch on.

**Offer**:
A **Service**'s way to watch a **Film**: stream, rent or buy, as JustWatch reports it.
_Avoid_: availability, listing

**Plan**:
How tvhub starts one **Film** on one **Service**'s Roku app: which app, which deep link, and what to press after it opens.
_Avoid_: launch recipe, route

**Play session**:
One time a **Film** is started on the TV, from launch until it is logged, closed, or left unfinished.
_Avoid_: session (alone), playback

**Continue watching**:
The most recent **Play sessions** left unfinished, offered to resume.
_Avoid_: in progress, resume list

### Recommendations

**Recommendation set**:
The **Films** the Recommended screen shows together, one **Card** each.
_Avoid_: chunk, batch, page

**Card**:
One **Film** in a **Recommendation set**, with the reason it was picked and the **Subscribed services** that offer it.
_Avoid_: item, pick

**Pool**:
**Films** already checked and ranked, waiting to be shown in a **Recommendation set**.
_Avoid_: queue, backlog

**Refill**:
Finding, checking and ranking new **Films** for the **Pool**.
_Avoid_: refresh, rebuild

**Mood**:
A prompt that steers **Recommendation sets** until I clear it, or only for the next set.
_Avoid_: filter, theme

**Slot**:
The kind of pick a **Card** fills: New, Gem or Classic.
_Avoid_: category, bucket

**Exclusion**:
A **Film** kept out of **Recommendation sets** for a while: for good after Seen or Not interested, for a cool-down after Maybe later, and briefly after it was shown.
_Avoid_: blacklist, hidden film

**Similar film**:
A **Film** close to another by crowd ratings or content, shown under "If you liked".
_Avoid_: neighbour, related film
