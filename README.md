# Whisper-MLCCS-Remote

Windows-only remote transcription system for `faster-whisper-xxl`.

This project contains:

- A no-GUI HTTPS host service with hash-only key authentication.
- A PyQt6 one-file client for drag/drop uploads, full Whisper parameter selection, live transcript streaming, and subtitle download.
- A server CLI for startup, Scheduled Task installation, key management, model management, local submit, and runtime bundling.

The code inherits GPL-3 obligations because it is based on the MLCCS Faster-Whisper-XXL-GUI lineage.

## Install Dependencies

```powershell
cd D:\MLCCSapps\Whisper-MLCCS-Remote
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Prepare Server Runtime

The server expects `faster-whisper-xxl.exe`, `ffmpeg.exe`, `_xxl_data`, and `_models` under:

```text
server/runtime/bin
```

Copy them from the existing `Whisper-MLCCS` package:

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli runtime-copy D:\MLCCSapps\Whisper-MLCCS\dist\bin
```

This copy is large, roughly 6.3 GB with the current local runtime.

## Configure Keys and HTTPS

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli init
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli key generate
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli models verify
```

Keys are stored as plaintext in `server/config/keys.txt`, one per line:

```text
ABCDE-FGHIJ-KLMNO-PQRST-UVWXY;
```

The client only sends `SHA-256(normalized_key)`.

## Run Server

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli serve
```

Install the login startup task:

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli install-task
```

Remove it:

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli uninstall-task
```

## Run Client

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.client.app
```

The first successful connection pins the server certificate fingerprint. If the server certificate changes intentionally, edit `%APPDATA%\Whisper-MLCCS-Remote\client.json` and remove `pinned_fingerprint`.

## Local CLI Submit

```powershell
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli submit --path D:\media\sample.mp4
.\.venv\Scripts\python.exe -m whisper_mlccs_remote.server.cli submit --url https://example.com/video
```

## Build

```powershell
pyinstaller packaging\Whisper-MLCCS-Remote-Server.onefile.spec
pyinstaller packaging\Whisper-MLCCS-Remote-Client.onefile.spec
```

## Test

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

