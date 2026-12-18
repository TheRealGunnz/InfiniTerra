# InfiniTerra — Private Server Deployment (Fresh Linux)

Assumptions: **Debian 13 Minimal** (trixie — current stable, chosen for the local
server: lean, Docker-supported, full support to Aug 2028 + LTS 2030), you have `copy.env-backup` (your
production `.env`), and the full repo tree from your private repo.
dnf equivalents in parentheses where they differ.

## 1. System prep

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y ca-certificates curl gnupg git rsync
# (dnf: sudo dnf install -y ca-certificates curl gnupg git rsync)
```

## 2. Docker

```bash
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
  sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo \$VERSION_CODENAME) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker $USER && exec su -l $USER
# (dnf: dnf config-manager --add-repo https://download.docker.com/linux/fedora/docker-ce.repo
#        dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
#        systemctl enable --now docker)
```

## 3. Restore the tree

```bash
mkdir -p ~/infiniterra && cd ~/infiniterra
# pull your PRIVATE repo (or rsync the tree over):
git clone <your-private-repo> .
# restore env from the backup you shipped:
mv copy.env-backup deploy/.env
chmod 600 deploy/.env
# secret file ships separately (never in any repo):
scp you@oldhost:~/infiniterra/.infiniterra-secret deploy/.infiniterra-secret
chmod 600 deploy/.infiniterra-secret
```

## 4. Data dirs (uid-1000 writable — REQUIRED)

```bash
mkdir -p deploy/data deploy/rar-tmp
sudo chown -R 1000:1000 deploy/data deploy/rar-tmp
# migrate existing state if moving from an old box:
rsync -a oldhost:~/infiniterra/data/ deploy/data/
sudo chown -R 1000:1000 deploy/data
```

## 5. Launch

```bash
cd deploy && docker compose up -d && docker compose logs -f infiniterra
curl -s http://localhost:8000/healthz      # {"ok":true}
curl -s http://localhost:8000/manifest.json | head -c 120
```

## 6. Public exposure — Cloudflare Tunnel

```bash
curl -L --output cloudflared.deb \
  https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i cloudflared.deb
cloudflared tunnel login
cloudflared tunnel create infiniterra
# token → TUNNEL_TOKEN= in deploy/.env
# cloudflared-config.yml + DEPLOY.md §8 wire ingress:
#   https://<domain>/cometnet/ws → ws transport
#   https://<domain>/*           → http://localhost:8000
docker compose up -d
```

## 7. Verify the hardening posture

```bash
curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/api/uptime
# → 401 (no token)
curl -s -H "Authorization: Bearer <ADMIN_TOKEN>" http://localhost:8000/api/uptime
# → 200
curl -s http://localhost:8000/healthz
# → {"ok":true}
docker compose ps   # cloudflared + infiniterra up
```

## 8. Post-move checklist

- [ ] `deploy/.env` has `INFINITERRA_BASE_URL=https://<domain>` (not localhost)
- [ ] `TUNNEL_TOKEN` set
- [ ] `deploy/.infiniterra-secret` restored (else ALL config tokens break)
- [ ] `data/` + `rar-tmp` owned by 1000:1000
- [ ] Config tokens still decode (old manifest URL works in Stremio)
- [ ] Anonymous `/api/*` → 401
- [ ] `deploy/` only exposes the tunnel — no `-p 8000:8000` port mapping
- [ ] Cloudflare rate-limit rule + Bot Fight Mode on (bare /stream is public)
- [ ] Any leftover `.env` / `copy.env-backup` deleted from the server checkout

## Solver container (Cloudflare bypass)

Use **Byparr** (turnstile-capable, API-compatible FlareSolverr drop-in):

    docker run -d --name flaresolverr --restart unless-stopped \
      --shm-size=1g --dns 1.1.1.1 --dns 1.0.0.1 \
      -p 127.0.0.1:8191:8191 \
      ghcr.io/thephaseless/byparr:latest

Notes learned the hard way (Debian 13 minimal, 2026-12):
- `--dns` pins are REQUIRED — systemd-resolved's 127.0.0.53 stub is unreachable from containers
- `--shm-size=1g` keeps chromium stable under interactive challenges
- **If nftables.conf sets forward-chain `policy drop`, all container traffic dies**
  (symptoms: "GitHub unreachable", NS_ERROR_UNKNOWN_HOST, every solve timing out).
  Keep forward policy accept — Docker layers its own filtering.
- systemd drop-in so nftables flush never kills docker chains: docker.service.d/after-nftables.conf with After=nftables.service
