# SPPG CCTV Gateway (Self-Service / On-Device)

Sistem provisioning **web-first, jual-putus**: panel web berjalan **langsung di perangkat
Armbian** yang dijual. Setiap perangkat = satu produk jadi. Pelanggan SPPG tinggal colok
ke LAN-nya (sekabel DVR), buka `http://<ip-armbian>:8787`, isi wizard, dan perangkat menjadi
jembatan VPN → CCTV.

```
Pusat BGN ──(tunnel VPN)──► Armbian (jembatan) ──(LAN)──► DVR HiLook ── kamera
```

Perangkat Armbian bertugas: *terminate VPN + forward paket ke IP DVR + firewall whitelist
(DNAT per-port)*.

## Alur produksi massal (batch)

1. **Upload kode ke GitHub** (folder ini).
2. Armbian baru: clone lalu jalankan installer (sekali jalan):
   ```sh
   cd /opt && git clone <repo-url> sppg-cctv-gateway
   cd sppg-cctv-gateway && sh install.sh
   ```
   atau satu baris:
   ```sh
   curl -fsSL https://github.com/USER/REPO/raw/main/install.sh | sh
   ```
   `install.sh` memasang paket sistem, dependensi Python, menyalin app ke
   `/opt/sppg-cctv-gateway`, dan mengaktifkan systemd service `sppg-gateway`
   (auto-start saat boot).
3. Device siap. Pelanggan membuka `http://<ip-armbian>:8787` → wizard.

## Alur pakai (pelanggan)

1. **First boot**: terbuka wizard 3 langkah — DVR → VPN → Review & Deploy.
2. **Langkah 1 (DVR)**: nama lokasi, IP DVR, **merek DVR** (Hikvision/HiLook, Dahua/Imou,
   UNV/Uniview), port 80/554/8000, subnet LAN, interface LAN, username/password admin DVR.
3. **Langkah 2 (VPN)**: pilih WireGuard/OpenVPN; *generate keypair* (unik per perangkat) atau
   *paste* private key; isi tunnel IP, endpoint pusat, public key pusat.
4. **Langkah 3 (Review)**: ringkasan + tombol **Deploy**.
5. **Dashboard**: status tunnel/DVR, monitoring semua channel (live MJPEG), alamat RTSP/ONVIF
   siap salin untuk BGN pusat, hasil verifikasi per item, log live.

## Pertukaran data dengan BGN pusat (Model B: port-forward/DNAT)

Setiap perangkat = satu tunnel IP unik. BGN pusat tidak mengakses DVR pakai IP LAN (yang bisa
sama antar lokasi, mis. semua HiLook default `192.168.88.234`), melainkan lewat tunnel IP:

```
BGN → 10.9.0.2:80   → DNAT → 192.168.88.234:80    (ONVIF)
BGN → 10.9.0.2:554  → DNAT → 192.168.88.234:554   (RTSP)
BGN → 10.9.0.2:8000 → DNAT → 192.168.88.234:8000  (SDK)
```

Saat setup satu perangkat:
1. Wizard **Generate keypair** → panel menampilkan **public key** perangkat.
2. Operator kirim public key ke BGN. BGN daftarkan sebagai peer + beri **tunnel IP unik**
   (mis. `10.9.0.2/32`).
3. BGN beri balik: **public key server**, **endpoint** (`host:port`), **tunnel IP**.
4. Isi ketiganya ke wizard, lalu Deploy.

Dashboard otomatis menampilkan **URL via VPN** (`http://10.9.0.2:...`, `rtsp://10.9.0.2:...`)
di bagian "URL untuk pusat (BGN)", siap di-copy.

## Struktur proyek

```
sppg-cctv-gateway/
├── app.py                  # FastAPI backend (single-site, REST + WebSocket)
├── database.py             # SQLite: local site + secrets + logs
├── run.py                  # launcher (port 8787)
├── install.sh              # installer one-shot (batch provisioning)
├── sppg-gateway.service    # systemd unit (auto-start)
├── requirements.txt
├── engine/
│   ├── keys.py             # generate keypair WireGuard (X25519)
│   ├── render.py           # render template dari data situs
│   ├── deploy.py           # LOCAL deploy (systemctl + iptables + sysctl)
│   ├── verify.py           # LOCAL verify (handshake/ping/port/ONVIF/RTSP)
│   └── camera.py           # live-view kamera + penemuan channel + URL
├── templates/
│   ├── wg0.conf.j2         # config WireGuard client (bridge)
│   ├── firewall.sh.j2      # DNAT + whitelist 80/554/8000 + DROP
│   ├── verify_remote.py.j2 # script verifikasi
│   └── 99-ipforward.conf   # persist net.ipv4.ip_forward=1
└── static/                 # index.html + app.js + style.css (SPA vanilla)
```

## Menjalankan lokal (development, di Windows)

Deploy/verify **hanya bisa jalan di Linux/Armbian** (engine menulis `/etc/wireguard`,
`systemctl`, `iptables`). Di Windows, kamu bisa menguji UI + kamera + konfigurasi, tapi
tombol Deploy/Verify akan menampilkan pesan "hanya dapat dijalankan di perangkat Armbian".

