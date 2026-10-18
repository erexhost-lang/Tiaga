# ⚡ Blockhost CLI (`bh`)

> **The Terminal AI Pair Programmer & Cloud Deployment Engine for the Blockhost Ecosystem.**  
> *Vibe-code in Studio, hack locally with `bh`, and ship directly to Blockhost Cloud with a single command.*

---

## 🌐 The Blockhost Ecosystem

Blockhost CLI (`bh`) is the developer's terminal interface to the unified **Blockhost Ecosystem**:

```
┌───────────────────────────────────────────────────────────────────────────────────┐
│                           CENTRAL IDENTITY & WALLET                               │
│         Argon2id SSO • 6-Digit Email OTP • RS256/HMAC JWT • Platform Credits      │
└────────────────────────────────────────┬──────────────────────────────────────────┘
                                         │
        ┌────────────────────────────────┼────────────────────────────────┐
        ▼                                ▼                                ▼
┌──────────────────────┐      ┌──────────────────────┐      ┌──────────────────────┐
│   BLOCKHOST STUDIO   │      │    BLOCKHOST CLI     │      │   BLOCKHOST CLOUD    │
│  (AI Vibe-Coding IDE)│      │  (Terminal AI & Dev) │      │  (Core PaaS Engine)  │
│                      │      │                      │      │                      │
│ • Natural Language UI│◄────►│ • Terminal AI (`bh`) │◄────►│ • Dynamic Ingress    │
│ • Docker Sandboxes   │ sync │ • Local Dev Server   │ push │ • Blue/Green Deploys │
│ • Live Web Preview   │`pull`│ • 1-Command Deploy   │`dep` │ • Managed Databases  │
│ • 1-Click Publishing │      │ • Context Memory     │      │ • Rate-Limit Guards  │
└──────────────────────┘      └──────────────────────┘      └──────────┬───────────┘
                                                                       │
                                                                       ▼
                                                            ┌──────────────────────┐
                                                            │ BLOCKHOST CLOUD VPS  │
                                                            │ (Dedicated Compute)  │
                                                            │                      │
                                                            │ • Bare-Metal / VPS   │
                                                            │ • Automated SSH/UFW  │
                                                            │ • In-VM Metrics Agent│
                                                            │ • Abuse Mitigation   │
                                                            └──────────────────────┘
```

