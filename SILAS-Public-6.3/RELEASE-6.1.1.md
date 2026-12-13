> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

## SILAS 6.1.1 · General Polish and Multi-Step Processing

Download **SILAS-Phase6.1.1-Windows.zip** and extract it to a new permanent folder. Close the previous SILAS window, then double-click **Launch SILAS.cmd**. The ZIP includes Python and the Windows x64 dependencies.

- Roku Home now handles natural variations such as “Put the Roku on the home screen” and “Get me off the PlayStation input.”
- “Put on Netflix and turn down the volume” runs in order. If the launch fails, SILAS skips the volume change.
- Supported Roku, Windows, browser, memory and research actions can run as a validated sequence. A constrained semantic fallback handles additional Roku navigation and state questions.

The launcher backs up the shared SILAS data before activation. Keep the previous installation for rollback. The existing iPhone companion uses the upgraded backend at the same address with its existing pairing and certificate. [Upgrade and rollback guide](MOBILE.md)

The Windows workflow tests the extracted installer and verifies the published asset byte for byte. Speech-to-text and Roku regression cases use simulated responses. Live microphone recognition and physical TCL Roku behavior still need field checks. [Validation and field checks](VALIDATION.md)