```powershell
cd sppg-cctv-gateway
python -m pip install -r requirements.txt
python run.py   # http://localhost:8787
```

## Endpoint utama (single-site, site_id = "local")

| Method | Path | Keterangan |
|---|---|---|
| GET | `/api/local` | status konfigurasi + site + ringkasan |
| POST | `/api/local/config` | simpan/update konfigurasi + rahasia |
| POST | `/api/local/reset` | factory reset (hapus semua) |
| GET | `/api/sites` | daftar (selalu `[local]` jika ada) |
| POST | `/api/sites/local/generate-wg-keypair` | keypair WG unik, return public key |
| POST | `/api/sites/local/deploy` | deploy lokal (background) |
| POST | `/api/sites/local/verify` | verify lokal (background) |
| GET | `/api/sites/local/camera/channels` | daftar channel |
| GET | `/api/sites/local/camera/urls` | URL RTSP/ONVIF (LAN + via VPN) |
| GET | `/api/sites/local/camera/stream.mjpg?channel=101&fps=2` | live MJPEG |
| GET | `/api/sites/local/camera/snapshot?channel=101` | 1 frame JPEG |
| WS | `/ws/logs/local` | log live |

## Verifikasi per item (berjalan lokal di device)

| Item | Cara | Harapan |
|---|---|---|
| `vpn_handshake` | `wg show wg0 latest-handshakes` | handshake ≤ 300 detik |
| `ping_dvr` | `ping -c1 -W2 <ip_dvr>` | reply (info saja, tidak gate) |
| `port_80/554/8000` | TCP connect dari device ke DVR | open |
| `onvif` | `POST /onvif/device_service` | 401 (aktif) |
| `rtsp` | `OPTIONS rtsp://…/Streaming/Channels/101` | 401/200 |

> Catatan: `vpn_handshake` FAIL saat VPN belum dikonfigurasi adalah normal (mode tanpa VPN).

## Keamanan rahasia

- Rahasia (kunci WG, password DVR, .ovpn) di tabel `secrets`, terpisah dari kode, `sites.db`
  dan `secrets/` sudah di-`.gitignore`.
- API **tidak pernah** mengembalikan rahasia sebagai teks terang — hanya flag `secrets_present`.
- Log deploy/verify tidak mencetak password/private key.
- Setiap perangkat punya keypair WireGuard **unik** (generate di wizard).

## Catatan perangkat target (sudah diverifikasi)

- Amlogic S905X (Meson GXL P212), ARM64, RAM 2GB, eMMC ~7.3GB, Armbian 26.11.4 trixie, kernel 5.15.227.
- WireGuard (`wg`, `wg-quick`) & OpenVPN tersedia; `net.ipv4.ip_forward=1` aktif; `iptables` tersedia
  (tanpa `nft`/IPsec).
- DVR HiLook: ONVIF `:80/onvif/device_service` (POST→401), RTSP `:554/Streaming/Channels/101` (OPTIONS→401),
  SDK `:8000`. Snapshot ISAPI pakai **Digest auth** (Basic→401).

## Kompatibilitas merek DVR

Inti sistem (jembatan VPN + firewall + verify ONVIF/RTSP) bersifat **brand-agnostic** — bekerja
dengan semua DVR/NVR/IP-cam yang punya ONVIF & RTSP. Yang berbeda antar merek hanyalah **URL
snapshot (live-view)** dan **path RTSP**. Panel menyediakan profil per merek:

| Merek | RTSP path | Snapshot (live-view) | SDK port |
|---|---|---|---|
| **Hikvision / HiLook** | `/Streaming/Channels/{ch}0{1|2}` | ISAPI `/ISAPI/Streaming/channels/.../picture` | 8000 |
| **Dahua / Imou** | `/cam/realmonitor?channel={ch}&subtype={0|1}` | CGI `/cgi-bin/snapshot.cgi?channel=...` | 37777 |
| **UNV / Uniview** | `/media/video{idx}` | CGI `/cgi-bin/snapshot.cgi?channel=...` | 34567 |

Catatan:
- **Hikvision/HiLook** = full support (auto-detect channel via ISAPI).
- **Dahua/UNV** = bridge + verify + live-view + RTSP berfungsi; *penemuan channel otomatis* memakai
  fallback default (main + sub stream untuk channel 1–4). Nama channel sebenarnya dapat diperbaiki
  bila perlu di masa depan.
- Port SDK default mengikuti merek, dan **bisa diubah manual** di wizard bila berbeda.

## TODO — butuh keputusan/input

1. **URL GitHub repo** — ganti `USER/REPO` di `install.sh` dengan repo asli kamu.
2. **Kredensial pusat VPN** — endpoint + public key server BGN sama untuk semua device; bisa
   di-pre-bake di template/wizard agar pelanggan tidak perlu tahu nilainya.
3. **Interface LAN** — default `eth0`; pastikan cocok dengan TV box (bisa diubah di wizard).
4. **Keamanan panel** — panel saat ini tanpa login. Karena jual-putus & dipakai pelanggan
   di LAN sendiri, biasanya cukup; bila perlu tambah password sederhana di masa depan.
