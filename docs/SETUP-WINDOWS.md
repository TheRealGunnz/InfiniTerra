# InfiniTerra — Windows Setup

Recommended: **Docker Desktop + WSL2** (matches production path exactly).
Bare-Python alternative for dev/testing.

---

## Path A — Docker Desktop (recommended)

```powershell
# 1. Docker Desktop (winget, admin PowerShell)
winget install -e --id Docker.DockerDesktop
# log out/in once so group membership applies; launch Docker Desktop

# 2. Code + dirs (PowerShell)
cd $env:USERPROFILE
mkdir infiniterra; cd infiniterra
git clone <repo-url> .
mkdir deploy\data, deploy\rar-tmp

# 3. Environment
copy .env.example deploy\.env
notepad deploy\.env                  # fill per docs\CONFIGURATION.md

# 4. Config secret
powershell -c "[Convert]::ToBase64String((1..32|%{Get-Random -Max 256}))" > deploy\.infiniterra-secret

# 5. Launch
cd deploy
docker compose up -d
curl http://localhost:8000/healthz
```

---

## Path B — Bare Python

```powershell
# 1. Python 3.12+ (winget)
winget install -e --id Python.Python.3.12
# close/reopen PowerShell so PATH refreshes

# 2. RAR tooling (only needed for multi-volume NZB playback)
winget install -e --id 7zip.7zip     # 7z covers unar's role for most sets

# 3. App
cd $env:USERPROFILE\infiniterra
py -3.12 -m venv .venv
.venv\Scripts\pip.exe install -r requirements.lock

copy .env.example .env
notepad .env

powershell -c "[Convert]::ToBase64String((1..32|%{Get-Random -Max 256}))" > .infiniterra-secret

.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

### Windows service (optional)

Use NSSM or Task Scheduler for auto-start — Docker Desktop's own autostart
is simpler if you're already on Path A.

### Public exposure

```powershell
winget install -e --id Cloudflare.cloudflared
cloudflared tunnel login
# then deploy\DEPLOY.md §8 for tunnel create + ingress
```

> Windows notes: `deploy/rar-tmp` chown isn't needed (Docker Desktop maps
> uid transparently); `--env-file` must be a plain Windows path; the
> `configure` page works fine from `http://localhost:8000/configure`.
