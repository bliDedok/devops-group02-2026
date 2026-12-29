"""Bounded Option B for this lab only. No external target or arbitrary URL."""
import argparse
from datetime import datetime
import json
import sys
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

import monitoring


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


local = build_opener(ProxyHandler({}), NoRedirect())


def post(path, data, expected):
    req = Request('http://127.0.0.1:3000' + path, data=json.dumps(data).encode(),
                  headers={'Content-Type': 'application/json'})
    with local.open(req, timeout=4) as response:
        if response.status != expected:
            raise RuntimeError('Respons tidak sesuai dari ' + path)
        return json.load(response)


def create_order():
    order = post('/api/v1/orders', {
        'customer_name': 'Praktikum Flash Sale',
        'customer_email': 'praktikum14@example.com',
        'items': [{'sku': 'TEST-P14', 'name': 'Produk uji', 'price': 10000, 'quantity': 2}],
    }, 201)['data']
    return order['id']


def cpu_alert():
    alerts = monitoring.read_json(9090, '/api/v1/alerts')['data']['alerts']
    return next((a['state'] for a in alerts
                 if a['labels'].get('alertname') == 'HighCpuUtilization'
                 and a['labels'].get('job') == 'order-api'), 'inactive')


def window(burst, orders, ids):
    start = time.monotonic()
    detected = None
    next_order = 0
    period = 6 if burst else 30
    while time.monotonic() - start < 60:
        tick = time.monotonic()
        elapsed = tick - start
        if orders and elapsed >= next_order:
            ids.append(create_order())
            next_order += period
        if burst:
            if detected is None and cpu_alert() == 'firing':
                detected = round(time.monotonic() - start, 2)
                print(f'FIRING terdeteksi di Prometheus. MTTD teramati {detected} detik.', flush=True)
            # Leave the event loop free between requests for health probes and scrapes.
            if elapsed < 59.15:
                post('/api/v1/diagnostics/cpu-stress', {'durationMs': 900}, 200)
        time.sleep(max(0, min(start + 60, tick + 1) - time.monotonic()))
    return detected


def simulate(orders):
    discord = monitoring.check()
    if monitoring.read_json(3000, '/healthz/live')['version'] != '1.1.0':
        raise RuntimeError('Gunakan rilis lokal 1.1.0 sebelum menguji beban.')
    if monitoring.read_json(3000, '/healthz/ready')['status'] != 'READY':
        raise RuntimeError('API belum siap.')
    if not discord:
        print('Simulasi lokal tanpa bukti notifikasi Discord.', flush=True)
    baseline, burst = [], []
    print('Pengamatan awal 60 detik. Ctrl+C menghentikan simulasi.', flush=True)
    window(False, orders, baseline)
    if cpu_alert() != 'inactive':
        raise RuntimeError('Alert CPU sudah aktif sebelum uji. Tunggu sampai normal.')
    started = datetime.now().astimezone()
    print('Mulai pengujian CPU selama 60 detik:', started.isoformat(timespec='seconds'), flush=True)
    detection = window(True, orders, burst)
    ids = baseline + burst
    confirmed = sum(monitoring.read_json(3000, '/api/v1/orders/' + i)['data']['status']
                    == 'confirmed' for i in ids)
    result = {'start': started.isoformat(), 'mttd_observed_seconds': detection,
              'orders_first_minute': len(baseline), 'orders_second_minute': len(burst),
              'confirmed': confirmed}
    name = 'simulation-' + started.strftime('%Y%m%d-%H%M%S') + '.json'
    (monitoring.LOCAL / name).write_text(json.dumps(result, indent=2) + '\n')
    if orders:
        print(f'Pesanan per menit: {len(baseline)} lalu {len(burst)}. Confirmed: {confirmed}/{len(ids)}.')
    print('Simpan grafik CPU, heap, dan RPS dari Grafana.')
    if detection is None:
        raise RuntimeError('FIRING belum teramati. Periksa metrik CPU dan aturan Prometheus.')
    if discord:
        print('Periksa FIRING di Discord #devops-alerts. Waktu penerimaan pesan terpisah dari MTTD.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--orders', action='store_true',
                        help='Tambah 2 lalu 10 pesanan fiktif di PostgreSQL lokal selama dua menit.')
    try:
        simulate(parser.parse_args().orders)
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        sys.exit(f'Uji dihentikan: {error}')
