# SILAS

**Synthetic Intelligence, Logistics & Assistance System**

A voice-first personal AI assistant for Windows, with a mobile companion and modular integrations.

![Python](https://img.shields.io/badge/Python-3.12-blue) ![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey) ![Milestone](https://img.shields.io/badge/Milestone-6.3.0-orange)

## Overview

SILAS is an independent, experimental AI application exploring how conversational models can interact with everyday software and devices. It combines speech recognition, configurable assistant behavior, speech synthesis, local command routing, persistent memory and a desktop interface. The project emphasizes iterative testing, failure handling and practical usability.

## Features

| Component | Implementation |
|---|---|
| Desktop | PySide6 interface with animated amber iris, typed and push-to-talk input |
| Voice | Groq Whisper transcription, configurable Groq chat model, Fish Audio synthesis |
| Wake word | Local ONNX inference pipeline; weights supplied separately |
| Mobile | HTTPS progressive web app with authenticated pairing to Windows host |
| Automation | Windows actions, Roku ECP control, media routines and diagnostics |
| Music | Browser integration and optional local Chrome extension for YouTube Music |
| Research | Provider-assisted web research with optional Tavily fallback |
| Memory | Local SQLite storage with review and deletion controls |
| Testing | Regression suites, mocked provider/device boundaries and Windows launcher checks |

## Architecture

```mermaid
flowchart TD
    A[Desktop UI] --> C[Shared assistant backend]
    B[Mobile PWA over HTTPS] --> C
    W[Optional local wake detector] --> A
    C --> D[Speech recognition and LLM]
    C --> E[Command routing]
    E --> F[Windows / Roku / browser]
    C --> G[Local memory]
    C --> H[Fish Audio speech synthesis]
```

## Getting started

1. On Windows x64, extract or clone this repository to a writable folder.
2. Copy `.env.example` to `.env` and enter your own Groq and Fish Audio API keys. Configure a voice reference you are authorized to use. Provider calls may incur charges.
3. For an isolated first run, open PowerShell in the project directory and run:

   ```powershell
   $env:SILAS_DATA_HOME = "$env:LOCALAPPDATA\SILAS-Public"
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

   Create the data directory and copy the configuration there before launching:

   ```powershell
   New-Item -ItemType Directory -Force $env:SILAS_DATA_HOME | Out-Null
   Copy-Item .env (Join-Path $env:SILAS_DATA_HOME '.env')
   .\.venv\Scripts\python.exe -m silas
   ```

   Alternatively use `Launch SILAS.cmd` (downloads an isolated runtime and dependencies if needed). Do not import private installation data into a portfolio checkout.
4. Test typed input, then push-to-talk. Configure optional integrations only as needed. Wake-word weights are not bundled; see [model setup](silas/models/README.md).

## Engineering and validation

The source includes 19 test modules covering provider adapters, audio, command routing, Roku, mobile pairing, migration, UI and regression cases. Historical validation is documented in [VALIDATION.md](VALIDATION.md); it is not a fresh test result for this sanitized snapshot. Physical devices, live provider access and authenticated browser playback require separate acceptance testing.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Development and release policy

SILAS is actively developed in a private repository. This public portfolio contains selected, privacy-reviewed milestone snapshots rather than every intermediate experiment. Releases document feature development, architectural changes and validation progress. The first public snapshot is based on development phase 6.3.0; future snapshots will be published periodically as appropriate.

## Documentation

- [Installation and historical setup guide](INSTALLATION.md)
- [Mobile companion](MOBILE.md) · [Roku](ROKU.md) · [Media](MEDIA.md)
- [Phase 6.3 diagnostics](ROKU-REPAIR.md) · [Validation](VALIDATION.md)
- [Changelog](CHANGELOG.md) · [Security and privacy](SECURITY.md) · [Roadmap](ROADMAP.md)

## Status and limitations

Experimental prototype, not a production service. Optional integrations depend on provider availability, network configuration, firmware and account permissions. The public snapshot omits private identity and voice settings, runtime state and model weights pending redistribution review. No open-source license has been selected; public visibility does not grant a general redistribution license.
