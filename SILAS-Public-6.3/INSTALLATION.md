> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

# SILAS Phase 6.3

[Roku repair and field diagnostics](ROKU-REPAIR.md)

[Advanced Roku, YouTube, and media favorites](MEDIA.md)

Phase 6.1 centralizes Roku control for desktop and iPhone. See [Roku setup and the physical acceptance checklist](ROKU.md).

The iPhone companion runs on the same Windows SILAS host as the desktop app. [Install, pair, upgrade, or roll back](MOBILE.md). The Phase 5.4 desktop features and documentation follow.

# SILAS Phase 5.4

SILAS is a Windows x64 voice assistant with an amber mechanical iris, the local
Hey Silas wake model and the configured Fish Audio voice.

## Install, update, or roll back

1. Extract the full download into a writable Phase 5 folder. Keep the working
   Phase 4 folder for rollback.
2. Double-click **Launch SILAS.cmd**. On first launch it downloads a checked
   Python distribution and installs isolated dependencies. No administrator
   rights or PowerShell policy changes are required.
3. Select the working Phase 4 folder and approve importing its settings, or
   create settings and enter your Groq and Fish Audio keys locally. Phase 5
   writes to `%LOCALAPPDATA%\SILAS` by default. Set `SILAS_DATA_HOME` as an
   environment variable before launch to use a different data directory.
4. Start with a typed **Hello**. Then test hold-to-talk, **Hey Silas** on its own,
   and a command spoken after the acknowledgement. Close Phase 4 before using
   Phase 5 so the two apps don't compete for the microphone.

Updates can replace the Phase 5 app files in the same folder after you exit it.
The settings, memory, browser profile and optional persona override are outside
the app folder. Back up that private data directory with SILAS closed. To roll
back, close Phase 5 and launch the original Phase 4 shortcut. Phase 4 may still
need a supported Groq model if its original configuration uses a retired ID.

## Phase 5.4 upgrade and Chrome setup

Close SILAS, extract the patch to a writable folder and run
**Launch SILAS.cmd**. Existing settings and memory stay in the SILAS data
directory. Keep your previous launcher for rollback. If you use a custom
`SILAS_DATA_HOME`, keep the same location.

For playback in your already signed-in Chrome profile, use the optional
included extension:

1. In your existing SILAS settings file, set
   `SILAS_MUSIC_CHANNEL=chrome-extension`, restart SILAS, and say
   **Open YouTube Music**. This opens ordinary Chrome and creates
   `music-extension-key.txt` in your SILAS data directory.
2. In the Chrome profile where YouTube Music already works, open
   `chrome://extensions`, enable the extensions page’s developer mode, choose
   **Load unpacked**, and select the package’s **chrome-music** folder. This is
   a local unpacked extension. Managed Chrome policies may block installation.
3. Open the extension’s toolbar popup, paste the local pairing key from that
   text file, and select **Pair**. Refresh the YouTube Music tab. Keep the
   pairing key private.
4. Ask SILAS to play a song or playlist. If Chrome requires a click to start
   media, use the visible player and retry. SILAS reports an unconfirmed
   action when Chrome does not show the expected player state. For the most
   reliable result, keep one YouTube Music tab open in the paired profile.

The extension runs on `music.youtube.com` and sends paired player messages over
loopback only. It uses the normal Chrome session and does not need cookie,
credential, download, or browser debugging permissions. Selecting **Unpair**
or removing the extension disconnects it. Set the channel back to `msedge` or
`chrome` to use the previous dedicated browser.

“Open https://example.com” opens an ordinary public website without a redundant
prompt. `SILAS_CONFIRM_NAVIGATION=1` restores confirmation for all websites.
Model-selected and citation URLs retain confirmation, as do explicit routes
with potentially sensitive paths or parameters. Local and direct installer
links are blocked. Enable `SILAS_FIELD_LOG=1` for research attempt diagnostics.

## Upgrade from Phase 5.2

Close the old SILAS, extract Phase 5.3 to a writable folder, and run
**Launch SILAS.cmd**. It reads the existing app-data directory. Keep using the
same `SILAS_DATA_HOME` if you customised it. The Phase 5.2 launcher is available
for rollback.

For YouTube Music, say **Open YouTube Music**. In the SILAS-launched browser
window, click **Sign in** and complete Google's normal sign-in in that window.
Then try the requested track there once, accepting any normal playback prompt,
and retry the SILAS command. Keep the `music-profile` folder in the SILAS data
directory. It persists across restarts and upgrades. If the browser or account
blocks playback, SILAS reports that it could not confirm playback.

While SILAS is listening for a requested detail, use “never mind” or “that's
all” to end the clarification. A new request can also replace it. Set
`SILAS_FIELD_LOG=1` for redacted Groq HTTP error details during field testing.
The console can contain ordinary conversation, so keep those logs private.

## Upgrade from Phase 5.1

