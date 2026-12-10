<!-- Screenshots & GIFs live in docs/images/. -->

<div align="center">

<img src="docs/images/logo-banner.png" alt="YT-Hoarder logo" width="65%" />

# YT-Hoarder

**Self-hosted YouTube download manager with automatic subscriptions, local AI transcription, and search across the spoken content of your library — by you, or by an AI agent you connect.**

![Self-hosted](https://img.shields.io/badge/self--hosted-000000?style=flat-square)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white)
[![MCP](https://img.shields.io/badge/MCP-000000?style=flat-square&logo=modelcontextprotocol&logoColor=white)](#research-with-an-ai-agent)
![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![PostgreSQL + pgvector](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?style=flat-square&logo=postgresql&logoColor=white)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPLv3-blue.svg?style=flat-square)](LICENSE)

**[Features](#features)** · **[Research with AI](#research-with-an-ai-agent)** · **[Installation](#installation)** · **[Documentation](#documentation)** · **[Support](#support)**

</div>

Subscribe to channels and playlists and YT-Hoarder downloads new uploads on a schedule. Watch them
in the built-in player on desktop or phone, search what was said and jump to that moment, and let an
AI agent research your whole library with answers cited to the second. Everything runs on your own
hardware under Docker, with no external accounts and no cloud dependency.

<div align="center">

<img src="docs/images/hero.gif" alt="A tour of YT-Hoarder: the library, a transcript search that jumps the video to the moment it was said, a playlist with the audio visualizer, and themes" width="100%" />

</div>

## Features

| Watch | |
|---|---|
| **Built&#8209;in&nbsp;player** | Resumes where you left off and keeps playing while you browse |
| **Mobile&nbsp;&amp;&nbsp;offline** | Built for phones too; save media to the device and play it [offline](docs/OFFLINE.md) |
| **Stream&nbsp;only** | Keep a video in your library and watch it through YouTube, without downloading |
| **Clipping** | Cut frame-accurate clips on a waveform, even from videos you never downloaded |
| **70+&nbsp;themes** | Retro terminal to modern light and dark, with an optional audio visualizer |

| Search | |
|---|---|
| **Transcripts** | Captions or Whisper run on your machine; search what was said and jump there |
| **Transcript&nbsp;only** | Make a whole channel searchable without keeping its media |
| **AI&nbsp;research** | Connect your own AI agent over MCP to research the library, with citations |

| Organize | |
|---|---|
| **Library** | Table or grid, folders, ratings, tags, play counts and boolean search |
| **Playlists** | Drag-and-drop ordering, shuffle and autoplay |
| **Statistics** | Your listening history, streaks and most played, plus storage and downloads |

| Run it | |
|---|---|
| **Subscriptions** | New uploads download on a schedule, filtered by title, date or duration |
| **Multi&#8209;user** | Approved accounts with storage limits, sharing, and no duplicate downloads |
| **Browser&nbsp;extension** | Download or subscribe from the YouTube page you're on ([setup](docs/EXTENSION.md)) |

<div align="center">

<img src="docs/images/mobile.png" alt="Four phone screens: the library in list and grid layouts with the player docked at the bottom, a transcript search, and a video opened at the matching moment with its transcript" width="100%" />

</div>

## Research with an AI agent

Turn your transcribed library into something an AI agent can research. Connect Claude Code, LM
Studio, Cursor or any other MCP client and ask:

> *What has this podcast said about interest rates since 2024, and has its view changed?*

The answer comes back as a summary plus an evidence table, every quote linked to the exact second on
YouTube and in YT-Hoarder's own player. The tools are read-only, each token sees only its user's
library, and YT-Hoarder itself never calls an AI service.

It is on in a new install: create a token from the account menu → **Access Tokens** → **AI agent
(MCP)**, and the dialog shows the exact command to connect. Details in
[`docs/CONFIGURATION.md`](docs/CONFIGURATION.md#ai-agents-mcp).

## Installation

**Prerequisites:** [Docker](https://docs.docker.com/get-docker/) with Compose v2, `openssl`, and
`curl` or `wget`. The image runs on x86-64 and ARM64 (Apple Silicon, Raspberry Pi 5).

```bash
wget https://raw.githubusercontent.com/kkuhlmann/yt-hoarder/main/setup.sh
bash setup.sh        # or: bash setup.sh -y to accept every default
```

The script creates `./yt-hoarder/`, asks for media paths and a Whisper model, then pulls the image
and starts the app. Run `bash setup.sh --help` for the flags.

Open <http://localhost:8000> and register: the first account becomes admin, later ones need its
approval.

**Update** from the install directory:

```bash
docker compose -f docker-compose.published.yml pull && docker compose -f docker-compose.published.yml up -d
```

Updates are opt-in, and they are also how you get a newer yt-dlp. To build from source, see
[`CONTRIBUTING.md`](CONTRIBUTING.md); to write the Compose files by hand, see
[`docs/MANUAL_SETUP.md`](docs/MANUAL_SETUP.md).

## Documentation

| Guide | Covers |
|---|---|
| [Usage](docs/USAGE.md) | Tabs, download and subscription options, search, play history, transcripts |
| [Configuration](docs/CONFIGURATION.md) | `config.yml`, live settings, throttling, release pinning, AI agents |
| [Offline mode](docs/OFFLINE.md) | HTTPS setup, saving media to a phone, what works offline |
| [Browser extension](docs/EXTENSION.md) | Installing and connecting the Chrome and Firefox extension |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Failed downloads, admin lockout, password recovery |
| [Contributing](CONTRIBUTING.md) | Dev setup, tests, building from source |

Most download failures are fixed by updating to get a newer yt-dlp.

## Support

YT-Hoarder is free, open source, and built in my spare time. If it's useful to you, a ⭐ on GitHub
helps more than you'd think. And if you'd like to buy me a coffee, it's genuinely appreciated —
never expected.

<div align="center">

<a href="https://buymeacoffee.com/yt.hoarder"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black" alt="Buy me a coffee" /></a>

</div>

## License

[GNU AGPL v3.0](LICENSE) — running a modified version of YT-Hoarder as a network service requires
making the source of your modifications available to its users.

The published Docker images include GPL-licensed `ffmpeg`/`ffprobe` binaries from
[yt-dlp/FFmpeg-Builds](https://github.com/yt-dlp/FFmpeg-Builds); their source and licenses are
available at that repository. The download helper is adapted from
[tubearchivist](https://github.com/tubearchivist/tubearchivist) (GPL-3.0).
