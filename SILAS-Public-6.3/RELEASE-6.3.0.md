> Historical development documentation. Public packaging differs: model weights are omitted, voice and identity are configurable, and the original release artifacts and workflows are not included. See [README](README.md).

## SILAS 6.3.0 · Roku Integration Repair

Extract **SILAS-Phase6.3-Windows.zip** to a new folder and double-click **Launch SILAS.cmd** after closing the previous installation. Keep the previous folder for rollback. The launcher reuses and backs up the shared data, and the paired iPhone keeps its address and pairing.

This release adds direct Roku diagnostic key testing with state, HTTP timings, and POST counts. Relative volume changes are paced and stop on error without replay. When Roku exposes screensaver or standby state, SILAS attempts a separate recovery step and checks the state before sending the original command. Media favorites work without the TV. YouTube keyboard confirmation has a longer window and offers the official manual Cast path when in-app text entry is unreliable.

The Windows workflow tests the extracted package. Roku and YouTube response tests are simulated. The TCL firmware, app navigation, and keyboard behavior still need the physical checklist. [Roku diagnostic and acceptance guide](ROKU-REPAIR.md) · [Upgrade and rollback](MOBILE.md)