Close SILAS, extract Phase 5.2 to a writable folder, and run **Launch SILAS.cmd**.
The launcher reuses the current data directory. Keep your existing
`SILAS_DATA_HOME` if you set it. The earlier launcher can still be used for
rollback.

“Switch to the PS5” uses HDMI 2 by default. The existing “PlayStation input”
command still honours a saved PlayStation routine. A matching explicit alias
can override either mapping. Add aliases to the existing `.env` as a JSON object:

```dotenv
SILAS_ROKU_INPUT_ALIASES='{"playstation 5":"HDMI 2","capture card":"HDMI 3","cable":1}'
```

Ports are selected from the request, a configured alias, or a contextual reply
such as “two” after “Change the TV input.” Roku may report different input
labels. The PS5 mapping is a setting, and the TV confirms receipt of the
request. If an HDMI key is explicitly rejected, SILAS can use the matching
input ID advertised by that same TV. [Roku ECP keypress documentation](https://developer.roku.com/dev/docs/external-control-api) ·
[Roku input launch examples](https://forum.developer.roku.com/t/use-ecp-or-port-8080-to-change-channels-on-rokutv/7314/7)

The persona file now guides both chat and research. Direct device replies speak
short acknowledgements while leaving detailed results in the transcript. Ask
SILAS to elaborate when you want more detail.

## Upgrade from Phase 5

Close the running assistant, extract Phase 5.1 to a writable folder, and run
**Launch SILAS.cmd**. The launcher reuses the existing Phase 5 application-data
directory and reads its settings, Roku configuration, memory database and
YouTube Music profile in place. If your original launch used a custom
`SILAS_DATA_HOME`, use that same setting. You can keep the earlier Phase 5
folder as a rollback and launch either version individually.

Spoken clarifications reopen the microphone after playback for up to 15 seconds
by default. Set `SILAS_FOLLOWUP_WAIT` to 2–45 seconds to change this. “Cancel”
ends the current clarification. “Change the TV input” asks which input to use.
“Switch to the PlayStation” uses the configured PlayStation routine or the
label reported by the Roku, and asks for an HDMI number when neither identifies
an input. Input enumeration depends on what your firmware reports.

`SILAS_FIELD_LOG=1` enables redacted console diagnostics for user input, routing,
tool results, follow-up state and text prepared for speech. Keep the log
private. Redaction is best effort, so avoid speaking or typing sensitive
content while field logging is enabled. `SILAS_DIAGNOSTICS=1` still enables
content-free performance timing.

## Try these commands

| Feature | Commands |
| --- | --- |
| Research | “What is the weather in Albany, New York?” · “Find recent news about battery recycling” · “Summarise https://example.com” |
| Websites | “Open https://example.com” or click a source link and approve opening it |
| Music | “Open YouTube Music” · “Search for The Beatles on YouTube Music” · “Play the first result on YouTube Music” · “Play Here Comes the Sun by The Beatles on YouTube Music” |
| Music library | “Play my liked music” · “Open my YouTube Music playlists” · “Play my Road Trip playlist” · “Open YouTube Music recommendations” |
| Player | “Pause YouTube Music” · “Resume YouTube Music” · “Skip YouTube Music” · “Go back to the previous track” · “Set YouTube Music volume to 35 percent” · “Enable shuffle on YouTube Music” · “Disable repeat on YouTube Music” · “What is playing on YouTube Music?” |
| Roku | “TV status” · “List Roku apps” · “Current TV input” · “Switch to HDMI 2” · “Turn the TV down” · “Open Netflix on the TV” · “Press OK on the TV” · “Pause on the TV” |
| Memory | “Remember preference: peppermint tea” · “Remember project: greenhouse” · “Remember correction: the greenhouse is six feet wide” · “Recall greenhouse” · “Review memory” · “Review history” · “Forget 2” · “Delete history” · “Delete all memory” · “Memory settings” |

### Research and citations

Phase 4 configured `llama-3.3-70b-versatile` by default. It supports local
function calling. Groq retired it for Free and Developer users, so Phase 5
maps that legacy ID to `openai/gpt-oss-120b` at runtime. Other explicit model
settings carry forward. Phase 5 uses `openai/gpt-oss-20b` with Groq's built-in
Browser Search and the existing Groq key. Groq retired Compound in September
2026. Groq lists 30 requests per minute and 1,000 per day for each of these
models on the Free plan, subject to token limits. Check the account dashboard
for actual limits and access. Paid on-demand GPT-OSS 20B model rates are
$0.075 per million input tokens and $0.30 per million output tokens. Check the
account's Browser Search pricing before running on a paid plan. SILAS does
not upgrade the account.
[Groq model deprecations](https://console.groq.com/docs/deprecations) ·
[Browser Search](https://console.groq.com/docs/tool-use/built-in-tools/browser-search) ·
[Rate limits](https://console.groq.com/docs/rate-limits)

If Groq returns no usable source URLs or the call fails, configure a free
`TAVILY_API_KEY` for automatic fallback. Tavily's free Researcher plan provides
1,000 credits monthly without a payment card and stops at the limit. SILAS
requests one basic search per fallback, costing one credit, with up to five
results. Groq still generates the summary. Paid Tavily usage is optional and
requires a separate account decision. `SILAS_WEB_SEARCH=0` disables live search.
[Tavily billing and limits](https://help.tavily.com/articles/8298987937-billing-credits-usage-limits)

Direct retrieval supports public HTTPS HTML and plain text. It uses a bounded
excerpt. Sign-in pages, JavaScript-only pages, paywalls, unsupported formats and
blocked connections can prevent retrieval. Links come from provider results or
the retrieved page. A source link identifies evidence and does not guarantee
that every claim is independently verified. The research route receives only
the current query and public evidence. It has no local action tools. Treat
source links as external, and approve browser opening only for destinations you
intend to visit.

### Music

YouTube documents a general Data API and IFrame player. Those APIs don't expose
the existing YouTube Music browser queue and account player controls. SILAS
uses the visible YouTube Music site in a dedicated persistent Edge profile.
You can choose Chrome with `SILAS_MUSIC_CHANNEL=chrome`. Sign into your existing
Google account directly in the browser if prompted. The browser keeps the
session under `music-profile`. Chrome's default browsing profile is unsupported
by Playwright. SILAS never receives a password or exports cookies.
[YouTube APIs](https://developers.google.com/youtube/apis) ·
[Playwright persistent browser profiles](https://playwright.dev/python/docs/api/class-browsertype#browser-type-launch-persistent-context)

Browser controls depend on the site's current layout, language, account and
normal playback permissions. The starting selectors target the English
player. A site update or sign-in challenge may require manual interaction.
SILAS checks player state and reports uncertainty when playback cannot be
confirmed. If title matching is ambiguous, choose the result in the browser
or explicitly ask for the first result. Library playback uses playlists visible
in that profile. Explore opens recommendations available to your account.
For conversational recommendations, name a genre, artist, or mood, then
explicitly ask SILAS to play a choice on YouTube Music. Existing subscription
and advertising rules apply.

### Roku

SILAS talks only to the private IPv4 address in `SILAS_ROKU_IP`. `TV status`
queries device info and power mode. `Current TV input` and `List Roku apps`
use the active-app and app catalog endpoints. Power, volume, navigation, and
app commands report whether Roku accepted the request. Verify the physical
result on the TV. Power-on requires network access in standby and playback
commands depend on the active Roku app. Roku's Play key toggles the current
state. The TV may deny commands and queries depending on Roku OS and the
existing **Control by mobile apps** setting. SILAS does not change that
setting or use developer mode. [Roku External Control Protocol](https://developer.roku.com/dev/docs/external-control-api)

Set routine steps to match your actual hardware in the Phase 5 `.env`:

```dotenv
SILAS_ROKU_ROUTINES='{"gaming":["turn on the TV","switch to HDMI 2"],"playstation":["switch to HDMI 2"]}'
```

Say “Gaming mode”, “PlayStation input”, or “Run <name> routine”. Routines send
up to eight validated commands in order and stop at the first rejected step.
A set may be partially applied. Verify the HDMI mapping first.

### Memory, personality, and diagnostics

The SQLite database resides in the application data directory. SILAS reopens
the recent conversation after restart. **New conversation** starts a fresh
context while retaining the archive. Explicit notes have user-authored
provenance. Sourced replies retain their links separately from unverified
assistant outputs. Only a few relevant notes and recent turns are supplied to
the conversation model. Credentials and recognisable secrets are excluded.
Set `SILAS_MEMORY=0` to pause persistence and retrieval. Confirm removal in the
desktop window. Deletion applies to the live database, so separately remove old
backups if required. Ordinary conversation text is sent to Groq and spoken reply
text is sent to Fish Audio. Avoid sharing credentials with the assistant.

Edit [silas_persona.md](silas_persona.md), or copy it to the data directory to
keep a custom version across updates. Restart after editing.

`SILAS_DIAGNOSTICS=1` prints content-free timings for wake inference, capture
completion, transcription, model generation, tool calls, Fish Audio transfer,
playback submission and total turn time. First audibility is estimated from
PortAudio's reported output latency. Acknowledgements are cached in RAM after
their first synthesis and the wake microphone stays closed during speech.
`SILAS_FISH_STREAMING=1` retains Phase 4's optional PCM streaming. Standard
playback still uses the selected Fish Audio reference. Groq reuses its client,
and deterministic Roku and Music commands skip the conversation model. The
backend is callable without Qt and has no network listener or mobile endpoint.

## Validation

Run `"Launch SILAS.cmd" --check` on Windows or use
`python -m unittest discover -s tests -v` in a prepared environment.
[Validation notes](VALIDATION.md) cover automated checks and physical-device
checks. [Phase 4 documentation](PHASE4.md) remains available for rollback.
