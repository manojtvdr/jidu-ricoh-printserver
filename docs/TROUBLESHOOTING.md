# Troubleshooting

## 1. Test page completes in CUPS, but nothing prints
- **Cause:** Wrong filter or standard `jbigkit` trimming trailing zero bytes.
- **Fix:** Use `rastertoricohsp210` from `ashrutarora/ricoh-sp210-macos` compiled with `-DJBG_KEEP_TRAILING_ZEROS=1`, and confirm `*cupsFilter` in the PPD points to `rastertoricohsp210` (not macOS's `/Library/Printers/...` path).

## 2. Printer stuck on "Waiting for printer to become available"
- **Cause:** The Ricoh SP 210SU occasionally changes its reported USB serial across power cycles (e.g. from its real serial to `RHFFFFFF`).
- **Fix:** `/etc/init.d/printserver` includes `sync_printer_uri()`, which queries `/usr/lib/cups/backend/usb` and updates `lpadmin -v` automatically on start/restart.

## 3. CUPS Web UI (`:631`) looks unstyled (no CSS)
- **Cause:** `DocumentRoot` set to `/usr/share/cups/doc-root` instead of Alpine's `/usr/share/cups`.
- **Fix:** Ensure `cups-files.conf` contains `DocumentRoot /usr/share/cups`, restart `cupsd`, and hard-refresh the browser (`Cmd+Shift+R` / `Ctrl+Shift+R`).

## 4. Android doesn't auto-discover the printer
- Confirm the phone is on the same L2 subnet as `br-lan` or `eth1`.
- Ensure `AirPrint-Ricoh.service` includes both `_universal._sub._ipp._tcp` and `_print._sub._ipp._tcp`, a valid `URF=W8,SRGB24,RS600,DM1`, a `UUID`, and `mopria-certified=1.3` (without `TLS=none`).
- Toggle **Default Print Service** Off → On in Android settings, or add manually by IP: `http://<ROUTER_IP>:631/printers/Ricoh_SP_210SU`.

## 5. `rm -rf` inside a chroot buildroot fails or wipes `/dev`
- **Rule:** Never bind-mount `/dev` or `/proc` into a temporary buildroot that you plan to delete with `rm -rf`. If it ever happens, reboot immediately — `/dev` and `/proc` are RAM-only and are cleanly recreated on boot.
