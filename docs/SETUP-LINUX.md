# InfiniTerra — Linux Setup

Line-by-line instructions for Debian/Ubuntu (`apt`) and Fedora/RHEL (`dnf`).
Two install paths: **Docker (recommended)** or **bare Python**.

---

## 0. What you need

| Requirement | Version |
|---|---|
| Python | 3.12+ (bare path) |
| Docker Engine + Compose plugin | any current (Docker path) |
| RAM | 1 GB minimum, 2 GB recommended |
| Disk | ~3 GB (app + DMM hashlist clone grows to ~2 GB) |

---

## Path A — Docker (recommended)

### Debian / Ubuntu

```bash
# 1. Docker Engine
sudo apt update
sudo apt install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker $USER && newgrp docker

# 2. Code + data dirs
mkdir -p ~/infiniterra && cd ~/infiniterra
git clone <repo-url> .                       # or copy the tree in
mkdir -p deploy/data deploy/rar-tmp
sudo chown 1000:1000 deploy/data deploy/rar-tmp

# 3. Environment
cp .env.example deploy/.env
nano deploy/.env                             # fill in per docs/CONFIGURATION.md
chmod 600 deploy/.env

# 4. Config secret (Fernet key — backs all config tokens)
openssl rand -base64 32 | tee deploy/.infiniterra-secret
chmod 600 deploy/.infiniterra-secret

# 5. Launch
cd deploy
docker compose up -d
docker compose logs -f infiniterra           # Ctrl+C to detach

# 6. Verify
curl -s http://localhost:8000/healthz        # → {"ok":true}
curl -s http://localhost:8000/manifest.json | head -c 200
```

### Fedora / RHEL

```bash
# 1. Docker Engine
sudo dnf install -y dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/fedora/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker $USER && newgrp docker

# 2–6. identical to Debian/Ubuntu block above
```

### Open to the public

Follow `deploy/DEPLOY.md` §8 — Cloudflare Tunnel is the supported path
(no open ports, no TLS cert management). Set `INFINITERRA_ADMIN_TOKEN` first;
`/api/*` is open without it.

---

## Path B — Bare Python

### Debian / Ubuntu

```bash
sudo apt update
sudo apt install -y python3.12 python3.12-venv git curl
# unar for RAR extraction of multi-volume NZB playback
sudo apt install -y unar par2
```

### Fedora / RHEL

```bash
sudo dnf install -y python3.12 git curl
sudo dnf install -y unar par2cmdline
```

### App setup (both)

```bash
cd ~/infiniterra
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock

cp .env.example .env
nano .env
openssl rand -base64 32 > .infiniterra-secret && chmod 600 .infiniterra-secret

INFINITERRA_BASE_URL=http://localhost:8000 .venv/bin/uvicorn \
  app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

### systemd service (bare path)

```ini
# /etc/systemd/system/infiniterra.service
[Unit]
Description=InfiniTerra Stremio addon
After=network-online.target

[Service]
User=YOUR_USER
WorkingDirectory=/home/YOUR_USER/infiniterra
ExecStart=/home/YOUR_USER/infiniterra/.venv/bin/uvicorn app.main:app \
  --host 127.0.0.1 --port 8000 --env-file .env
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now infiniterra
systemctl status infiniterra
```
