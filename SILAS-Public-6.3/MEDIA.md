# Phase 6.2 · Roku and YouTube

## Update

Download **SILAS-Phase6.2-Windows.zip**, extract to a new permanent directory, close SILAS, and double-click **Launch SILAS.cmd**. Keep the previous release folder. The launcher uses the existing shared Windows data folder and backs up supported state before switching releases. The same iPhone installation connects at its existing address with its previous pairing and CA. For rollback, close SILAS and run **Roll back SILAS.cmd** in the shared data folder, then use the shared launcher. [Mobile setup and rollback](MOBILE.md)

## Roku navigation

- Use **Scroll down three times**, **Move right twice**, **Select that**, **Pause the video**, or **Turn the volume up five notches**. The existing Roku device restrictions, state checks, pacing, and remote features still apply.
- **What's playing right now?** reports playback state, position, and duration when the app exposes them. **Stop / cancel** on the phone and **Stop / cancel** on Windows also cancel remaining steps at request boundaries. A request already sent may finish.
- **Roku settings** shows connectivity details and can rediscover the enrolled television after an address change. The host serializes Roku requests. The existing Fast TV Start and firmware limitations apply. [Roku setup](ROKU.md)

## YouTube on Roku

| Approach | Availability |
| --- | --- |
| App launch and remote navigation | SILAS resolves the installed YouTube app through Roku’s own app list. Use **Open YouTube on the TV**, standard remote commands, or **Pause YouTube** when the TV reports its playback state. |
| Assisted search | Say **Search YouTube for _query_**. Open the YouTube Search keyboard on the TV, then say **keyboard ready** within two minutes. SILAS checks that YouTube is still the foreground app before sending the paced text. If results do not appear, submit the search on the TV and select the result yourself. Text acceptance alone does not verify the screen or search results. |
| Public content discovery | **Play _title_ by _artist_ on the TV** uses YouTube source links returned by existing web research and checks the title and artist. Ambiguous matches are offered as links. **Find the YouTube channel _name_** and **Play the latest video from _channel_** can return links or prepare a search. A link from search does not establish the latest upload. |
| Direct video launch | Experimental, off by default. Set `SILAS_ROKU_YOUTUBE_DEEP_LINK=1` in the host’s existing `.env` to try the documented Roku short-form link format with a validated exact video ID. An HTTP success is only request acceptance. SILAS reports confirmed playback only if the matching app, content ID, and playing state come back. YouTube support on this TCL firmware requires a field check. |
| Second-screen and playlists | Use the returned YouTube link with Google’s supported Cast controls on a compatible device. TV-code linking uses the official phone or tablet app. Automated Cast, playlist deep links, and private playlist discovery are unavailable in SILAS. |
| UI-tree inspection, next and restart | Roku SDK inspection is developer-oriented and cannot be relied on for production YouTube. The keyboard flow uses user confirmation. Use YouTube’s own player controls for next and restart. |

Optional host settings are `SILAS_MEDIA_DESTINATION=tv` to prefer TV playback for eligible ambiguous media commands, and `SILAS_ROKU_MEDIA_KEY_DELAY=0.12` to control assisted keyboard pacing in seconds. The default destination is `computer`. Explicit **on the TV** requests stay on the Roku path, even when playback needs assistance. Use **on the laptop** or **on YouTube Music** for the computer. Phone interaction audio is independent of media destination.

Official references are [Roku ECP](https://developer.roku.com/dev/docs/external-control-api), [Roku SDK queries](https://developer.roku.com/dev/docs/rsg-sdk-standing-docs-advanced-rk-ecp), [Roku deep linking](https://developer.roku.com/dev/docs/implementing-deep-linking), and [YouTube casting and TV-code pairing](https://support.google.com/youtube/answer/7640706?co=GENIE.Platform%3DDesktop).

## Favorites

Use **Media favorites** on Windows to add, edit, rename, or remove a link or app. Desktop and paired mobile clients share the library through the SILAS data folder. For example:

- **Save https://www.youtube.com/playlist?list=PL0123456789ab as my cleaning playlist on tv**
- **Save app: Netflix as my movie shortcut on tv**
- **Show me my saved playlists**
- **Play my cleaning playlist on the TV**
- **Forget my cleaning playlist**

When this conversation already has an exact media reference, **Remember this playlist as my cleaning playlist** can save it. A Roku app being open does not identify a playlist or video. URLs are validated and stored in canonical form without account or tracking parameters.

## Physical checks

Automated tests use mocked Roku and research responses, temporary SQLite data, and an authenticated HTTPS integration test. On the TCL TV, check directional sequences, pause/resume, keyboard text and submission, then try an exact public video link if experimental launch is enabled. Confirm the actual title playing and note any discrepancy with Roku’s reported state. Repeat search from the already-paired iPhone. Check standby recovery and rediscovery on the real network before relying on them.
