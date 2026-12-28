# Jio JIDU6801 + Ricoh SP 210SU Wireless Print Server

Turn a **USB-only Ricoh SP 210SU** monochrome laser printer and an unused **Jio JIDU6801 (AX6000)** router into a **self-contained, driverless wireless print server** with:

- **AirPrint (iOS / iPadOS)** — no app or driver required
- **Default Print Service / Mopria (Android)** — auto-discovered over Wi-Fi
- **Driverless IPP / Bonjour (macOS / Linux)** — no vendor macOS driver required
- **Authenticated React.js Web Upload Portal (HTTPS / TLS 1.2+)** — sign in, drag & drop PDF/PNG/JPG/TXT, choose copies, paper size, **page ranges (`All`, `1`, `2-4`, `1,3,5`)**, fit-to-page, and toner save, with login rate-limiting (5 attempts → 5-min lockout) and live queue status
- **Zero bootloader changes** — runs inside an isolated Alpine Linux `aarch64` chroot on the router's unused `ubi1` flash volume (brick-proof and reboot-persistent)

> [!NOTE]
> All real Wi-Fi SSIDs, passwords, serial numbers, MAC addresses, and router backup dumps are masked or excluded via `.gitignore`. Replace placeholder values (`<...>`) with your own.

---

## Architecture

```mermaid
flowchart LR
    A["ISP Main Router<br/>(Router-1 / 192.168.1.0/24)"] --> B["Secondary AP/Router<br/>(Router-2 / 192.168.0.0/24)"]
    B --> C["Jio JIDU6801<br/>(Print Server Host)"]
    C -->|"USB 2.0 (libusb)"| D["Ricoh SP 210SU<br/>(05ca:044f)"]
    C --> E["Alpine 3.21 aarch64 Chroot<br/>(ubi1:printserver)"]
    E --> F["CUPS 2.4 + rastertoricohsp210<br/>(TCP 631, LAN-only)"]
    E --> G["Avahi mDNS<br/>(AirPrint + Mopria)"]
    H["React.js Web Portal<br/>+ Python API (TCP 8080)"] --> F
```

### Why `rastertoricohsp210`?
The **Ricoh SP 210SU** is a host-based **binary GDI** printer (`GDIJ`/`GJET`/`GDIP`/`GDIB` framing with ITU-T T.82 JBIG1 bands) — even though its USB Device ID advertises `PDL,PCL,PJL`, it does **not** speak PCL.

