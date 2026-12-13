> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

# Phase 6.1.1 validation

The Phase 6.1 controller already sent the Roku Home key for “Go home.” The
longer Home variants failed before transport. “Put on Netflix and turn down
the volume” failed during clause resolution. The regression tests exercise
the original phrases, simulated speech-to-text output, Roku HTTP ordering
and stop-on-failure behavior, mixed desktop/Roku/memory/research requests,
and rejection of out-of-scope semantic classifier results.

Physical acceptance remains to repeat the same requests as typed text and
spoken input on desktop and iPhone. Check whether the transcript matches
what was said, then check the actual Home screen and volume. For the compound
request, check that Netflix opens before volume goes down. If it fails,
record the exact transcript and Roku diagnostics HTTP status.

# Phase 6 validation

The Linux test suite covers authenticated HTTPS requests, pairing replay and revocation, origin and host checks, shared SQLite memory, isolated desktop and mobile turns, and cancellation. It uses mocked provider and device boundaries to check the existing Roku and Windows routing, transcription inputs, Fish WAV delivery, and voice mute. Migration checks cover backup, version rollback, pairing and memory persistence, and fallback to a preserved custom wake model.

A Chromium test at phone size used a trusted test CA and a simulated microphone. It paired, recorded, played a test WAV through Web Audio, sent text, and retained mute through reload. While the same client remained open, the backend was stopped and replaced at the same HTTPS address. The client reconnected with its existing cookie, applied an updated service worker, and sent a turn to the new backend. The saved transcript, mute preference, and original pairing survived.

The Windows CI workflow packages the release and runs tests through its extracted launcher. The workflow was added but has not run for this change.

## Physical checks still needed

| Environment | Verify |
| --- | --- |
| Windows host | Double-click the package, reuse the real data, confirm Private firewall scope, minimize the desktop, test start-with-Windows and a release rollback. |
| iPhone Home Screen | Install and trust the certificate, add the app using Safari, pair from the Home Screen, grant microphone permission, record, stop speech, and hear the reply through the phone and Bluetooth. |
| Home network | Leave and rejoin Wi-Fi, restart Windows, and try a new release from the same installed app. Verify the address, pairing, and certificate stay in use. |
| Live accounts and devices | Check Groq recognition and real Fish Audio voice, a researched answer, Roku controls, a Windows launch, and simultaneous desktop microphone and mobile use. |

# Phase 5.4 validation

The regression suite covers citation anchor scoping across subsequent typed,
transcribed and assistant messages, separate casual and research routing,
bounded research retries, and provenance-aware browser confirmation.
Loopback tests cover pairing authentication and player-result correlation.
A Chromium DOM fixture also exercised song and playlist navigation through
the player script and real loopback bridge, with a simulated extension runtime.
Chrome extension installation and signed-in playback remain field checks.

# Phase 5.3 validation

Sequential regressions cover Chrome followed by a social question, music
clarification followed by a movie recommendation, and research followed by
praise. Other tests cover explicit clarification and cancellation, Roku
relative volume alongside HDMI and mute, signed-out playback handling, and
redacted HTTP 400 details with recovery on the next request. Fish request
payloads are checked for integers, decimals, dates, times, temperatures,
percentages, currencies, measurements, and HDMI. Live provider responses,
signed-in playback, and the physical television remain field checks.

# Phase 5.2 validation

The regression suite exercises HDMI ports 1–4, transcription variants,
configured aliases, the PS5 default and legacy routines, contextual numbers,
and the fallback to a device-advertised input after an explicit key rejection.
Prompt checks verify persona loading for chat and isolated web research.
Speech payload checks cover concise success wording and unchanged failure
reporting. Successful HDMI keypresses still use one ECP request and no model call.
The Windows workflow tests the extracted package using the shipped launcher.
Verify HDMI 2 and “Switch to the PS5” on the actual TCL TV to confirm its firmware
accepts and applies the input change.

# Phase 5.1 validation

The regression suite covers the Wolf-style formatted reply at both Fish Audio
request boundaries, full voice clarification through the UI worker, a timeout
without a wake word, Roku input discovery and ordinal selection, natural
desktop phrasing, YouTube Music defaults, and in-place settings and memory
reuse. The Windows workflow tests the extracted download via the shipped
launcher. Physical checks on the original laptop should repeat the reported
commands and compare the TV and player states with SILAS's replies.

# Phase 5 validation

## Automated

- Phase 4 commit (private development baseline) passed all 73 baseline tests before the changes.
- The Phase 5 suite passed 91 tests on Python 3.12 under Linux with Qt offscreen.
  It loads the bundled ONNX model and front ends and scores real silence at
  the supported input rates. Providers, Roku, browser player state and audio
  hardware are mocked for command tests.
- Eleven controls also passed in Chromium against a local synthetic player
  fixture. This checks browser interaction and state reads without a live
  YouTube Music session.
- Windows x64 Python 3.12 binary wheels resolved for the desktop requirements,
  Playwright and the ONNX runtime. A cross-platform wheel check cannot exercise
  the Windows launcher, WASAPI, or an installed browser.
- The branch's **SILAS Phase 5 Windows** workflow tests an extracted ZIP with
  the shipped launcher on a Windows runner and uploads the package on success.

## Physical and account checks

| Check | What to test |
| --- | --- |
| Launch and rollback | Start from a folder with spaces, import the original settings, restart Phase 5, and launch the original Phase 4 shortcut separately. |
| Live research | Ask for local weather and recent news. Check that its sources open and support the answer. Summarise a public page. Verify a private or unavailable URL returns an error. |
| YouTube Music | Sign into the dedicated browser profile. Play a track, a liked item and a playlist. Try pause, resume, skip, previous, volume, shuffle, repeat, and a site recommendation. Compare replies with the actual player. |
| TCL Roku | Check power from standby, status, list and launch apps, current input, HDMI, navigation, volume and routines. Disconnect the TV and check the error path. |
| Wake and voice | Say “Hey Silas” by itself, wait for the reply, then speak a command without repeating it. Try a wake phrase and command in one utterance. Check for false wakes during speech and use Stop Speech. |
| Persona and memory | Remember a preference, restart, recall it, and confirm deletion. Check that serious remarks get a straightforward response and that the voice matches Phase 4. |
| Timing | Enable diagnostics. Compare cold and warm acknowledgements, direct Roku commands, ordinary chat and research. Measure actual audibility at the device if precise latency is needed. |

Live providers, the authenticated YouTube Music account, the personal Roku,
and Windows microphone and speaker behaviour require the user's installation.
