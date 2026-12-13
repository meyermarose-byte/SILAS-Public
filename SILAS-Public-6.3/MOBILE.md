# SILAS Phase 6 for Windows and iPhone

## First launch

1. Close any running SILAS window. Extract **SILAS-Phase6.3-Windows.zip** to a permanent folder and run **Launch SILAS.cmd** inside it. The GitHub release package bundles Python and the dependencies for Windows x64. The launcher installs them locally on first run. SILAS needs internet access for its cloud providers during use.
2. If you already ran Phase 5.4, SILAS uses its existing data folder, normally `%LOCALAPPDATA%\SILAS`. Keep the same `SILAS_DATA_HOME` if you used a custom one. If setup finds an older folder-based installation, it suggests the most recently updated configuration. Confirm that it is your working installation. The setup copies supported local state without modifying its source. For a fresh install, setup opens the settings file for you to enter Groq and Fish Audio credentials.
3. Open **Mobile setup** on Windows. Reserve the displayed Windows IPv4 address for this PC in your home router’s DHCP settings, then select **Save address and start**. A DHCP reservation keeps the installed app’s URL stable through normal router and PC restarts. Use the same LAN on both devices. If the phone cannot connect, set the Windows network profile to **Private** for your home network and use **Allow home Wi-Fi in Windows Firewall**. This requires a Windows administrator and scopes access to TCP 8443 on the selected private address from the local subnet. Keep this port private and leave router port forwarding off.
4. Select **Show iPhone certificate file**. Transfer only **SILAS Home Network CA.cer** from your PC to your iPhone, for example via iCloud Drive. Open it on the iPhone. In **Settings → General → VPN & Device Management**, install the downloaded profile. Then go to **Settings → General → About → Certificate Trust Settings** and enable full trust for **SILAS Home Network CA**. Trust only the certificate you transferred from your PC. The separate `authority.json` file contains the CA private key and belongs on the PC.
5. Select **Generate pairing code and QR** on Windows. Scan the QR with the iPhone camera and open it in Safari. Tap **Copy pairing code**, then use **Share → Add to Home Screen**. Enable **Open as Web App** if offered. Open **SILAS** from the Home Screen, paste the code, and tap **Pair device**. The code works once and expires after five minutes. Generate another if it expires. Keep the installed app and its site data to retain pairing.

## Everyday use

- Tap **Talk**, speak, and tap **Send recording**. The phone asks for microphone permission the first time. Recordings stop after 30 seconds. Text uses the same assistant and tools.
- The answer appears in the transcript. Fish Audio replies use the iPhone’s active audio route, including Bluetooth when selected. Turn on **Mute voice replies on this phone** in Settings for text-only responses.
- For a clarification, tap **Talk to answer** or type while SILAS is waiting. The microphone opens on demand, which prevents it from capturing the voice reply. **Stop / cancel** stops local audio and cancels pending work where possible. A provider request or device action already underway may finish. Permanent memory deletion requires desktop confirmation.
- SILAS must be running and the Windows PC must be awake. You can minimize SILAS while using the phone. **Start SILAS when I sign in to Windows** is available from Mobile setup after installing through the launcher. The desktop header shows recently connected devices. Use **Mobile setup → Revoke selected device** if a phone should lose access.
- The custom ONNX wake word still runs on Windows. Mobile uses foreground push-to-talk. Safari has no native ONNX runtime for this model. Running it in the foreground would require a browser inference runtime plus the local openWakeWord preprocessing pipeline and device-specific tuning. iOS suspends background web apps, so unlocked foreground and background wake behavior should be treated separately.

## Upgrade without reinstalling the phone app

1. Close SILAS on Windows. Extract the new ZIP into a separate permanent folder and run its **Launch SILAS.cmd** once.
2. The shared launcher at `%LOCALAPPDATA%\SILAS\Launch SILAS.cmd` now points to the newly activated release. Use that launcher for normal use. You can pin a shortcut to it. Keep the previous release folder for rollback.
3. The phone reconnects to the same address with the same pairing and certificate. If it offers **Apply update**, tap it between turns. The mobile Settings shows the host build and API version. Changes to the PWA replace its shell cache and leave pairing and preferences in place.

Keep the address, port, and Windows data directory the same. For custom data, substitute your existing `SILAS_DATA_HOME` for `%LOCALAPPDATA%\SILAS`. That folder holds the environment, memory, persona override, SILAS browser profile, pairing and certificate. Chrome’s regular profile stays where Chrome manages it. SILAS keeps a fallback copy of a readable custom wake model or cue in the shared data folder when activating a release.

## Rollback

Close SILAS. To switch between Phase 6 releases, double-click **Roll back SILAS.cmd** in the shared data folder, then use the shared **Launch SILAS.cmd** again. Pairing, settings and memory remain in use. To return to Phase 5.4, turn off Phase 6’s start-with-Windows setting first, close Phase 6 and run the retained Phase 5.4 launcher. Reopen Phase 6 from its retained folder when you want mobile access again.

The launcher saves a dated copy of supported shared data in **backups** before changing releases. It uses SQLite backups for the memory and pairing databases, copies the SILAS-managed browser profile and persona override, and includes referenced custom wake and cue files when available. These backups contain credentials and certificate keys. For ordinary version rollback, keep using the live data. Restore from a backup only to recover damaged data, with SILAS and its dedicated music browser closed. Keep a separate copy of the current data before restoring any file.
