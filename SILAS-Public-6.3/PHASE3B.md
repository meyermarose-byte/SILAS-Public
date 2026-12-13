> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

# Phase 3B implementation and Windows measurement

Base: `integration/phase-3a-amber-iris`, commit
(private development baseline).
Development branch: `development/phase-3b-personality-voice`.

## Personality

The shared Groq system prompt now specifies original, mischievous, theatrical,
observant British dialogue, independent judgement, varied humour and warmth.
It explicitly excludes stock assistant phrases and prioritises empathy, accuracy
and practical help in serious contexts. `PERSONALITY.md` contains 20 exchanges.
The prompt accompanies normal chat and structured tool selection. Post-tool
results pass through `personality.tool_reply`: failures, cancellations and local
facts remain literal; successful dispatches include explicit verification limits.
There is no extra Groq request to embellish actions, no expanded permissions,
and no change to the Windows action allowlist or website confirmation.

## Investigation and implementation

Previously `httpx.post(...).content` buffered the entire WAV; only then did
soundfile decode it and sounddevice start playback. The new default still
collects and decodes a full WAV, but uses an HTTP stream to observe the first
body bytes separately from completion. Default audio output remains unchanged.

Official Fish Python SDK inspected at commit
`30d271311566b7516911234ad1d25ff65b3594ec`:

