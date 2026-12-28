# Multi-Router Home Network Guide

When your home has a chain of routers:

```text
<ISP-Main-Router>  -->  <Secondary-Router>  -->  <JIDU6801-PrintServer>  -->  Ricoh SP 210SU
```

## Why Printers Disappear Across Subnets

mDNS / Bonjour / AirPrint / Mopria use link-local multicast (`224.0.0.251:5353`), which **does not cross router NAT boundaries** by default.

| Client Connected To | Can Auto-Discover (AirPrint/Mopria)? | Can Print by IP (`ipp://<IP>:631/...`)? |
| :--- | :---: | :---: |
| `<JIDU6801>` Wi-Fi (`br-lan`) | ✅ Yes | ✅ Yes |
| `<Secondary-Router>` Wi-Fi (`eth1` uplink) | ✅ Yes (Avahi bound to `eth1` + firewall rule) | ✅ Yes (`http://<JIDU_UPLINK_IP>:631/...`) |
| `<ISP-Main-Router>` Wi-Fi (across another NAT) | ❌ Not while double-NATted | ❌ Only if `<Secondary-Router>` is in AP mode or port-forwarded inside LAN |

## Recommended Setup: Flat Home LAN (Best Experience)

To let devices on **every** Wi-Fi AP in your home automatically discover the printer via AirPrint and Android Default Print Service:

1. **Put `<Secondary-Router>` into Access Point (AP) mode** so it disables its own NAT/DHCP and passes `<ISP-Main-Router>`'s subnet straight through.
2. **Put `<JIDU6801>` into AP/Bridge mode** (or keep it on the same L2 subnet) with a **DHCP reservation** (e.g. `192.168.x.200`).
3. Now every router/AP shares **one flat LAN subnet** — AirPrint (iOS), Default Print Service / Mopria (Android), macOS, and the React Web Portal work seamlessly from **every** room and Wi-Fi SSID.

## Alternative: Keep Separate Subnets (Uplink Access)

If you cannot switch to AP mode right now:
1. Connect `<Secondary-Router>` LAN → `<JIDU6801>` WAN (`eth1`).
2. Assign `<JIDU6801>` a static/reserved IP on `<Secondary-Router>`'s subnet (e.g. `192.168.0.200`).
3. Allow only private LAN RFC1918 traffic on `eth1` to TCP `631` and UDP `5353`:
   ```sh
   iptables -I INPUT 1 -i eth1 -s <HOME_SUBNET>/24 -p tcp --dport 631 -j ACCEPT
   iptables -I INPUT 1 -i eth1 -s <HOME_SUBNET>/24 -p udp --dport 5353 -j ACCEPT
   ```
4. List both interfaces in `/etc/avahi/avahi-daemon.conf`:
   ```ini
   allow-interfaces=br-lan,eth1
   ```
5. Allow both subnets in `/etc/cups/cupsd.conf` (`Allow <HOME_SUBNET>/24` and `Allow <JIDU_SUBNET>/24`).
