# InfiniTerra — Production Deployment Guide

Target: invite-only public Stremio addon behind a Cloudflare Tunnel.
Host: Debian 13 minimal on bare metal (i9-9700k / 64GB / NVMe / 1Gbps).

```
Internet → Cloudflare edge (DDoS, WAF, Access OTP on /configure)
        → cloudflared tunnel (outbound-only, zero open ports)
        → localhost:8000 (InfiniTerra, single uvicorn worker — CometNet needs one node identity)
```

---

## 1. Flash Debian 13

**Download:** <https://www.debian.org/distrib/netinst> — the amd64 **netinst** ISO
(`debian-13.x.x-amd64-netinst.iso`, ~700MB). Flash with Balena Etcher / `dd`.

Install notes (what actually matters):
- Unselect all "Debian desktop environment" options — keep only **SSH server** + **standard system utilities**
- Create a non-root user; set a **non-standard SSH port** or plan key-only auth
- Static IP or DHCP reservation on your router for this box

## 2. Base packages

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y curl git ufw fail2ban unattended-upgrades ca-certificates
```

## 3. Docker + compose plugin

```bash
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/debian trixie stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt update && sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker $USER && newgrp docker
```

## 4. Firewall — almost nothing needed (that's the point)

```bash
sudo ufw default deny incoming && sudo ufw default allow outgoing
sudo ufw allow from 192.168.0.0/16 to any port 22 proto tcp   # SSH, LAN only
sudo ufw enable
```

No public ports — cloudflared is outbound-only. `fail2ban` covers SSH on the LAN.

## 4b. State migration — DO NOT SKIP (fresh deploys)

The container is disposable; `deploy/data/` + the secret file are not. Before first boot:

```bash
# From the machine you developed on — preserve CometNet identity, pools,
# reputation, and the imported DMM database:
rsync -a ~/infiniterra/data/            /opt/infiniterra/deploy/data/
rsync -a ~/infiniterra/.infiniterra-secret /opt/infiniterra/deploy/
```

- **`.infiniterra-secret`** — if lost, every encrypted config URL ever generated dies
- **`data/cometnet/`** — node private key + state. Skipping = new node_id, reputation resets to 100, all pool memberships lost
- **`data/dmm.db` + `dmm-repo/`** — skipping = 1.6GB clone + ~30min decode on first boot (it self-heals, just slowly)

## 5. Deploy InfiniTerra

```bash
sudo mkdir -p /opt/infiniterra && sudo chown $USER /opt/infiniterra
cd /opt/infiniterra
git clone <your-repo> .            # or rsync your dev copy in
cp deploy/.env.example deploy/.env
cp .env deploy/.env                # your existing service keys/config
nano deploy/.env                   # set TUNNEL_TOKEN, INFINITERRA_BASE_URL, COMETNET_ADVERTISE_URL
cp .infiniterra-secret deploy/.infiniterra-secret   # MUST exist before `up` — an absent
                                                    # file becomes an empty directory and
                                                    # silently regenerates keys every boot
chmod 600 deploy/.env deploy/.infiniterra-secret
mkdir -p deploy/data deploy/rar-tmp
sudo chown 1000:1000 deploy/data deploy/rar-tmp   # container runs as uid 1000 —
                                                 # root-owned dirs break DMM + RAR staging
docker compose -f deploy/docker-compose.yml up -d --build
```

Volumes persist in `deploy/data/` (dmm.db, cometnet state/keys) and the secret file
keeps encrypted config URLs valid across rebuilds.

**NEVER run the root `docker-compose.yml` on the server** — it's the dev variant; it
publishes 8000/8181/9117 on 0.0.0.0 and Docker bypasses ufw. Only `deploy/docker-compose.yml`
is hardened (non-root, read-only, cap-dropped, LAN-bound port).

## 6. Cloudflare Tunnel

1. Zero Trust dashboard → **Networks → Tunnels → Create** → cloudflared → copy the token → `TUNNEL_TOKEN` in `deploy/.env`
2. Public hostname: `<YOUR_DOMAIN>` → service `http://infiniterra:8000` (the compose network resolves the container name)
3. **Access → Applications → Add**: `/configure`, `/api/*` → policy "Emails = you@…" → OTP gate before the admin UI exists publicly. `/manifest.json`, `/stream/*`, `/cometnet/ws` stay open.

Restart: `docker compose -f deploy/docker-compose.yml up -d`

## 7. Cloudflare settings (free tier)

- **Security → Rate limiting**: e.g. 300 req/min per IP on `*` path — normal Stremio traffic is bursty-short, floods get cut at the edge
- **Security → Bots**: Bot Fight Mode ON
- **SSL/TLS**: Full (strict) — tunnel handles origin cert
- WS already works on free tier — that's the CometNet path (`ADVERTISE_URL` in `deploy/.env` already set)

## 8. Verify

```bash
curl -s http://127.0.0.1:8000/healthz
curl -s https://<YOUR_DOMAIN>/manifest.json
curl -s https://<YOUR_DOMAIN>/cometnet/stats    # peers/torrents/pools live
```

`docker compose -f deploy/docker-compose.yml logs -f` to watch.

## 8b. Go-live checklist — before inviting anyone

- [ ] `data/` + `.infiniterra-secret` seeded (§4b)
- [ ] Cloudflare **Access** covers `/configure` + `/api/*` (your email only)
- [ ] **Rate limiting** rule active (≈300 req/min/IP) + Bot Fight Mode ON
- [ ] `/manifest.json` loads over the tunnel; `/stream/…` returns results
- [ ] `/cometnet/stats` shows your existing node_id + pools (not a fresh one)
- [ ] Watch `docker compose -f deploy/docker-compose.yml logs -f` during the first day

## 9. Optional hardening (5 min)

```bash
sudo dpkg-reconfigure unattended-upgrades    # auto security updates
# /etc/ssh/sshd_config: PermitRootLogin no, PasswordAuthentication no (after keys set)
```

## Notes for scale

- `--workers=1` is REQUIRED while CometNet is on — each worker would spawn its own node instance under the same identity key and peers would reject the duplicate connections. The event loop still handles thousands of concurrent connections; I/O-bound work doesn't need multiple workers. If you disable CometNet later, bump workers freely.
- If user counts really reach thousands, the *same compose file* moves to a VPS unchanged — home 1Gbps and Cloudflare-free are the limits, not the 9700k
- `dmm` auto-updates via git deltas every 6h inside the container — no cron needed
