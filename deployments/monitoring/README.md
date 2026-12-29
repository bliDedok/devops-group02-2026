# Praktikum 14 — validasi lokal

Jalankan perintah berikut dari direktori utama salinan individu. Gunakan Docker Desktop dengan proyek Compose `devops-individu-14` dan Python 3.9 atau lebih baru. Aplikasi awal harus sudah berjalan pada versi 1.0.0, dengan API di port 3000 dan Nginx di port 8081.

## 1. Pergantian versi dan bukti kedua

```bash
python3 scripts/release-local.py deploy-local && python3 scripts/monitoring.py up
```

Perintah `deploy-local` menyimpan image aktif dengan tag lokal dan mencatat versi stabil di `.last_good_release`. Skrip memeriksa bahwa tag `v1.1.0` menunjuk ke commit `19a89fc` yang lulus CI. Docker membangun image backend dan frontend memakai arsip Git dari commit tersebut. File kerja dan kredensial lokal berada di luar arsip. Image yang dibangun ulang bisa memiliki digest berbeda dari hasil GitHub Actions. Bila akses GHCR tersedia, gunakan `deploy` sebagai pengganti `deploy-local` untuk mengunduh dan memeriksa digest image rilis.

Setelah kedua image siap, skrip memperbarui API, worker, dan frontend. Versi 1.0.0 dan 1.1.0 memakai skema database yang sama. PostgreSQL dan Redis tetap berjalan. Bila ada pesanan terkonfirmasi, skrip memeriksa pesanan itu lagi melalui Nginx.

