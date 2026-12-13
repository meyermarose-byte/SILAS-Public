# Phase 6.3 Roku diagnostics and repair

## Run a direct key test

On Windows, open **Roku settings**, select **Direct Roku key**, and click **Send direct key and compare state**. No model, speech recognition, command parser, or automatic wake sequence is involved. For a literal keyboard test, open the YouTube Search keyboard with your physical remote, choose **Literal character**, and enter one harmless character.

Record the active app, the visible result, the POST count, and the HTTP status and timing for each endpoint. The report lists device state before and after where Roku reports it. For input text it redacts the character. A status such as HTTP 204 confirms that Roku accepted the request. Use the visible TV result to check whether the app acted on it.

1. On Roku Home, test Up, Down, Left, Right, Select and Back individually.
2. Open YouTube, then repeat the same tests in a safe navigation screen. The path is the same `/keypress/<key>` in both contexts. If HTTP succeeds and only YouTube ignores the key, record the screen and firmware version. That points toward app behavior or focus, though the HTTP result alone cannot establish the cause.
3. In a playing video, try **Play / pause** once and compare visible playback and reported state. Use **Pause the video** and **Resume playback** for state-checked requests. SILAS sends at most one toggle for each request. Next and restart remain unavailable through the YouTube adapter.
4. At a safe volume, test **Volume up** with count 3, then say “Turn the volume up three notches.” Check the endpoint and number of POST attempts. The command sends exactly three paced VolumeUp requests when Roku accepts all three. An error stops the sequence without replay. An observed TV volume increment can differ from the number of requests.
5. With a screensaver active, issue a normal command through SILAS. It sends one Back to dismiss a screensaver reported by Roku, then checks that the screensaver cleared and the previous app is still active when identifiable. For a reachable Roku TV reporting standby it sends PowerOn and waits for reported awake state. If it cannot confirm recovery, it withholds the original action. A TV that is offline still needs its physical remote or working Fast TV Start.

## YouTube

Say **Search YouTube for …**. Open YouTube’s Search keyboard on the TV and say or type **keyboard ready** within two minutes. This manual step does not automatically open the Windows microphone. SILAS verifies the app before typing. If YouTube ignores literal keys or does not submit the text, use the **Open YouTube search for manual Cast** link in SILAS. Select the video and use YouTube’s official Cast controls with a compatible device. TV-code pairing is available through YouTube’s official phone or tablet app. SILAS does not automate pairing or Cast. [Roku ECP keys](https://developer.roku.com/dev/docs/external-control-api) · [YouTube Cast and TV code](https://support.google.com/youtube/answer/7640706?co=GENIE.Platform%3DDesktop)

Direct video launch stays experimental and off by default. Direct playlist launch, app UI-tree inspection for production YouTube, and reliable YouTube skip/restart are unavailable.

## Offline favorites

Save an explicit YouTube URL as a named favorite, **Show me my saved playlists**, **Show my _name_ link**, and **Forget my _name_** work without a connected Roku. **Media favorites** in the Windows app also lets you edit, rename, or delete entries. Favorites use the shared SQLite data folder even if conversation memory is disabled. Retrieving a saved link is independent of whether a TV can play it.

## Validation scope

Unit tests cover command counts and bounds. Mocked protocol tests cover screensaver and standby transitions, timeout without replay, direct request reports, and YouTube keyboard behavior. SQLite tests cover offline save, retrieval, rename, restart and deletion. Paired HTTPS tests cover the mobile path. The Phase 6.2 results came from physical beta testing. Phase 6.3 itself has not been tested on the user's TCL TV. Use the checklist above for actual-device verification.
