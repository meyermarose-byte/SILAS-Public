> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

## SILAS 6.1.0 · Roku control

Download **SILAS-Phase6.1-Windows.zip**, extract it to a new permanent folder, and double-click **Launch SILAS.cmd**. The package includes Python and Windows x64 dependencies. Close the prior SILAS window first. The installer uses the same shared-data folder and backs up supported state before activation. Keep the previous installation for rollback. Your existing iPhone companion continues to use the same address and pairing records.

Windows and iPhone requests share the host’s Roku controller. This release adds paced volume adjustments, state-checked mute and playback, HDMI and Home commands, installed-app matching and verification, supported device queries, and asynchronous desktop diagnostics with identity-based rediscovery.

Open **Roku settings** to test the connection. The setup and acceptance checklist covers Roku’s mobile-control setting, Fast TV Start, and model or firmware limitations. [Roku setup and physical checklist](ROKU.md)

Close SILAS and use **Roll back SILAS.cmd** in the shared data folder to switch back to the previous registered release. [Upgrade, pairing, and rollback guide](MOBILE.md)

The Windows release workflow runs the automated suite against the extracted installer. Roku tests simulate firmware responses. Physical acceptance on the TCL television is pending.