Standard `jbigkit` trims trailing `0x00` bytes before the final flush, causing the printer to silently drop jobs. This setup uses the patched **`JBG_KEEP_TRAILING_ZEROS=1`** encoder from [`ashrutarora/ricoh-sp210-macos`](https://github.com/ashrutarora/ricoh-sp210-macos), compiled natively for **`aarch64_cortex-a53`**.

---

## Repository Layout

```text
.
├── README.md
├── .gitignore
├── docs/
│   ├── NETWORKING.md        # Multi-router home Wi-Fi hierarchy & AP mode guide
│   ├── SETUP.md             # Full step-by-step installation guide
│   └── TROUBLESHOOTING.md   # Common issues (USB serial quirk, CSS 404, mDNS, etc.)
├── router/
│   ├── etc/
│   │   ├── init.d/printserver
│   │   ├── cups/
│   │   │   ├── cupsd.conf
│   │   │   └── cups-files.conf
│   │   └── avahi/
│   │       ├── avahi-daemon.conf
│   │       └── services/AirPrint-Ricoh.service
│   └── scripts/
│       └── build-filter.sh  # Compiles rastertoricohsp210 inside isolated RAM buildroot
├── server/
│   ├── app.py               # Zero-dependency Python 3 auth + upload/print API
│   └── .env.example
└── web/                     # React.js + Vite frontend
    ├── package.json
    ├── vite.config.js
    ├── index.html
    └── src/
        ├── main.jsx
        ├── App.jsx
        └── styles.css
```

---

## Quick Start

### 1. Router Print Server (JIDU6801)
See [docs/SETUP.md](docs/SETUP.md) for the full walkthrough covering:
1. Enabling root SSH on `GMOBJIO_JIDU6801_R2.0.19.6` (using [`wpfyorg/idu-unlock`](https://github.com/wpfyorg/idu-unlock)) and backing up factory partitions **before** making changes.
2. Creating the isolated `ubi1:printserver` volume (and optional `ubi0:printdata` volume for Ghostscript + fonts).
3. Installing Alpine Linux 3.21 `aarch64` with `cups`, `cups-filters`, `avahi`, `dbus`, and `libusb`.
4. Compiling `rastertoricohsp210` with `JBG_KEEP_TRAILING_ZEROS=1` using `router/scripts/build-filter.sh`.
5. Installing the configs from `router/etc/` and enabling `/etc/init.d/printserver`.

### 2. Web Upload Portal (React.js + Python)
```bash
# 1. Configure credentials (never commit server/.env)
cp server/.env.example server/.env
# Edit server/.env and set a strong PRINT_PASSWORD

# 2. Build the React frontend
cd web
npm install
npm run build
cd ..

# 3. Start the backend (serves both web/dist and /api/*)
python3 server/app.py
```

Open `http://<SERVER_IP>:8080`, sign in with your configured username/password, drag & drop a **PDF, PNG, JPG, or TXT**, pick copies / paper size, and click **Print Now**.

> **Note:** If running the web portal on a separate always-on machine or NAS instead of directly on the router, set `CUPS_SERVER=<JIDU6801_IP>:631` in `server/.env`.

---

## Client Setup (Network Printing)

- **macOS:** System Settings → Printers & Scanners → Add Printer → `Ricoh SP 210SU @ ricoh-print` (or `ipp://<JIDU6801_IP>:631/printers/Ricoh_SP_210SU`).
- **iOS / iPadOS (AirPrint):** Share → Print → `Ricoh SP 210SU @ ricoh-print`.
- **Android (Default Print Service / Mopria):** Print → select `Ricoh SP 210SU @ ricoh-print` (or add manually by IP: `http://<JIDU6801_IP>:631/printers/Ricoh_SP_210SU`).
- **CUPS Web UI (LAN-only):** `http://<JIDU6801_IP>:631/printers/Ricoh_SP_210SU`.

---

## Reboot & Power-Loss Persistence

Restarting the JIDU6801 does **not** break printing:
- The entire Alpine chroot, CUPS config, Avahi service, and `rastertoricohsp210` binary live on persistent UBIFS flash (`ubi1:printserver` + `ubi0:printdata`).
- `/etc/init.d/printserver` (`START=98`) automatically re-mounts volumes, starts `dbus-daemon`, `avahi-daemon`, and `cupsd`, and runs `sync_printer_uri()` to detect the live Ricoh USB URI even if the printer's reported serial changes across restarts.
- Spool, cache, temp, and log directories live in RAM (`/tmp/cups-*`) to prevent NAND flash wear.

---

## Security Checklist

- **Never** expose TCP `631` (CUPS), UDP `5353` (mDNS), or TCP `8088` (HTTPS Web Portal) to the public internet / WAN.
- Keep `cupsd.conf` restricted to your private RFC1918 home subnets (`192.168.x.0/24`).
- Change `PRINT_PASSWORD` in `server/.env` before running the web portal.
- Generate your own TLS cert/key locally (never commit `*.pem` or `*.key`):
  ```sh
  openssl req -x509 -nodes -days 3650 -newkey rsa:2048 \
    -keyout server/key.pem -out server/cert.pem \
    -subj "/CN=ricoh-print.local"
  ```
- Set a strong **root password** on the JIDU6801 (`passwd`) or switch Dropbear to **key-only SSH**, because `idu-unlock` clears the root password during unlock.
- Keep all router partition backups (`AirFiber-*/`), SSH keys, `.pem`/`.key` files, and `.env` files out of git.

---

## Credits

- [`wpfyorg/idu-unlock`](https://github.com/wpfyorg/idu-unlock) — Jio IDU root SSH & partition backup toolkit
- [`ashrutarora/ricoh-sp210-macos`](https://github.com/ashrutarora/ricoh-sp210-macos) — Clean-room `rastertoricohsp210` filter and patched `jbigkit` (`JBG_KEEP_TRAILING_ZEROS=1`)
- [Alpine Linux](https://alpinelinux.org/), [CUPS](https://openprinting.github.io/cups/), and [Avahi](https://avahi.org/)
