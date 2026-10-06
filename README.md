# ⚡ Blockhost CLI

> **Blockhost Studio, in your terminal — and the deployment CLI for Blockhost Cloud.**  
> *Vibe-code in Studio, hack locally with `bh`, and ship instantly to production.*

---

## 🌟 Overview

**Blockhost CLI** (command: `bh`) is a developer-first terminal AI pair programmer and the official CLI for Blockhost Cloud. It ships with a full-screen [Textual](https://textual.textualize.io/) interface — streamed assistant output, inline tool-call blocks, and diff-before-approval file edits — with a plain output mode (`--tui minimal`) for piped/CI use. Blockhost CLI bridges the gap between AI code synthesis and cloud deployments:

- 🤖 **Interactive AI Assistant**: Powered by local or cloud LLMs (GLM, Claude, GPT, Groq, Ollama) with tool execution (file editing, terminal commands, web search, MCP).
- 🔐 **Unified Authentication**: One **Blockhost** account works across Blockhost Studio, Blockhost Cloud, and the CLI, with built-in 6-digit email OTP verification. `bh whoami` shows your account and remaining platform credits.
- ⚡ **Zero-Config Dev Server**: `bh dev` runs with automatic reload, file watching, and intelligent port collision detection.
- 🚀 **Instant Cloud Deployments**: `bh deploy` packages your project and deploys to Blockhost PaaS with auto-provisioned Let's Encrypt SSL via Caddy.
- 📜 **Contextual Persistence**: Project-scoped conversation history in SQLite with session resumption (`bh resume`).

---

## 📦 Installation

```bash
# From PyPI (recommended)
pipx install blockhost-cli

# Upgrade
pipx upgrade blockhost-cli

# Or from source
git clone https://github.com/seems/blockhost-cli.git
cd blockhost-cli
uv pip install -e .
```

Verify installation:
```bash
bh --version
bh --help
```

The CLI checks PyPI at most once a day and prints a one-line notice when a
newer release is available (disable with `BLOCKHOST_SKIP_UPDATE_CHECK=1`).

---

## 🚀 Quick Start

### 1. Authenticate with Your Cloud Account
```bash
bh login
```
If your email is not yet verified, the CLI will automatically prompt you for your 6-digit verification code:
```text
▲ Blockhost CLI • Blockhost Cloud Platform
! No active login found. Please sign in to your Blockhost account:

? Email: developer@example.com
? Password: ••••••••••••

! Email Verification Required
A 6-digit verification code has been sent to developer@example.com.

? Enter 6-digit verification code: 554952
✔ Logged in as Developer <developer@example.com>
```

Check your identity anytime:
```bash
bh whoami
```

### 2. Start Chatting with AI
```bash
bh
```
```text
╭──────────────────────────────────────────────────────────────────────────────╮
│         BLOCKHOST  •  glm-5.3-flash  •  developer@example.com              │
╰──────────────────────────────────────────────────────────────────────────────╯

❯ create a FastAPI endpoint that parses markdown and returns HTML
```

Or pass a one-shot instruction:
```bash
bh "add CORS middleware to main.py"
```

---

## 🛠️ CLI Reference

### 🤖 AI Coding & Sessions
| Command | Description |
| :--- | :--- |
| `bh` | Launch the interactive coding assistant (enforces login). |
| `bh chat [PROMPT]` | Chat or run a single instruction. |
| `bh resume [SESSION_ID]` | Interactively pick and resume past conversations filtered by linked project. |

#### In-Chat Slash Commands
- `/exit`, `/quit` — Exit chat session.
- `/clear` — Clear terminal screen.
- `/new` — Start a fresh conversation session.
- `/resume` — Fuzzy pick a previous conversation.
- `/model [NAME]` — View or switch the active LLM.
- `/config` — Inspect current configuration.

---

### ☁️ Cloud & Ecosystem Commands

| Command | Description |
| :--- | :--- |
| `bh login` | Sign in with your Blockhost credentials (supports inline OTP verification). |
| `bh logout` | Sign out and clear stored credentials (`~/.config/blockhost/auth.json`). |
| `bh whoami` | Show authenticated user, email, and connected API endpoint. |
| `bh projects` (or `bh ls`) | List all your projects deployed on Blockhost Cloud. |
| `bh link` | Interactively link the current local directory to a cloud project. |
| `bh unlink` | Disconnect the current directory from its cloud project. |
| `bh pull` | Pull files from your Blockhost Studio workspace into your local workspace. |
| `bh dev` | Start the local hot-reloading dev server with port collision detection. |
| `bh deploy` | Bundle and deploy your application directly to Blockhost PaaS. |
| `bh logs` | Stream live runtime logs from Blockhost containers. |

---

## 🏗️ Ecosystem Architecture

Blockhost CLI operates as the terminal client within a unified 3-tier ecosystem:

```
┌────────────────────────────────────────────────────────┐
│              UNIFIED POSTGRESQL / USERS DB             │
│ id, email, auth_hash, nickname, email_verified_at, ... │
└───────────────────────────▲────────────────────────────┘
                            │
              ┌─────────────┴─────────────┐
              ▼                           ▼
 ┌───────────────────────────┐ ┌───────────────────────────┐
 │     BLOCKHOST STUDIO      │ │      BLOCKHOST CLOUD      │
 │  • AI Code Generation     │ │  • Bare-Metal & Cloud VMs │
 │  • Workspaces & Sync      │ │  • Caddy Auto-SSL Routing │
 │  • 6-digit Email OTP Auth │ │  • Container Hypervisor   │
 └─────────────▲─────────────┘ └─────────────▲─────────────┘
               │                             │
               │        Blockhost CLI        │
               └──────────────┬──────────────┘
                              │
                    ┌─────────▼─────────┐
                    │    LOCAL SYSTEM   │
                    │ ~/.config/        │
                    │ blockhost/…       │
                    └───────────────────┘
```

1. **Blockhost Studio**: The visual canvas for vibe-coding and rapid prototyping.
2. **Blockhost CLI**: The hacker's terminal tool for local refinement, debugging, and terminal automation.
3. **Blockhost Cloud**: The compute engine that runs the containers, custom domains, and managed databases.

---

## ⚙️ Configuration

Blockhost CLI stores state in standard user configuration directories:
- **Credentials**: `~/.config/blockhost/auth.json`
- **Session History**: `~/.config/blockhost/sessions.db` (SQLite)
- **Local Project Link**: `.blockhost/project.json` (inside linked project roots; legacy `.tiaga/` is still read)

### Environment Variables
- `TRIVIA_API_URL` / `BLOCKHOST_API_URL` — Blockhost Cloud control plane (default: `https://blockhost.io`).
- `OPENAI_API_KEY` / `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` — API keys for local inference fallback.

### Interface Modes
- `auto` (default) — full-screen Textual TUI when attached to a terminal, plain output otherwise.
- `--tui textual` — force the TUI; `--tui minimal` — force plain, scrollback-friendly output (CI/pipes).

### In the TUI
- Type `/` for the **command palette** (filter with typing, ↑/↓ to move, Enter to run; `ctrl+p` focuses it).
- `/model` opens the **model switcher** for your current provider — presets with descriptions, or type your own.
- `ctrl+m` (or `/provider`) opens **Connect a provider** — search NVIDIA NIM / Zhipu GLM / OpenAI / Anthropic / Groq / Ollama / LM Studio / vLLM / custom. Base URLs are set automatically from the preset (editable for custom endpoints), and the API key is only asked when you don't already have a compatible one. Paste with `ctrl+v`.
- The **status line** under the prompt shows the active model and provider at all times.
- `/sessions` lists saved sessions by title (latest at the bottom, current one marked); bare `/resume` opens an **in-TUI session picker** (↑/↓ + Enter), and `/resume <short-id>` accepts the short ids shown in the list.
- `ctrl+v` pastes from the system clipboard; `ctrl+c` copies the last response — press it **twice** to quit (`ctrl+q` also quits).

---

## 📄 License

MIT License. Designed with ❤️ by the Seems engineering team.