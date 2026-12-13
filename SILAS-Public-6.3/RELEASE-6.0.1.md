> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

## SILAS 6.0.1 · Mobile Companion

Download **SILAS-Phase6-Windows.zip**, extract the whole folder to a writable location, and double-click **Launch SILAS.cmd**. The package includes the Windows x64 Python runtime, dependencies, desktop app, and iPhone companion.

- **Pair on iPhone.** Open **Mobile setup** on the PC. Reserve its private IPv4 address in your router and start the listener. Transfer and trust the host’s public CA certificate on the iPhone. Open the QR link in Safari, copy the one-time code, add SILAS to your Home Screen, and paste the code in the installed app. The [installation and pairing guide](MOBILE.md) includes the certificate and firewall steps.
- **Upgrade.** Close SILAS on Windows, extract the new release into a separate folder, and run its launcher once. Keep the shared data directory and reserved address. The phone reconnects using its existing pairing and offers a frontend update when available.
- **Roll back.** Close SILAS and run **Roll back SILAS.cmd** in the shared SILAS data folder, then launch SILAS. For a return to Phase 5.4, use its retained launcher. The detailed steps are in the [upgrade and rollback guide](MOBILE.md#rollback).

The companion shares the Windows host’s assistant, memory, voice, research and device controls. It has secure LAN pairing, independent conversation state, text input, push-to-talk, and playback on the phone. Automated checks cover continued pairing and frontend updates after backend replacement.

Physical iPhone testing remains open for Home Screen installation, certificate trust, audio permissions, speaker and Bluetooth playback, and Wi-Fi reconnection. Provider and Roku tests use simulated boundaries. The iPhone uses push-to-talk. The custom wake word remains a desktop feature.
