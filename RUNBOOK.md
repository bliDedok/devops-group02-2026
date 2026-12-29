# OPERATIONAL RUNBOOK – ORDER PROCESSING ENGINE

**Praktikum Individu 14 · Kesiapan flash sale akhir tahun**

[Fork individu](https://github.com/bliDedok/devops-group02-2026) · Docker Desktop di macOS · Waktu Indonesia Tengah (WITA, UTC+8)

| Kebutuhan operator | Bagian |
|---|---|
| Menemukan layanan, port, atau dashboard | [1. Arsitektur dan port](#1-peta-arsitektur-dan-inventaris-port) |
| Merilis versi baru dan memeriksa hasilnya | [2. Deployment](#2-prosedur-deployment-standar-rilis-semver) |
| Mengembalikan layanan ke versi stabil dalam waktu kurang dari 3 menit | [3. Rollback](#3-prosedur-disaster-recovery-dan-rollback) |
| Menangani notifikasi Discord | [4. Triage alert](#4-panduan-triage-alert) |
| Meninjau kronologi, MTTD, MTTR, dan bukti | [5. Catatan insiden](#5-pencatatan-insiden-dan-post-mortem) |

**Hasil uji 29 Desember 2026.** Semua 12 pesanan uji mencapai status `confirmed`. Prometheus mendeteksi peringatan CPU dalam **28,09 detik**. Pada latihan rollback terpisah, API versi `1.0.0` kembali siap dalam **1,04 detik**. Kelima layanan aplikasi berstatus `healthy` setelah verifikasi.

## 1. Peta Arsitektur dan Inventaris Port

Nginx menyajikan antarmuka web dan meneruskan permintaan `/api/`, `/healthz/`, serta `/metrics` ke API. API mencatat pesanan di PostgreSQL dan memasukkan pekerjaan ke antrean BullMQ di Redis. Worker mengambil pekerjaan dari antrean, lalu memperbarui status dan riwayat pesanan di PostgreSQL.

```mermaid
flowchart TD
    Web["Frontend dan Nginx"] -->|"Permintaan HTTP"| API["Order API"]
    API -->|"Simpan pesanan"| DB["PostgreSQL"]
    API -->|"Antrekan pekerjaan"| Q["Redis dan BullMQ"]
    Q -->|"Pekerjaan"| Worker["Worker"]
    Worker -->|"Perbarui status"| DB
    Grafana["Grafana"] -->|"PromQL"| Prom["Prometheus"]
    Prom -->|"GET /metrics"| API
    Prom -->|"Metrik container"| Cad["cAdvisor"]
    Prom -->|"Metrik VM Linux"| Node["Node Exporter"]
    Prom -->|"Alert"| AM["Alertmanager"]
    AM -->|"FIRING dan RESOLVED"| DC["Discord"]
```

### 1.1 Inventaris layanan

Tabel menunjukkan kondisi setelah rollback. Semua port yang dipublikasikan terikat ke `127.0.0.1`. Tanda **—** berarti layanan tidak membuka port tersebut.

| Layanan Compose | Image atau sumber | Port internal | Port Mac |
|---|---|---:|---:|
| `frontend` | `local/ope-frontend:1.0.0` | 80 | 8081 |
| `api` | `local/ope-backend:1.0.0` | 3000 | 3000 |
| `worker` | `local/ope-backend:1.0.0` | — | — |
| `postgres` | `postgres:16-alpine` | 5432 | — |
| `redis` | `redis:7-alpine` | 6379 | — |
| `prometheus` | `prom/prometheus:v3.17.0` | 9090 | 9090 |
| `grafana` | `grafana/grafana:13.4.1` | 3000 | 3001 |
| `alertmanager` | `prom/alertmanager:v0.35.1` | 9093 | 9093 |
| `cadvisor` | Build lokal dari biner cAdvisor `v0.62.0` | 8080 | — |
| `node-exporter` | `prom/node-exporter:v1.13.1` | 9100 | — |

[Compose aplikasi](deployments/docker-compose.yml) memakai proyek `devops-individu-14`, jaringan `devops-individu-14_app-net` dan volume PostgreSQL `pgdata`. [Compose monitoring](deployments/monitoring/compose.yml) memakai proyek `devops-individu-14-monitoring`. Hanya Prometheus yang terhubung ke kedua jaringan. Node Exporter mengukur VM Linux Docker Desktop.

### 1.2 Akses dan pemeriksaan cepat

| Tujuan | Alamat lokal | Hasil yang diharapkan |
|---|---|---|
| Antarmuka dan jalur Nginx | [Frontend](http://127.0.0.1:8081/) · [Readiness via Nginx](http://127.0.0.1:8081/healthz/ready) | Halaman terbuka dan API menjawab `READY` |
| Versi proses API | [Liveness](http://127.0.0.1:3000/healthz/live) | `UP` dan versi sesuai rilis aktif |
| Kesiapan API | [Readiness](http://127.0.0.1:3000/healthz/ready) | HTTP 200, `READY`, PostgreSQL dan Redis `UP` |
| Pengumpulan metrik | [Metrik API](http://127.0.0.1:3000/metrics) · [Targets](http://127.0.0.1:9090/targets) | Metrik `ope_` tersedia. Target `order-api`, `cadvisor` dan `node-exporter` semuanya `UP` |
| Grafik langsung | [Grafana · Flash Sale](http://127.0.0.1:3001/d/ope-flash-sale/flash-sale?from=now-5m&to=now&refresh=5s&timezone=Asia%2FMakassar) | Rentang lima menit terakhir, pembaruan setiap 5 detik |
| Peringatan | [Prometheus Alerts](http://127.0.0.1:9090/alerts) · [Alertmanager](http://127.0.0.1:9093/) · [Penerima](http://127.0.0.1:9093/api/v2/receivers) | Penerima aktif hanya `discord-praktikum` |

### 1.3 Cara membaca dashboard

[Prometheus](deployments/monitoring/prometheus.yml) mengambil sampel dan mengevaluasi aturan setiap 5 detik. [Dashboard Grafana](deployments/monitoring/grafana/flash-sale.json) menghitung CPU proses API terhadap satu inti dan laju permintaan HTTP (RPS) dalam jendela 20 detik. Heap menunjukkan memori yang dipakai Node.js dalam MiB. RPS mencakup pemeriksaan kesehatan dan diagnostik. Middleware mengecualikan `/metrics`.

| Jenis | Metrik aplikasi | Interpretasi |
|---|---|---|
| Counter | `ope_orders_created_total` | Jumlah pesanan yang dibuat sejak proses API dimulai. Periksa status pesanan secara terpisah. |
| Gauge | `ope_queue_active_jobs` | Jumlah pekerjaan yang sedang diproses saat sampel diambil. Pekerjaan singkat dapat selesai di antara dua sampel. |
| Histogram | `ope_http_request_duration_seconds_bucket` | Peta panas distribusi durasi HTTP menurut batas waktu setiap kelompok. |
| Summary | `ope_http_request_duration_summary_seconds` | P50, P95, dan P99 untuk permintaan HTTP pada satu proses API selama sekitar 60 detik terakhir. |

Keempat panel diuji dengan image API lokal `1.1.0-metrics`. Setelah rollback, seri tambahan dapat berhenti muncul pada rentang waktu terbaru. Gunakan [bukti empat metrik](docs/evidence/03b-grafana-metrics.png) untuk meninjau pengujian.

## 2. Prosedur Deployment Standar (Rilis SemVer)

Jalankan perintah dari direktori utama repositori dengan Git, Node.js 24, npm, Python 3.9 atau lebih baru, Docker Desktop, Docker Compose v2 yang mendukung `!reset`, dan curl. Skrip praktikum menangani perpindahan antara `1.0.0` dan `1.1.0` pada mesin yang telah memiliki aplikasi dasar.

### 2.1 Persiapan dan validasi Pull Request

1. Buat branch fitur dari `main` terbaru pada fork individu. Pastikan `origin` menunjuk ke `bliDedok/devops-group02-2026`.
2. Samakan versi `MAJOR.MINOR.PATCH` pada `package.json` di direktori utama, `backend`, dan `frontend`. Perbarui lockfile yang terkait.
3. Pasang dependensi dan jalankan pengujian lokal. Periksa perubahan sebelum membuat commit dengan format Conventional Commits. Jangan masukkan `.env`, `.last_good_release`, `deployments/monitoring/.local/`, kredensial atau state Terraform ke Git.
4. Dorong branch fitur ke fork dan buka Pull Request ke `main`. Perbaiki setiap pemeriksaan yang gagal sebelum memilih **Squash and merge**.

Perintah pengujian lokal menggunakan lockfile masing-masing layanan.

```bash
git status --short
npm --prefix backend ci
npm --prefix frontend ci
npm --prefix backend run test:coverage
npm --prefix frontend run test:coverage
npm --prefix frontend run build
```

| Pemeriksaan | Syarat lulus |
|---|---|
| [CI Gate](.github/workflows/ci.yml) | ESLint dan Vitest lulus, cakupan pernyataan minimal 70% pada masing-masing layanan, serta build frontend berhasil. |
| [DevSecOps Gate](.github/workflows/devsecops.yml) | Gitleaks tidak menemukan rahasia. Audit npm atas tiga lockfile dan pemindaian Trivy atas kedua image tidak menemukan kerentanan High atau Critical. |
| [Uji integrasi](scripts/verify-stack.sh) | Migrasi SQL berhasil, aplikasi siap, worker mengonfirmasi pesanan, tiga peristiwa tercatat, dan metrik tersedia. |

### 2.2 Tag rilis dan publikasi image

Tunggu [workflow pada main](https://github.com/bliDedok/devops-group02-2026/actions/runs/52339566691) selesai dengan sukses. Pastikan SHA yang akan diberi tag sama dengan commit yang diuji. Untuk rilis baru, ganti versi dan SHA pada contoh berikut. **Tag `v1.1.0` sudah terbit. Jangan membuat ulang atau memindahkannya.**

```bash
git fetch origin main --tags
git tag -a v1.1.0 19a89fc -m "chore(release): flash sale readiness release v1.1.0" &&
  git push origin refs/tags/v1.1.0
```

[Workflow publikasi](.github/workflows/cd.yml) memeriksa versi, menjalankan ulang kedua pemeriksaan, lalu menerbitkan image untuk `linux/amd64` dan `linux/arm64`. Runner sementara menarik kedua image dari GitHub Container Registry (GHCR) dan menguji layanan.

| Komponen | Image rilis |
|---|---|
| API dan worker | `ghcr.io/blidedok/devops-group02-2026/ope-backend:1.1.0` |
| Frontend | `ghcr.io/blidedok/devops-group02-2026/ope-frontend:1.1.0` |

Jejak rilis tersedia di [PR #1](https://github.com/bliDedok/devops-group02-2026/pull/1), [commit 19a89fc](https://github.com/bliDedok/devops-group02-2026/commit/19a89fc7fba8225c389347152d1b9ffe8aaaa126) dan [validasi tag v1.1.0](https://github.com/bliDedok/devops-group02-2026/actions/runs/52341257645).

### 2.3 Deployment lokal

1. Pastikan aplikasi `1.0.0` siap pada port 3000 dan 8081. Periksa pengaturan lokal dari [.env.example](.env.example) dan [deployments/.env.example](deployments/.env.example). Gunakan `FRONTEND_PORT=8081` dalam `deployments/.env` serta `METRICS_ENABLED=true` dan `METRICS_PREFIX=ope_` dalam `.env`. Untuk menghidupkan kembali container yang sebelumnya dihentikan, gunakan `docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml start`.
2. Pastikan kedua versi kompatibel dengan skema database aktif. Untuk pasangan versi ini tidak ada perubahan berkas migrasi SQL.
3. Pilih **satu** metode untuk [skrip rilis](scripts/release-local.py).

| Kondisi | Perintah | Pemeriksaan sumber |
|---|---|---|
| GHCR dapat diakses | `python3 scripts/release-local.py deploy` | Digest kedua image harus cocok dengan manifest rilis. |
| Akses GHCR ditolak di Mac | `python3 scripts/release-local.py deploy-local` | Tag `v1.1.0` harus mengarah ke `19a89fc`. Skrip membangun image dari arsip commit tersebut. |

Jika digest atau SHA tidak cocok, hentikan deployment dan periksa asal image atau tag. Skrip menyimpan image stabil lokal, mencatat `1.0.0` di `.last_good_release`, lalu memperbarui `api`, `worker` dan `frontend` melalui [konfigurasi image](deployments/compose.images.yml). PostgreSQL dan Redis tetap berjalan.

### 2.4 Verifikasi deployment

```bash
docker logs --tail 100 devops-individu-14-api-1
docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml ps -a
curl -fsS http://127.0.0.1:3000/healthz/live
curl -i http://127.0.0.1:3000/healthz/ready
curl -i http://127.0.0.1:8081/healthz/ready
```

- Cari `Database migrations completed` pada log startup. Jika migrasi gagal, hentikan proses rilis dan periksa kesalahan SQL walaupun endpoint kesiapan menjawab HTTP 200.
- Pastikan `/healthz/live` melaporkan `UP` dan versi `1.1.0`. Kedua jalur readiness harus menjawab HTTP 200 dengan `READY`, database dan Redis `UP`.
- Pastikan kelima container berstatus `healthy` dan pesanan yang sebelumnya terkonfirmasi masih dapat diakses melalui Nginx.

**Hasil praktikum.** GHCR menolak permintaan unduhan dari Mac. Metode `deploy-local` berhasil menjalankan versi `1.1.0` dari tag yang telah diverifikasi. Waktu dari awal penggantian container hingga API siap adalah **0,93 detik**. Proses build berlangsung sebelum pengukuran tersebut. Image hasil build lokal dapat memiliki digest berbeda dari image di GHCR.

### 2.5 Monitoring dan notifikasi Discord

Jika layanan pemantauan belum berjalan, jalankan `python3 scripts/monitoring.py up`. Untuk layanan yang sudah aktif, langsung periksa statusnya.

```bash
python3 scripts/monitoring.py check
```

Pastikan `order-api`, `cadvisor`, dan `node-exporter` berstatus `UP`. Skrip memeriksa bahwa [API Alertmanager](http://127.0.0.1:9093/api/v2/receivers) hanya memuat penerima `discord-praktikum` dan webhook lokal memiliki format yang benar. Pesan di **#devops-alerts** menjadi bukti pengiriman.

Jika status menunjukkan mode lokal atau webhook perlu diganti, salin URL webhook kanal **#devops-alerts** di server **DevOps Praktikum 14**. Jalankan perintah berikut dari Terminal interaktif.

```bash
python3 scripts/monitoring.py discord
```

Tempel URL pada masukan tersembunyi. Jika webhook sudah tersimpan, tekan Enter untuk menggunakannya kembali. Skrip memvalidasi [konfigurasi Discord](deployments/monitoring/discord.yml) dengan `amtool` sebelum menerapkannya, lalu memeriksa penerima aktif. URL webhook hanya disimpan di `deployments/monitoring/.local/alertmanager/discord-webhook`. Jangan masukkan URL ke Git, log, atau tangkapan layar.

Perintah `python3 scripts/monitoring.py local` menjeda notifikasi tanpa menghapus webhook. Aktifkan kembali dengan `discord` sebelum mengambil bukti. Lihat [panduan pemantauan](deployments/monitoring/README.md#2-notifikasi-discord) untuk langkah pemasangan.

## 3. Prosedur Disaster Recovery dan Rollback

**Sasaran pemulihan kurang dari 180 detik.** Gunakan prosedur ini untuk mengembalikan `api`, `worker`, dan `frontend` dari `1.1.0` ke `1.0.0` apabila terjadi regresi aplikasi atau saat latihan pemulihan. Hentikan beban uji terlebih dahulu. Pertahankan container PostgreSQL dan Redis serta volume `pgdata`. **Jangan menjalankan `docker compose down -v`.**

### 3.1 Periksa prasyarat

```bash
cat .last_good_release
docker image inspect --format '{{.Id}}' local/ope-backend:1.0.0 local/ope-frontend:1.0.0
docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml ps -a
curl -sS --max-time 3 http://127.0.0.1:3000/healthz/live
curl -i --max-time 3 http://127.0.0.1:3000/healthz/ready
```

Pastikan penanda versi berisi `1.0.0`, kedua image tersedia, skema kompatibel, serta PostgreSQL dan Redis sehat. Jika penanda atau image hilang, hentikan pergantian versi dan cari artefak stabil yang sudah diverifikasi. Jika dependensi gagal, tangani penyebabnya di [bagian 4](#4-panduan-triage-alert).

### 3.2 Jalur utama saat API masih siap

```bash
python3 scripts/release-local.py rollback
```

Skrip mencatat ID container PostgreSQL dan Redis serta satu pesanan `confirmed` jika tersedia. Skrip mengganti ketiga layanan aplikasi dengan image lokal, lalu menunggu versi target dan readiness HTTP 200. Sesudah itu skrip memeriksa Nginx, ID container dependensi, pesanan yang sama, dan kesehatan container aplikasi.

Jika versi `1.0.0` sudah siap melalui API dan Nginx, skrip keluar tanpa perubahan. Eksekusi tersebut tidak menghasilkan pengukuran baru.

### 3.3 Jalur darurat saat API tidak merespons

Jika pemeriksaan awal skrip terhenti karena API gagal merespons, pastikan versi image yang sedang berjalan melalui `ps -a`. Gunakan jalur ini hanya jika kegagalan berasal dari rilis aplikasi dan prasyarat versi stabil pada bagian 3.1 terpenuhi. Simpan log API dan catat ID kedua container dependensi untuk dibandingkan sesudah pemulihan.

```bash
docker logs --tail 100 devops-individu-14-api-1
docker inspect --format '{{.Name}} {{.Id}}' devops-individu-14-postgres-1 devops-individu-14-redis-1
```

Mulai pencatat waktu ketika menjalankan perintah berikut. Perintah ini membatasi pergantian ke tiga layanan aplikasi dan memakai image lokal yang sudah tersedia.

```bash
IMAGE_PREFIX=local IMAGE_TAG=1.0.0 docker compose \
  -p devops-individu-14 --env-file deployments/.env \
  -f deployments/docker-compose.yml -f deployments/compose.images.yml \
  up -d --no-deps --no-build --pull never api worker frontend
```

Lanjutkan langsung ke pemeriksaan berikut. Jalur manual memerlukan pencatatan waktu dan pemeriksaan pesanan secara mandiri.

### 3.4 Kriteria pemulihan

```bash
curl -fsS --max-time 3 http://127.0.0.1:3000/healthz/live
curl -i --max-time 3 http://127.0.0.1:3000/healthz/ready
curl -i --max-time 3 http://127.0.0.1:8081/healthz/ready
docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml ps -a
```

1. Hentikan pengukuran ketika API melaporkan versi `1.0.0`, `UP` dan readiness HTTP 200 dengan `READY`. Pastikan PostgreSQL dan Redis `UP`.
2. Pastikan Nginx juga menjawab HTTP 200, lima layanan `healthy`, serta container PostgreSQL dan Redis tetap sama.
3. Periksa pesanan acuan melalui `GET /api/v1/orders/{id}` pada port 8081. Pastikan statusnya tetap `confirmed`. Jika tidak ada pesanan acuan, catat bahwa pemeriksaan ini belum dilakukan.
4. Jika API belum siap dalam 180 detik, catat target terlewat. Jika pemeriksaan lanjutan gagal, biarkan insiden terbuka. Kumpulkan log, status dependensi, versi image, dan waktu terakhir layanan sehat untuk eskalasi. Jangan hapus data atau mengulang rollback tanpa diagnosis.

**Hasil latihan.** Pada 29 Desember 2026, jalur utama memulihkan API dalam **1,04 detik**. PostgreSQL dan Redis tetap berjalan, lima layanan sehat, dan satu pesanan lama tetap `confirmed` ketika diperiksa melalui Nginx.

## 4. Panduan Triage Alert

Saat menerima `FIRING` di Discord, catat waktu WITA, nama alert, dan layanan yang terdampak. Buka [Prometheus Alerts](http://127.0.0.1:9090/alerts), lalu pilih rentang waktu yang sama di [Grafana](http://127.0.0.1:3001/d/ope-flash-sale/flash-sale?from=now-15m&to=now&timezone=Asia%2FMakassar). Periksa dampak terhadap pesanan sebelum mengubah layanan.

| Aturan | Tingkat | Kondisi yang harus bertahan | Tindakan pertama |
|---|---|---|---|
| `HighCpuUtilization` | warning | CPU API > 80% dari satu inti selama 10 detik, dihitung dengan `rate` 20 detik | Bandingkan CPU, RPS, dan permintaan diagnostik. |
| `HighMemoryHeap` | warning | Heap Node.js > 850 MiB selama 15 detik | Amati tren heap setelah trafik turun. |
| `ApiServiceDown` | critical | `up{job="order-api"}` bernilai 0 atau tidak tersedia selama 30 detik | Uji jalur API langsung, Nginx, dan pengambilan metrik. |

Sumber ambang dan durasi tersedia di [aturan Prometheus](deployments/monitoring/alert_rules.yml) dan [skenario uji aturan](deployments/monitoring/alert_rules.test.yml).

### 4.1 HighCpuUtilization

1. Bandingkan puncak CPU, RPS total, RPS POST, histogram dan P95. Periksa log API untuk membedakan trafik pesanan dari `/api/v1/diagnostics/cpu-stress`.
2. Bila pengujian masih berjalan dan berdampak pada layanan, hentikan dengan `Ctrl+C` di terminal pengujian. Amati CPU setelah jendela 20 detik bergeser.
3. Jika CPU tetap tinggi dan pesanan tertahan, periksa worker dan Redis. Bila masalah muncul sesudah perubahan rilis, evaluasi rollback di bagian 3.
4. Pastikan CPU kembali di bawah ambang, pesanan berlanjut ke `confirmed`, dan aturan kembali `inactive`.

```bash
docker logs --since 10m --tail 100 devops-individu-14-api-1
docker logs --since 10m --tail 100 devops-individu-14-worker-1
```

### 4.2 HighMemoryHeap

1. Bandingkan heap dengan RPS. Periksa apakah penggunaan memori kembali turun setelah beban berkurang dan *garbage collection* berlangsung.
2. Periksa `heapUsedMb` pada `/healthz/live`, statistik container, dan log untuk mencari kegagalan alokasi atau proses yang berulang kali dimulai ulang.
3. Jika heap terus bertambah saat trafik stabil, simpan bukti sebelum tindakan. Bila API mulai gagal dan restart diperlukan, mulai ulang **hanya API** dengan `docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml restart api`. Tindakan ini dapat memutus permintaan aktif.
4. Uji ulang readiness dan pantau heap. Jika gangguan berulang setelah rilis, evaluasi rollback dan lakukan analisis alokasi memori. Satu lonjakan belum cukup untuk menyimpulkan kebocoran memori.

```bash
docker stats --no-stream devops-individu-14-api-1
curl -fsS --max-time 3 http://127.0.0.1:3000/healthz/live
```

### 4.3 ApiServiceDown

```bash
docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml ps -a
docker compose -p devops-individu-14 --env-file deployments/.env -f deployments/docker-compose.yml logs --tail 80 api postgres redis
curl -i --max-time 3 http://127.0.0.1:3000/healthz/ready
curl -i --max-time 3 http://127.0.0.1:8081/healthz/ready
curl -fsS --max-time 4 -o /dev/null -w 'HTTP %{http_code}\n' http://127.0.0.1:3000/metrics
```

| Temuan | Tindak lanjut |
|---|---|
| API siap, tetapi target Prometheus gagal | Buka [Targets](http://127.0.0.1:9090/targets), baca kesalahan terakhir, dan periksa `api:3000/metrics`, jaringan bersama, serta batas waktu pengambilan 4 detik. |
| API menjawab HTTP 503 | Baca `dependencies.database` dan `dependencies.redis`. Pulihkan dependensi yang gagal dan periksa kembali koneksi API. |
| Port 3000 siap, sedangkan 8081 gagal | Periksa container frontend, log Nginx, dan resolusi `api:3000`. |
| API berhenti sementara kedua dependensi sehat | Periksa log startup, migrasi, dan image. Jika penyebabnya regresi rilis, jalankan prosedur darurat bagian 3.3. |

Tutup insiden setelah API dan Nginx siap, ketiga target kembali `UP`, dan pemrosesan pesanan terverifikasi.

### 4.4 Jika notifikasi Discord tidak masuk

- Jika status masih `pending`, cek durasi `for` pada aturan. Jika sudah `firing`, cek apakah alert diterima [Alertmanager](http://127.0.0.1:9093/) dan apakah ada *silence* yang berlaku.
- Jalankan `python3 scripts/monitoring.py check`. Jika penerima belum sesuai, ikuti [bagian 2.5](#25-monitoring-dan-notifikasi-discord). Jika `discord-praktikum` aktif, periksa izin baca berkas webhook, pengaturan kanal tujuan, dan apakah webhook masih tersedia di Discord. Jangan cetak URL webhook.
- Konfigurasi menunggu 2 detik untuk kelompok baru, memperbarui kelompok setiap 10 detik, dan mengulang notifikasi aktif setiap 30 menit. Setelah kondisi pulih, cek status `inactive` dan pesan `RESOLVED`. Catat terpisah jika pesan pemulihan belum terlihat.
- Sebelum membagikan log atau tangkapan layar, samarkan data pelanggan, kredensial, dan URL webhook.

## 5. Pencatatan Insiden dan Post-Mortem

Pada 29 Desember 2026, simulasi flash sale di Docker Desktop lokal memicu peringatan `HighCpuUtilization` pada Order API. Peringatan muncul saat pengujian beban dan mereda sebelum latihan pemulihan.

### 5.1 Skenario dan dampak

Skrip [simulasi flash sale](scripts/flash-sale.py) membuat 2 pesanan pada menit pertama dan 10 pada menit kedua. Laju pembuatan pesanan meningkat **5 kali lipat**. Pada menit kedua, skrip juga meminta API menjalankan beban CPU buatan selama 900 ms per panggilan, sekitar sekali per detik selama 60 detik.

Semua **12 dari 12 pesanan** mencapai status `confirmed`. Ketiga target Prometheus tetap `UP` selama rentang pengamatan 16.41–16.45 WITA. Respons HTTP melambat selama beban diagnostik. Angka latensi mencakup semua rute yang diukur sehingga tidak dapat digunakan sebagai latensi khusus pesanan.

### 5.2 Kronologi pengujian

| Waktu WITA | Peristiwa | Hasil pengamatan |
|---|---|---|
| 16:42:44,563 | Fase beban CPU dimulai | Awal pengukuran deteksi setelah satu menit pengamatan awal. |
| 16:43:05 | CPU mencapai puncak | 91,54% dari satu inti. P99 HTTP mencapai sekitar 921,43 ms. |
| Sekitar 16:43:12,65 | Skrip pertama kali membaca `firing` di Prometheus | 28,09 detik sejak awal fase beban. |
| 16:43 | Notifikasi masuk di Discord | `FIRING · HighCpuUtilization` diterima di `#devops-alerts`. Tangkapan layar menunjukkan waktu hingga menit. |
| 16:43:25 | Puncak heap Node.js | 70,30 MiB, di bawah ambang 850 MiB. |
| 16:43:45 | Puncak trafik HTTP | 1,33 permintaan/detik. Counter menunjukkan 12 pesanan. |
| 16:44:10 | Beban CPU mereda | CPU turun menjadi sekitar 1,47% dari satu inti. |
| 16:55:15,311 | Latihan rollback dimulai | API, worker, dan frontend beralih ke image stabil. |
| Sekitar 16:55:16,35 | API versi `1.0.0` siap | HTTP 200. Pemeriksaan lanjutan memastikan satu pesanan acuan tetap `confirmed`. |

### 5.3 Pengukuran deteksi dan pemulihan

| Indikator | Awal pengukuran | Akhir pengukuran | Hasil |
|---|---|---|---:|
| MTTD (*Mean Time to Detect*) | Awal fase beban CPU | Pembacaan pertama status `firing` dari API Prometheus | **28,09 detik** |
| MTTR (*Mean Time to Recover*) | Tepat sebelum Docker Compose mengganti container | API `1.0.0` melaporkan `UP` dan `/healthz/ready` menjawab HTTP 200 dengan `READY` | **1,04 detik** |

Target MTTR **kurang dari 180 detik tercapai**. Kedua angka berasal dari satu percobaan masing-masing. Waktu pengiriman Discord dicatat secara terpisah dari deteksi Prometheus. CPU sudah kembali rendah sebelum latihan rollback dimulai, sehingga 1,04 detik hanya mengukur pergantian versi hingga API siap. Pemeriksaan Nginx dan pesanan berlangsung sesudahnya.

Sumber waktu lokal tersimpan di `deployments/monitoring/.local/simulation-20261229-164244.json` dan `deployments/monitoring/.local/rollback-20261229-165515.json`. Direktori tersebut dikecualikan dari Git.

### 5.4 Analisis penyebab dan perbaikan (*blameless post-mortem*)

**Penyebab.** Permintaan diagnostik menyibukkan proses API hampir sepanjang setiap detik pada fase kedua. CPU melampaui ambang peringatan dan waktu respons meningkat. Karena laju pesanan dan beban buatan berubah bersamaan, pengujian ini belum memisahkan pengaruh masing-masing terhadap CPU.

**Hal yang berjalan baik.** Prometheus mendeteksi kondisi tersebut, Alertmanager meneruskan peringatan ke Discord, dan seluruh pesanan uji terkonfirmasi. Gauge BullMQ menunjukkan 0 pada sampel yang terekam. Pekerjaan dapat selesai di sela pengambilan sampel.

**Tindak lanjut yang disarankan**

1. Uji kenaikan pesanan tanpa diagnostik dan bandingkan dengan pengujian CPU terpisah. Ukur latensi endpoint pesanan secara khusus.
2. Tambahkan pemantauan jumlah pekerjaan menunggu dan waktu tunggu antrean agar pekerjaan singkat dapat dianalisis.
3. Simpan bukti `RESOLVED` dari Discord jika tersedia. Catat waktu penerimaannya secara terpisah dari MTTD dan MTTR.
4. Periksa akses baca GHCR dari Mac sebelum jadwal rilis berikutnya agar image yang diuji di runner dapat digunakan langsung.

### 5.5 Bukti pengujian

| Bukti | Yang dapat diverifikasi |
|---|---|
| [01 · GitHub Actions](docs/evidence/01-pipeline-green.png) | CI Gate dan DevSecOps Gate lulus pada Pull Request. |
| [02 · Prometheus Targets](docs/evidence/02-prometheus-up.png) | `order-api`, `cadvisor`, dan `node-exporter` berstatus `UP`. |
| [03 · Lonjakan di Grafana](docs/evidence/03-grafana-spike.png) | CPU melampaui garis 80%, heap meningkat, dan RPS mencapai puncak pada rentang yang sama. |
| [03b · Empat metrik aplikasi](docs/evidence/03b-grafana-metrics.png) | Counter, Gauge, Histogram, dan Summary saat simulasi. |
| [04 · Notifikasi Discord](docs/evidence/04-alert-firing.png) | Alert `HighCpuUtilization` berstatus `FIRING` pukul 16.43 WITA. |

[Dashboard pada rentang uji 16.41–16.45 WITA](http://127.0.0.1:3001/d/ope-flash-sale/flash-sale?from=1798533660000&to=1798533900000&timezone=Asia%2FMakassar) memerlukan data lokal yang masih tersimpan. Prometheus membatasi retensi hingga 24 jam atau 500 MB. Gunakan tangkapan layar untuk peninjauan setelah data kedaluwarsa.

<details>
<summary>Reproduksi opsional di lingkungan praktikum lokal</summary>

Lakukan hanya untuk pengujian baru. Langkah ini mengganti image API, membuat pesanan fiktif yang tersimpan di PostgreSQL, dan dapat memicu notifikasi Discord. Pastikan versi `1.1.0` sudah siap sesuai bagian 2, penerima Discord benar, dan alert CPU tidak aktif.

Pada uji ini, API memakai build lokal yang menambahkan instrumentasi [Summary](backend/src/telemetry/metrics.js) dan [pembacaan Gauge](backend/src/app.js). Worker dan frontend tetap memakai `1.1.0`. Untuk mereproduksinya, gunakan sumber backend yang memuat instrumentasi tersebut.

```bash
docker build --load -t local/ope-backend:1.1.0-metrics ./backend &&
  IMAGE_PREFIX=local IMAGE_TAG=1.1.0-metrics docker compose \
    -p devops-individu-14 --env-file deployments/.env \
    -f deployments/docker-compose.yml -f deployments/compose.images.yml \
    up -d --no-deps --no-build --pull never --wait api
```

Pilih **Last 5 minutes** di Grafana agar rentang waktu bergerak. Periksa `/metrics` dan ketiga target, lalu jalankan pengujian satu kali.

```bash
python3 scripts/flash-sale.py --orders
```

Catat waktu mulai, status pesanan, dan durasi sampai `FIRING`. Simpan bukti grafik serta pesan Discord untuk percobaan baru sebelum mengikuti bagian 3. Jangan menimpa bukti percobaan sebelumnya.

</details>