Perintah kedua menyiapkan kata sandi lokal acak untuk Grafana dan memulai proyek Compose terpisah. Skrip mengambil biner Linux cAdvisor dari [rilis resmi v0.62.0](https://github.com/google/cadvisor/releases/tag/v0.62.0) sesuai arsitektur Docker, memeriksa SHA-256, lalu membangun image lokal. Hanya biner terverifikasi di `.local/cadvisor/` yang menjadi masukan build. Biner yang sudah cocok digunakan kembali tanpa mengunduhnya dari GHCR.

Jika aplikasi 1.1.0 sudah berjalan dan unduhan monitoring sempat terhenti, cukup jalankan `python3 scripts/monitoring.py up` dari direktori utama. Perintah ini hanya menjalankan proyek monitoring. Hanya Prometheus yang terhubung ke jaringan aplikasi. Grafana menyediakan akses baca lokal tanpa login. Port yang dipublikasikan hanya menerima koneksi dari komputer ini.

| Layanan | Alamat atau target | Pengamatan |
|---|---|---|
| Prometheus | [Targets](http://127.0.0.1:9090/targets) | Ketiga target harus UP |
| Grafana | [Flash Sale](http://127.0.0.1:3001/d/ope-flash-sale/flash-sale?from=now-5m&to=now&refresh=5s) | CPU proses API, heap Node.js dan RPS |
| Alertmanager | [Alerts](http://127.0.0.1:9093/) | Peringatan aktif dan status pemulihan |
| order-api | `api:3000/metrics` | Metrik aplikasi dengan awalan `ope_` |
| cadvisor | `cadvisor:8080/metrics` | CPU dan memori cgroup Linux tanpa akses ke socket Docker |
| node-exporter | `node-exporter:9100/metrics` | Metrik mesin virtual Linux Docker Desktop |

Buka Targets dan tampilkan `order-api`, `cadvisor`, serta `node-exporter` dalam satu tangkapan layar. Simpan ke `docs/evidence/02-prometheus-up.png`. Jika sebuah target gagal, jalankan `python3 scripts/monitoring.py check` dan `docker compose -f deployments/monitoring/compose.yml ps -a`. Periksa log layanan yang gagal dan samarkan data pribadi sebelum membagikannya.

## 2. Notifikasi Discord

Alertmanager mengirim peringatan ke kanal **#devops-alerts** di server **DevOps Praktikum 14**. Hanya [discord.yml](discord.yml) yang mengirim notifikasi ke luar. Saat webhook belum tersedia atau notifikasi dijeda, [alertmanager.yml](alertmanager.yml) memakai penerima `local` tanpa mengirim pesan.

Periksa kondisi layanan setelah menjalankan `up` dari langkah pertama.

```bash
python3 scripts/monitoring.py check
```

Jika ketiga target berstatus `UP` dan penerima `discord-praktikum` aktif, lanjutkan ke simulasi. Untuk memasang atau mengganti webhook, ikuti langkah berikut.

1. Di Discord, buka **#devops-alerts → Edit Channel → Integrations → Webhooks**. Pilih webhook praktikum yang sudah ada atau buat satu jika belum tersedia. Periksa kanal tujuan, lalu pilih **Copy Webhook URL**.
2. Jalankan `python3 scripts/monitoring.py discord`. Tempel URL saat diminta dan tekan Enter. Masukan tidak ditampilkan. Jika tersedia, tekan Enter tanpa mengetik untuk memakai kembali webhook tersimpan.
3. Tunggu sampai Alertmanager siap. Perintah `check` membaca [daftar penerima aktif](http://127.0.0.1:9093/api/v2/receivers) dan memeriksa format webhook lokal. Konfirmasi pengiriman melalui pesan yang benar-benar muncul di kanal.

URL tersimpan di `deployments/monitoring/.local/alertmanager/discord-webhook` yang dikecualikan dari Git. Jangan memasukkannya ke perintah shell, berkas YAML, laporan, atau tangkapan layar. Untuk menjeda pengiriman tanpa menghapus webhook, jalankan `python3 scripts/monitoring.py local`. Jeda tetap berlaku setelah `up` hingga perintah `discord` dijalankan kembali.

## 3. Simulasi dan bukti ketiga serta keempat

Gunakan aplikasi praktikum lokal versi `1.1.0`. Untuk mereproduksi empat panel metrik, ikuti langkah pembuatan citra `1.1.0-metrics` di [bagian 5.5 runbook](../../RUNBOOK.md#55-bukti-pengujian) sebelum memulai uji. Buka Grafana dengan rentang **Last 5 minutes**. Pastikan penerima Discord aktif jika ingin mengambil bukti notifikasi.

```bash
python3 scripts/flash-sale.py --orders
```

Skrip membuat 2 pesanan pada menit pertama dan 10 pada menit kedua. Kedua belas pesanan fiktif tersimpan di PostgreSQL. Pada menit kedua, skrip juga memberi beban CPU melalui rute diagnostik lokal selama 60 detik. Tanpa `--orders`, skrip hanya menguji CPU. Tekan Ctrl+C untuk menghentikan simulasi.

MTTD diukur sejak awal fase beban CPU hingga status `FIRING` pertama kali teramati di Prometheus. Waktu penerimaan pesan Discord dicatat terpisah.

- Simpan grafik CPU, memori heap, dan laju permintaan HTTP (RPS) sebagai `docs/evidence/03-grafana-spike.png`. RPS mencakup permintaan diagnostik dan pemeriksaan kesehatan.
- Simpan panel Gauge, Counter, Histogram, dan Summary sebagai `docs/evidence/03b-grafana-metrics.png` bila menggunakan citra dengan instrumentasi tambahan.
- Simpan pesan `FIRING · HighCpuUtilization` dari **#devops-alerts** sebagai `docs/evidence/04-alert-firing.png`. Setelah beban mereda, periksa pesan `RESOLVED`. Hindari menyertakan percakapan lain atau informasi pribadi.
- Jika pesan belum diterima, ikuti [pemeriksaan notifikasi Discord](../../RUNBOOK.md#44-jika-notifikasi-discord-tidak-masuk) sebelum mengulang pengujian.

## 4. Rollback

Setelah bukti tersimpan, kembalikan layanan aplikasi ke versi stabil. Pertahankan volume PostgreSQL dan jangan jalankan `docker compose down -v`.

```bash
python3 scripts/release-local.py rollback
curl -i http://127.0.0.1:3000/healthz/ready
curl -fsS http://127.0.0.1:3000/healthz/live
```

MTTR dihitung sejak perintah pergantian container dijalankan sampai API 1.0.0 kembali merespons HTTP 200 pada readiness. Targetnya kurang dari 180 detik. Verifikasi pula status worker, akses Nginx dan pesanan sebelumnya. Catatan waktu lokal tersedia di berkas `simulation-*.json` dan `rollback-*.json` dalam direktori `.local`. Gunakan hanya hasil aktual untuk runbook.