### The 4 Ecosystem Pillars:
1. **[Blockhost PaaS](file:///home/seems/blockhost)**: The central compute engine, blue/green container runner, Caddy reverse proxy, and PostgreSQL/Redis database cluster.
2. **[Blockhost CLI (`bh`)](file:///home/seems/Tiaga)** *(this repository)*: The hacker's terminal tool for local refinement, AI assistance, offline hacking, and deployment triggering.
3. **[Blockhost Studio](file:///home/seems/trivia)**: The web-based visual canvas for rapid AI vibe-coding and instant browser sandboxing.
4. **[Blockhost Cloud VPS](file:///home/seems/blockhost-vps)**: Dedicated raw compute, automated SSH hardening, and in-VM monitoring for mission-critical deployments.

---

## 🌟 What is Blockhost CLI?

**Blockhost CLI** (command: `bh` or `blockhost`) bridges the gap between terminal AI coding and live cloud deployments. It features a full-screen [Textual](https://textual.textualize.io/) terminal user interface (TUI) with streaming assistant responses, inline diff reviews, syntax highlighting, and an automated cloud deployment pipeline:

- 🤖 **Multi-Provider AI Pair Programmer**: Native support for **GLM, Claude, GPT-4o, Groq, Ollama, NVIDIA NIM, and local vLLM**.
- 🔐 **Unified SSO & OTP**: Sign in once with `bh login` using your Blockhost account (Argon2id + 6-digit email OTP).
- 🔄 **Studio Workspace Sync**: `bh pull <project-id>` syncs your Blockhost Studio visual code down to your local directory.
- ⚡ **Zero-Config Dev Server**: `bh dev` provides instant hot-reloading with intelligent port collision handling.
- 🚀 **1-Command Cloud Deploy**: `bh deploy` packages your local repository, ships it to Blockhost PaaS, and outputs an auto-SSL HTTPS URL.
- 🛡️ **Built-in Rate-Limit & Cooldown Awareness**: Respects the platform's 2-minute build cooldown and reports exact countdowns if triggered.

---

## 📦 Installation

```bash
# Recommended via pipx
pipx install blockhost-cli

# Or install from source
git clone https://github.com/seems/Tiaga.git blockhost-cli
cd blockhost-cli
uv pip install -e .
```

Verify installation:
```bash
bh --version
bh --help
```

---

## 🚀 Quick Start Guide

### 1. Authenticate with Your Cloud Account
```bash
bh login
```
If your account requires verification, the CLI interactively prompts for your 6-digit email code:
```text
▲ Blockhost CLI • Blockhost Cloud Platform
? Email: developer@example.com
? Password: ••••••••••••
! Email Verification Required
A 6-digit verification code has been sent to developer@example.com.
? Enter 6-digit verification code: 554952
✔ Logged in as Developer <developer@example.com>
```

Check your identity and wallet balance anytime:
```bash
bh whoami
```

### 2. Start Interactive AI Coding
```bash
bh
```
Or run a one-shot terminal command:
```bash
bh "Create a FastAPI app with JWT authentication and Dockerfile"
```

### 3. Sync from Studio & Ship to Cloud
```bash
# Pull an app you prototyped in Blockhost Studio:
bh pull <project-id>

# Run it locally:
bh dev

# Deploy live to Blockhost PaaS:
bh deploy
```

---

## 🛠️ Command Reference

### 🤖 AI Coding & Sessions
| Command | Description |
| :--- | :--- |
| `bh` | Launch the interactive terminal coding assistant. |
| `bh chat [PROMPT]` | Execute a single instruction or conversation turn. |
| `bh resume [ID]` | Interactively pick and resume past sessions filtered by project. |

#### In-Chat Slash Commands & Shortcuts
- `/model [NAME]` — View or switch the active LLM.
- `ctrl+m` (or `/provider`) — Quick-connect providers (NVIDIA, Zhipu GLM, OpenAI, Anthropic, Ollama).
- `/sessions` — List saved conversation sessions.
- `/clear` — Clear terminal screen.
- `ctrl+p` — Open command palette.
- `ctrl+v` — Paste from system clipboard.
- `ctrl+c` (twice) or `ctrl+q` — Safely exit.

---

### ☁️ Cloud & Platform Operations
| Command | Description |
| :--- | :--- |
| `bh login` | Sign in with email, password, and 6-digit OTP verification. |
| `bh logout` | Sign out and clear cached credentials. |
| `bh whoami` | Show active account, connected PaaS API, and credit balance. |
| `bh projects` (`bh ls`) | List all projects belonging to your account. |
| `bh pull [ID]` | Download and unpack a Blockhost Studio workspace locally. |
| `bh link` / `bh unlink` | Associate or dissociate the current folder with a cloud app. |
| `bh dev` | Start local hot-reload dev server with collision handling. |
| `bh deploy` | Bundle workspace and deploy to Blockhost PaaS with auto-TLS. |
| `bh logs` | Stream live runtime logs from your cloud container. |

---

## ⚙️ Configuration & Files

- **Credentials**: `~/.config/blockhost/auth.json`
- **Session History**: `~/.config/blockhost/sessions.db` (SQLite)
- **Local Project Link**: `.blockhost/project.json`
- **Environment Flags**:
  - `BLOCKHOST_API_URL` — Custom PaaS endpoint (default: `https://blockhost.io` or `http://localhost:8080`).
  - `BLOCKHOST_SKIP_UPDATE_CHECK=1` — Suppress daily PyPI upgrade check.

---

## 📄 License
MIT License. Designed with ❤️ by Seems Engineering.