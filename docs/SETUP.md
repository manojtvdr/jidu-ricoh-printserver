# Step-by-Step Setup Guide

## Hardware & Software Tested
- **Router:** Jio AX6000 (`JIDU6801`, MediaTek MT7986A / `aarch64_cortex-a53`, 512 MB RAM, 256 MB SPI-NAND)
- **Firmware:** Stock `GMOBJIO_JIDU6801_R2.0.19.6` (OpenWrt 21.02-SNAPSHOT, kernel `5.4.225`)
- **Printer:** Ricoh SP 210SU (`05ca:044f`, USB 2.0)

> [!WARNING]
> **Do not** blindly flash standalone OpenWrt onto a `JIDU6801`. Its eFuse-locked bootloader verifies vendor signatures on cold boot. Running Alpine Linux inside a chroot on unused `ubi1` flash avoids touching the bootloader completely.

## 1. Enable Root SSH & Back Up Partitions
Using [`wpfyorg/idu-unlock`](https://github.com/wpfyorg/idu-unlock) over Ethernet:

```bash
ssh-keygen -t rsa -b 2048 -N "" -f ~/.ssh/idu_rsa
sudo ./flash.sh backup --address <YOUR_ETHERNET_IP> --key ~/.ssh/idu_rsa
```

Store the generated backup directory safely offline — **never commit it to Git**.

## 2. Verify USB Enumeration
Plug the Ricoh SP 210SU into the JIDU6801 USB port and power it on:

```sh
ssh -i ~/.ssh/idu_rsa root@<ROUTER_IP> lsusb
# Expected: ID 05ca:044f
```

## 3. Create Persistent Flash Volumes
Check free space (`ubinfo -d 0` and `ubinfo -d 1`), then create isolated UBIFS volumes:

```sh
ubimkvol /dev/ubi1 -N printserver -m
mkdir -p /mnt/printserver
mount -t ubifs ubi1:printserver /mnt/printserver

# Optional: offload Ghostscript & fonts to unused space on ubi0
ubimkvol /dev/ubi0 -N printdata -s 35MiB
mkdir -p /mnt/printdata
mount -t ubifs ubi0:printdata /mnt/printdata
```

## 4. Deploy Alpine Linux 3.21 (`aarch64`)
Download `alpine-minirootfs-3.21.x-aarch64.tar.gz` and extract it to `/mnt/printserver`.
Sync the router clock before using `apk`:

```sh
date -u -s "YYYY-MM-DD HH:MM:SS"
```

If using the WAN port (`eth1`) temporarily for setup, obtain a DHCP lease:

```sh
udhcpc -i eth1 -n -q -t 5 -T 2
```

Install runtime packages (no compiler needed on flash):

```sh
chroot /mnt/printserver /sbin/apk add --no-cache cups cups-filters cups-client avahi dbus libusb
```

## 5. Compile `rastertoricohsp210` in RAM
Run `router/scripts/build-filter.sh` inside a temporary **isolated** RAM directory (`/tmp/build-alpine`, **with zero `/dev` or `/proc` bind mounts**). This compiles `rastertoricohsp210` with `-DJBG_KEEP_TRAILING_ZEROS=1` and cleans up the buildroot afterward.

## 6. Install Configs & Enable Auto-Start
Copy the files from `router/etc/` to:
- `/etc/init.d/printserver` (`chmod +x && /etc/init.d/printserver enable`)
- `/mnt/printserver/etc/cups/cupsd.conf`
- `/mnt/printserver/etc/cups/cups-files.conf`
- `/mnt/printserver/etc/avahi/avahi-daemon.conf`
- `/mnt/printserver/etc/avahi/services/AirPrint-Ricoh.service`

Start the service:

```sh
/etc/init.d/printserver start
```

Verify from a LAN client:

```sh
dns-sd -t 3 -B _ipp._tcp local.
curl -I http://<ROUTER_IP>:631/printers/Ricoh_SP_210SU
```
