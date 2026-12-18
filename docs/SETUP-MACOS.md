# InfiniTerra — macOS Setup

Two paths: **Docker Desktop (recommended)** or **bare Python via Homebrew**.

---

## Path A — Docker Desktop

```bash
# 1. Install Docker Desktop
brew install --cask docker
open -a Docker            # launch once to complete setup

# 2. Code + dirs
mkdir -p ~/infiniterra && cd ~/infiniterra
git clone <repo-url> .
mkdir -p deploy/data deploy/rar-tmp
sudo chown -R 1000:1000 deploy/data deploy/rar-tmp   # container runs as uid 1000

# 3. Environment
cp .env.example deploy/.env
open -a TextEdit deploy/.env   # or nano — fill per docs/CONFIGURATION.md
chmod 600 deploy/.env

# 4. Config secret
openssl rand -base64 32 > deploy/.infiniterra-secret
chmod 600 deploy/.infiniterra-secret

# 5. Launch
cd deploy && docker compose up -d
curl -s http://localhost:8000/healthz
```

---

## Path B — Bare Python (Homebrew)

```bash
# 1. Dependencies
brew install python@3.12 git unar p7zip

# 2. App
cd ~/infiniterra
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock

# 3. Environment
cp .env.example .env && nano .env
openssl rand -base64 32 > .infiniterra-secret && chmod 600 .infiniterra-secret

# 4. Run
INFINITERRA_BASE_URL=http://localhost:8000 .venv/bin/uvicorn \
  app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

### launchd service (persistent bare install)

```xml
<!-- ~/Library/LaunchAgents/io.infiniterra.plist -->
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>io.infiniterra</string>
  <key>ProgramArguments</key><array>
    <string>/Users/YOU/infiniterra/.venv/bin/uvicorn</string>
    <string>app.main:app</string>
    <string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>8000</string>
    <string>--env-file</string><string>/Users/YOU/infiniterra/.env</string>
  </array>
  <key>WorkingDirectory</key><string>/Users/YOU/infiniterra</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict></plist>
```

```bash
launchctl load ~/Library/LaunchAgents/io.infiniterra.plist
```

### Public exposure on macOS

```bash
brew install cloudflared
cloudflared tunnel login
# then follow deploy/DEPLOY.md §8 for tunnel create + ingress
```
