> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

# SILAS Phase 4 for Windows

Download the Windows branch ZIP from GitHub, extract the whole archive into a
new folder, and double-click **Launch SILAS.cmd**. On the first run, the launcher
downloads a checksum-verified portable Python 3.12 runtime and installs the
Windows x64 dependencies under the extracted folder. It uses no administrator
rights or global Python installation. Internet access is needed for first-run
downloads and for the existing Groq and Fish Audio services.

If the new folder has no `.env`, setup searches common locations for SILAS
installations. Choose the folder you normally launch SILAS from, or browse to
it. Confirm the displayed source and destination to copy your configuration.
Setup copies the file unchanged and uses its original folder when resolving
relative activation-sound paths. Keep the extracted folder private after
importing, since it then contains your credentials.

## Wake phrase

The included ONNX model listens for **Hey Silas** (say “Hey SY-lus”). You can
say “Hey Silas, open Hulu on the television” or say “Hey Silas,” wait for the
iris to signal listening, and then speak your command. Push-to-talk remains
available. Roku control requires a configured TV and the requested channel
installed on it.

The included model and both frontend assets load locally. Standby audio stays
on your device. After a wake, the captured command and a short lead-in go to
the existing Groq transcription step. A wake-only transcript returns to
standby. Wake monitoring pauses for push-to-talk, processing, and playback.

The optional settings in `.env.example` control wake monitoring, threshold,
silence timing, and the activation sound. Set `SILAS_WAKE_ENABLED=0` to use
push-to-talk only. For development launches outside the Windows launcher,
`SILAS_WAKE_MODEL` can point to a custom single-phrase openWakeWord ONNX model.
The original [openWakeWord training guide](https://github.com/dscripka/openWakeWord#training-new-models)
covers producing a custom model.

## Audio devices and identity

`INPUT_DEVICE` selects the microphone for wake and push-to-talk.
`OUTPUT_DEVICE` selects playback for Fish Audio and the optional activation
sound. Blank values use the Windows defaults. The app also supports the
`--list-audio-devices` option for development and troubleshooting. The
microphone runs at its native sample rate and wake detection resamples to
16 kHz. WASAPI playback uses shared-mode format conversion.

The configured developer remains SILAS's default creator, independent of the configured primary
user and preferred form of address. SILAS can describe his current capabilities
and uses the existing Roku and desktop dispatchers for requested actions.
