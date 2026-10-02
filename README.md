# ⚡ Tiaga CLI

> **The AI Coding Assistant and Cloud Platform CLI for Modern Python**  
> *Vibe-code on the web, hack locally in your terminal, and ship instantly to production.*

---

## 🌟 Overview

**Tiaga** is a developer-first terminal CLI and AI pair programmer. It ships with a full-screen [Textual](https://textual.textualize.io/) interface — streamed assistant output, inline tool-call blocks, and diff-before-approval file edits — with a plain output mode (`--tui minimal`) for piped/CI use. Tiaga bridges the gap between AI code synthesis and cloud deployments:

- 🤖 **Interactive AI Assistant**: Powered by local or cloud LLMs (GLM, Claude, GPT, Groq, Ollama) with tool execution (file editing, terminal commands, web search, MCP).
- 🔐 **Unified Authentication**: One **Blockhost** account works across Trivia, Blockhost, and Tiaga, with built-in 6-digit email OTP verification. `tiaga whoami` shows your account and remaining platform credits.
- ⚡ **Zero-Config Dev Server**: `tiaga dev` runs with automatic reload, file watching, and intelligent port collision detection.
- 🚀 **Instant Cloud Deployments**: `tiaga deploy` packages your project and deploys to Blockhost PaaS with auto-provisioned Let's Encrypt SSL via Caddy.
- 📜 **Contextual Persistence**: Project-scoped conversation history in SQLite with session resumption (`tiaga resume`).

---

## 📦 Installation

```bash
# From PyPI (recommended, once published)
pipx install tiaga

# Or from source
git clone https://github.com/seems/Tiaga.git
cd Tiaga
uv pip install -e .
```

Verify installation:
```bash
tiaga --help
```

---

## 🚀 Quick Start

### 1. Authenticate with Your Cloud Account
```bash
tiaga login
```
If your email is not yet verified, Tiaga will automatically prompt you for your 6-digit verification code:
```text
▲ Tiaga CLI • Blockhost Cloud Platform
! No active login found. Please sign in to your Trivia / Blockhost account:

? Email: developer@example.com
? Password: ••••••••••••

! Email Verification Required
A 6-digit verification code has been sent to developer@example.com.

? Enter 6-digit verification code: 554952
✔ Logged in as Developer <developer@example.com>
```

Check your identity anytime:
```bash
tiaga whoami
```

### 2. Start Chatting with AI
```bash
tiaga
```
```text
╭──────────────────────────────────────────────────────────────────────────────╮
│           TIAGA  •  gemma4:31b-cloud  •  developer@example.com               │
╰──────────────────────────────────────────────────────────────────────────────╯

❯ create a FastAPI endpoint that parses markdown and returns HTML
```

Or pass a one-shot instruction:
```bash
tiaga "add CORS middleware to main.py"
```

---

## 🛠️ CLI Reference

### 🤖 AI Coding & Sessions
| Command | Description |
| :--- | :--- |
| `tiaga` | Launch the interactive coding assistant (enforces login). |
| `tiaga chat [PROMPT]` | Chat or run a single instruction. |
| `tiaga resume [SESSION_ID]` | Interactively pick and resume past conversations filtered by linked project. |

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
| `tiaga login` | Sign in with your Trivia / Blockhost credentials (supports inline OTP verification). |
| `tiaga logout` | Sign out and clear stored credentials (`~/.config/seems-tiaga/auth.json`). |
| `tiaga whoami` | Show authenticated user, email, and connected API endpoint. |
| `tiaga projects` (or `tiaga ls`) | List all your projects deployed on Blockhost Cloud. |
| `tiaga link` | Interactively link the current local directory to a cloud project. |
| `tiaga unlink` | Disconnect the current directory from its cloud project. |
| `tiaga pull` | Pull files from your Trivia web workspace into your local workspace. |
| `tiaga dev` | Start the local hot-reloading dev server with port collision detection. |
| `tiaga deploy` | Bundle and deploy your application directly to Blockhost PaaS. |
| `tiaga logs` | Stream live runtime logs from Blockhost containers. |

---

## 🏗️ Ecosystem Architecture

Tiaga operates as the terminal client within a unified 3-tier ecosystem:

```
┌────────────────────────────────────────────────────────┐
│              UNIFIED POSTGRESQL / USERS DB             │
│ id, email, auth_hash, nickname, email_verified_at, ... │
└───────────────────────────▲────────────────────────────┘
                            │
              ┌─────────────┴─────────────┐
              ▼                           ▼
 ┌───────────────────────────┐ ┌───────────────────────────┐
 │        TRIVIA API         │ │      BLOCKHOST PAAS       │
 │  • AI Code Generation     │ │  • Bare-Metal & Cloud VMs │
 │  • Workspaces & Sync      │ │  • Caddy Auto-SSL Routing │
 │  • 6-digit Email OTP Auth │ │  • Container Hypervisor   │
 └─────────────▲─────────────┘ └─────────────▲─────────────┘
               │                             │
               │        Tiaga CLI            │
               └──────────────┬──────────────┘
                              │
                    ┌─────────▼─────────┐
                    │    LOCAL SYSTEM   │
                    │ ~/.config/seems-  │
                    │ tiaga/auth.json   │
                    │ tiaga/sessions.db │
                    └───────────────────┘
```

1. **Trivia Web**: The visual canvas for vibe-coding and rapid prototyping.
2. **Tiaga CLI**: The hacker's terminal tool for local refinement, debugging, and terminal automation.
3. **Blockhost**: The compute engine that runs the containers, custom domains, and managed databases.

---

## ⚙️ Configuration

Tiaga stores state in standard user configuration directories:
- **Credentials**: `~/.config/seems-tiaga/auth.json`
- **Session History**: `~/.config/seems-tiaga/sessions.db` (SQLite)
- **Local Project Link**: `.blockhost/project.json` (inside linked project roots; legacy `.tiaga/` is still read)

### Environment Variables
- `TRIVIA_API_URL` / `BLOCKHOST_API_URL` — Blockhost control plane (default: `https://trivia.ryzn.pro`).
- `OPENAI_API_KEY` / `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` — API keys for local inference fallback.

### Interface Modes
- `auto` (default) — full-screen Textual TUI when attached to a terminal, plain output otherwise.
- `--tui textual` — force the TUI; `--tui minimal` — force plain, scrollback-friendly output (CI/pipes).

---

## 📄 License

MIT License. Designed with ❤️ by the Seems engineering team.