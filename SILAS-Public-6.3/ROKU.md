# Roku setup and acceptance testing

## Connect your TCL Roku TV

1. Turn the television on with its remote. Put the TV and Windows host on the same home LAN. Find the IPv4 address under **Settings → Network → About**. A DHCP reservation keeps the address stable.
2. On Roku OS 14.1 or later, set **Settings → System → Advanced system settings → Control by mobile apps** to **Enabled**. Keep the TV’s ECP port on your home LAN. Ordinary SILAS controls use the Windows host’s local ECP connection and require no developer-mode setup. Roku can reject commands depending on firmware and device policy.
3. In the SILAS desktop window, open **Roku settings**. The existing IP is prefilled. Enter an address if needed and select **Save and test** to identify the TV. Select **Refresh installed apps**. Use **Rediscover television** if DHCP moves the TV. Rediscovery matches the previously identified device or the configured TV name. On a network that blocks multicast, update the address manually.
4. To test waking from standby, enable **Settings → System → Power → Fast TV Start** if your television offers it. Some TVs still become unreachable. SILAS issues an ECP PowerOn request when it can reach the device. It does not send Wake-on-LAN packets because support for this TV has not been established. If the TV remains unreachable, turn it on with the physical remote.

**HDMI 2 is the default PlayStation and PS5 input.** Selecting an input confirms a Roku request and does not confirm that a console powered on. **Switch back to Roku** goes Home. **Switch to live TV** selects the tuner.

Existing `SILAS_ROKU_IP`, `SILAS_ROKU_INPUT_ALIASES`, and `SILAS_ROKU_ROUTINES` are reused. Optional settings in the existing `.env` include `SILAS_ROKU_NAME` (the Roku friendly name), `SILAS_ROKU_DEVICE_ALIASES` (comma-separated spoken TV names), `SILAS_ROKU_APP_ALIASES` (JSON mapping alias to installed label), and `SILAS_ROKU_VOLUME_NORMAL`, `SILAS_ROKU_VOLUME_SMALL`, and `SILAS_ROKU_VOLUME_LARGE` (defaults 3, 1 and 5). Exact application names are discovered from the TV. Use “on the TV” to explicitly target a less common installed app.

## Firmware and device limitations

- Roku introduced `/query/audio-device` in OS 15.3. SILAS needs verified audio state to set a numeric level or honor a literal mute or unmute request. On older or restricted firmware use relative volume and the explicit **Toggle mute** command. External audio destinations may behave differently.
- Pause and resume need a reported playing or paused state. When an app does not expose it, ask for the **play/pause button on the TV**. Precise seek and content identification depend on the app. Launch and input acknowledgments report acceptance when resulting state cannot be verified.
- For text entry, first open an on-screen keyboard. Say **Type “the text” into the TV**. Enter submits keyboard input where supported. Select confirms the highlighted control. Search within the app’s own on-screen keyboard. Find Remote requires a compatible device and paired remote. Channel controls require a usable tuner.
- Roku’s discontinued search route, developer-only controls and app purchases or installation are outside the controller. Use **Roku settings** to see the actual HTTP result if this firmware rejects a command.

Official references are [Roku ECP](https://developer.roku.com/dev/docs/external-control-api), [Roku SDK ECP keys](https://developer.roku.com/dev/docs/rsg-sdk-mcp-ecp), [Roku SDK tooling and device queries](https://developer.roku.com/dev/docs/rsg-sdk-standing-docs-advanced-rk-ecp), and [Fast TV Start settings](https://support.roku.com/article/screen-mirror-your-apple-device-with-airplay).

## Physical acceptance checklist

Start at a comfortable volume. Check the actual television after each action.

1. Volume up, volume down, then down three and “another two.”
2. Mute and unmute. Verify an already-unmuted TV stays unmuted. On firmware without audio state, verify the explicit toggle and the unavailable-state explanation.
3. HDMI 1, HDMI 2, then “Put the PlayStation on.” Verify the correct port each time.
4. “Switch back to Roku,” then “Go back twice,” and directional navigation, OK, and the star button.
5. Launch a few installed apps by name. Check the foreground app independently. Try one app you do not have.
6. Pause and resume an active stream. Check behavior in an app that does not report state.
7. Power off, wait for standby, then power on with Fast TV Start. Check status when reachable and when disconnected.
8. Try “Turn on the TV and switch to PlayStation.” Confirm that failed wake stops the input switch.
9. Repeat volume, HDMI 2 and Home from your already paired iPhone. The phone uses the Windows host for all Roku requests.

The automated suite simulates the Roku endpoints and covers desktop and mobile regressions. The tests above are physical acceptance checks and have not been run on your TCL TV.