- [HTTP streaming, default s2.1-pro model](https://github.com/fishaudio/fish-audio-python/blob/30d271311566b7516911234ad1d25ff65b3594ec/src/fishaudio/resources/tts.py)
- [PCM, sample rate, latency and chunk length options](https://github.com/fishaudio/fish-audio-python/blob/30d271311566b7516911234ad1d25ff65b3594ec/src/fishaudio/types/tts.py)
- [SDK streaming examples](https://github.com/fishaudio/fish-audio-python/blob/30d271311566b7516911234ad1d25ff65b3594ec/README.md)

The documentation website was inaccessible from this environment; official SDK
source was available. HTTP streaming supports the existing model and reference
ID. WebSocket text streaming is also available, but would require a separate
Groq text stream and careful suppression of prose before tool resolution; this
phase avoids that added complexity. The SDK's convenience playback utility
itself collects the complete iterable, so simply using that utility would not
solve this delay.

Opt-in `SILAS_FISH_STREAMING=1` requests raw PCM, keeping the existing model,
reference ID and 44100 Hz sample rate. The experimental decoder assumes mono
signed 16-bit little-endian PCM; verify this contract and sound quality with your
account before enabling it routinely. No provider, model, voice, speed, prosody,
latency or generation chunk-length setting is silently changed. Fish documents
`balanced` latency and shorter generation chunks as speed/quality tradeoffs;
these are deliberately not used as additional optimizations here.

The player prebuffers 8192 bytes (4096 samples, approximately 93 ms), then plays
while the HTTP generator continues. Partial sample boundaries are retained;
short utterances flush at EOF. Only one transport chunk plus a small prebuffer
is retained. Pull-based backpressure avoids an unbounded producer or orphaned
reader thread. HTTP responses and audio streams close on completion, exception,
cancellation or output-device failure. A truncated sample fails safely. Network
stalls may still cause audible gaps; an underflow marker identifies these.

Stop speech works during preparation and playback in streaming mode. A pending
blocking HTTP read cannot be interrupted by the cancellation flag: cancellation
is observed when data arrives or the existing 90-second inactivity timeout
expires (15-second connect timeout). Closing the GUI signals the same flag and
worker threads remain daemon threads. This is a known experimental limitation;
playback itself stops between approximately 93 ms blocks. No automatic retry is
made after any failure, avoiding repeated speech and duplicate billed synthesis.
Set `SILAS_FISH_STREAMING=0` and restart for the full-WAV fallback.

## Measuring on Windows

Launch from PowerShell in the installed project folder, without changing `.env`:

```powershell
$env:SILAS_DIAGNOSTICS = "1"
$env:SILAS_FISH_STREAMING = "0"
.\.venv\Scripts\python.exe -m silas
# Close the app, then compare streaming:
$env:SILAS_FISH_STREAMING = "1"
.\.venv\Scripts\python.exe -m silas
```

Both flags accept `0`, `1`, `false`, `true`, default to off, and are validated on
startup. Timings print once per attempted turn to the console as JSON. They use
`time.monotonic`, measured relative to push-to-talk release. Keys are fixed
internal stage names; values are numbers. They contain no credentials, text,
URLs, microphone data, tool arguments or raw provider errors. No provider debug
logging or file logging is enabled. Diagnostic mode changes no request payload.

| Timing | Interpretation |
| --- | --- |
| recording_finalization | Stop/close microphone, validate samples, encode WAV |
| whisper_transcription | Whole Whisper call |
| groq_generation | Groq completion including tool-call argument generation |
| desktop_tool | Local execution, including user time in website confirmation |
| groq_reply_including_tools | Groq call plus local execution/formatting |
| fish_request → fish_first_audio_byte | HTTP request to first nonempty decoded HTTP body chunk; includes connection/setup and provider wait |
| fish_transfer_total / fish_transfer_complete | Request through complete body consumption, or duration to failure/cancellation |
| wav_decode | Full WAV decoding duration in fallback mode |
| pcm_decode_total | Accumulated PCM block conversion duration in streaming mode |
| playback_first_submit | First samples submitted to PortAudio |
| playback_first_write_complete | First blocking output write returned |
| playback_audible_estimate | First submit plus PortAudio-reported output latency; estimate only |
| playback_underflow | First output write reporting starvation (if any) |
| turn_complete | Total turn time, including playback |

Subtract `fish_request` from `fish_first_audio_byte` for Fish time to first audio;
subtract `response_ready` from `playback_first_submit` for the delay after Groq;
`playback_audible_estimate` approximates release-to-sound latency. Missing fields
mean the stage was not reached, or did not complete. Durations still report when
a stage raises. The physical time to audible sound cannot be proved by a software
write: device buffers, Bluetooth and leading silence add delay. For a real onset
measurement use WASAPI loopback capture (or a microphone recording the speaker)
and compare the first waveform onset to the release event. Do not share private
capture recordings or enable provider HTTP debug logs.

The API does not supply a distinct server synthesis completion timestamp.
`fish_transfer_total` is a client-observed synthesis-and-delivery measurement,
not isolated model compute time. In streaming mode it also includes playback
backpressure, so compare time to first audio/playback rather than claiming this
number measures faster synthesis. Full-WAV mode consumes as fast as possible and
provides the closest available client measurement of total synthesis delivery.

Use the same microphone/output device, reference voice, model, network and
roughly equal response lengths. Compare 10–20 short and long turns in each mode,
report medians and p95, and separate first-turn warmup from later turns. Also
compare a desktop action; exclude human confirmation time from provider latency.
Keep timings from failed requests separate. No live latency improvement numbers
are claimed from mocked tests or this Linux environment.

## Local acceptance before enabling streaming by default

- Listen to short and long utterances in both modes: same voice, timbre, volume,
  pace and quality; no static, clipping, missing endings, duplicated words or gaps.
- Measure the stages above with real Groq/Fish calls and Windows playback. Confirm
  PCM format/sample rate and model access with your existing account.
- Stop during startup, mid-speech and a stalled connection; disconnect network,
  test a failed request, and close during recording/synthesis/playback.
- Check push-to-talk mouse/Space, focus loss, 30-second limit, session history,
  clear conversation, fullscreen and Escape. Inspect all five amber iris states
  and idle animations using `python -m silas --preview`.
- Exercise all approved Windows apps, website accept/decline, local time/system
  facts, rejected commands and failed launches. No new computer access is added.
- Sample the personality examples, including mistakes and distress; judge warmth
  and restraint as well as wit. Prompt adherence requires live qualitative review.

The next optimization, if PCM streaming is incompatible with your account/device,
is to retain WAV and use the diagnostics to identify whether provider wait,
response length, network setup or device startup dominates. Shorter useful
responses reduce synthesis work without changing the voice. Reusing HTTP
connections or WebSocket incremental generation can be investigated separately
once Windows measurements justify the additional lifecycle complexity.
