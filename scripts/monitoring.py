"""Pantau layanan lokal dan atur peringatan Discord melalui Alertmanager."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from urllib.request import urlopen

BASE = Path(__file__).resolve().parents[1] / 'deployments' / 'monitoring'
LOCAL = BASE / '.local'
AM = LOCAL / 'alertmanager'
DISCORD_RECEIVER = 'discord-praktikum'
WEBHOOK = AM / 'discord-webhook'
LOCAL_ONLY = AM / 'local-only'
TARGETS = {'order-api', 'cadvisor', 'node-exporter'}
CADVISOR_VERSION = 'v0.62.0'
# SHA-256 values from the google/cadvisor release for the static Linux executables.
CADVISOR_SHA256 = {
    'arm64': '65c30edce4f7fc32679636b2cff654bc424439031fbf45a3e75faca9c37111f5',
    'amd64': '3c955ab8eb96acd1bb047feaa1c59481e140c027520b718e2a7c9610e308263f',
}


def compose(*args):
    subprocess.run(['docker', 'compose', '-f', str(BASE / 'compose.yml'), *args],
                   check=True, cwd=BASE)


def read_json(port, path):
    with urlopen(f'http://127.0.0.1:{port}{path}', timeout=3) as response:
        return json.load(response)


def private_file(path, data):
    # The 0700 parent keeps these files private on the Mac. Non-root containers
    # receive only the specific file or subdirectory that they need, read-only.
    tmp = path.parent / ('.tmp-' + secrets.token_hex(8))
    tmp.write_text(data)
    tmp.chmod(0o444)
    tmp.replace(path)


def prepare():
    LOCAL.mkdir(exist_ok=True, mode=0o700)
    LOCAL.chmod(0o700)
    AM.mkdir(exist_ok=True)
    AM.chmod(0o755)
    if not (LOCAL / 'grafana-password').exists():
        private_file(LOCAL / 'grafana-password', secrets.token_urlsafe(32))
    # Compose mounts two files, never the whole credentials directory.
    if not (AM / 'alertmanager.yml').exists():
        private_file(AM / 'alertmanager.yml', (BASE / 'alertmanager.yml').read_text())
    if not WEBHOOK.exists():
        private_file(WEBHOOK, '')


def prepare_cadvisor():
    machine = subprocess.check_output(
        ['docker', 'info', '--format', '{{.Architecture}}'], text=True
    ).strip().lower()
    arch = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(machine, machine)
    if arch not in CADVISOR_SHA256:
        raise RuntimeError(f'Arsitektur Docker belum didukung untuk cAdvisor: {machine}')
    expected = CADVISOR_SHA256[arch]
    context = LOCAL / 'cadvisor'
    context.mkdir(exist_ok=True, mode=0o700)
    binary = context / 'cadvisor'
    if not binary.is_file() or hashlib.sha256(binary.read_bytes()).hexdigest() != expected:
        print(f'Mengunduh cAdvisor {CADVISOR_VERSION} untuk Linux {arch} dari GitHub Releases…', flush=True)
        url = (f'https://github.com/google/cadvisor/releases/download/{CADVISOR_VERSION}/'
               f'cadvisor-{CADVISOR_VERSION}-linux-{arch}')
        with urlopen(url, timeout=90) as response:
            data = response.read(64 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != expected:
            raise RuntimeError('Checksum cAdvisor tidak sesuai. Build dihentikan.')
        temp = context / ('.tmp-' + secrets.token_hex(8))
        temp.write_bytes(data)
        temp.replace(binary)
    print(f'cAdvisor {CADVISOR_VERSION} ({arch}) siap, SHA-256 cocok.', flush=True)


def valid_webhook(value):
    return re.fullmatch(r'https://discord\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+', value) is not None


def saved_webhook():
    return WEBHOOK.is_file() and valid_webhook(WEBHOOK.read_text().strip())


def discord_active():
    receivers = [r['name'] for r in read_json(9093, '/api/v2/receivers')]
    if receivers == ['local']:
        return False
    if receivers != [DISCORD_RECEIVER]:
        raise RuntimeError('Penerima Alertmanager tidak sesuai. Periksa konfigurasi Discord.')
    if not saved_webhook():
        raise RuntimeError('Webhook lokal tidak valid. Jalankan python3 scripts/monitoring.py discord.')
    return True


def check():
    targets = read_json(9090, '/api/v1/targets?state=active')['data']['activeTargets']
    status = {t['labels']['job']: t['health'] for t in targets}
    failures = [f'{job}={status.get(job, "belum tersedia")}' for job in sorted(TARGETS)
                if status.get(job) != 'up']
    if failures:
        raise RuntimeError('Target Prometheus: ' + ', '.join(failures))
    if not read_json(9090, '/api/v1/alertmanagers')['data']['activeAlertmanagers']:
        raise RuntimeError('Alertmanager belum terhubung.')
    if read_json(3001, '/api/health').get('database') != 'ok':
        raise RuntimeError('Grafana belum siap.')
    if read_json(9093, '/api/v2/status')['cluster']['status'] not in ('ready', 'disabled'):
        raise RuntimeError('Alertmanager belum siap.')
    print('Prometheus: order-api UP | cadvisor UP | node-exporter UP')
    print('Bukti 2: http://127.0.0.1:9090/targets')
    print('Grafana: http://127.0.0.1:3001/d/ope-flash-sale/flash-sale?from=now-5m&to=now&refresh=5s')
    active = discord_active()
    if active:
        print(f'Discord: penerima {DISCORD_RECEIVER} aktif di Alertmanager.')
    else:
        print('Mode lokal tanpa notifikasi. Aktifkan dengan python3 scripts/monitoring.py discord.')
    return active


def wait_for_stack(expected_discord):
    deadline = time.monotonic() + 100
    while True:
        try:
            if check() != expected_discord:
                raise RuntimeError('Alertmanager belum memuat penerima yang dipilih.')
            return
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            if time.monotonic() >= deadline:
                compose('ps', '-a')
                raise RuntimeError(f'Periksa monitoring. Pemeriksaan terakhir: {error}') from None
            time.sleep(3)


def prompt_webhook():
    if not sys.stdin.isatty():
        raise RuntimeError('Masukkan webhook melalui Terminal interaktif.')
    reuse = saved_webhook()
    hint = ' (Enter untuk memakai webhook tersimpan)' if reuse else ''
    value = getpass.getpass('Webhook Discord' + hint + ': ').strip()
    if not value and reuse:
        return None
    if not valid_webhook(value):
        raise RuntimeError('Format webhook Discord tidak valid. Salin ulang dari pengaturan kanal.')
    return value


def configure_receiver(action):
    # Only the two checked-in templates are eligible for activation.
    new_url = prompt_webhook() if action == 'discord' else None
    active = action == 'discord' or (
        action == 'up' and not LOCAL_ONLY.exists() and saved_webhook()
    )
    template = BASE / ('discord.yml' if active else 'alertmanager.yml')
    config = AM / 'alertmanager.yml'
    content = template.read_text()
    changed = not config.exists() or config.read_text() != content

    if changed or action != 'up':
        # Validate the template before replacing any working configuration.
        compose('run', '--rm', '--no-deps', '-T', '--entrypoint', '/bin/amtool',
                '-v', f'{template}:/tmp/receiver.yml:ro', 'alertmanager',
                'check-config', '/tmp/receiver.yml')
    if new_url:
        private_file(WEBHOOK, new_url)
    if action == 'local':
        LOCAL_ONLY.touch()
    elif action == 'discord':
        LOCAL_ONLY.unlink(missing_ok=True)
    if changed:
        private_file(config, content)
    return active, changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'action', choices=['up', 'check', 'discord', 'local'],
        help='up menyalakan layanan, check memeriksa, discord memasang webhook, local menjeda notifikasi',
    )
    action = parser.parse_args().action
    if action == 'check':
        check()
        return
    prepare()
    if action == 'up':
        prepare_cadvisor()
        compose('config', '--quiet')
    active, changed = configure_receiver(action)
    if action == 'up':
        compose('up', '-d', '--build')
    if action != 'up' or changed:
        # A file bind mount must be refreshed after an atomic file replacement.
        compose('up', '-d', '--no-deps', '--force-recreate', 'alertmanager')
    wait_for_stack(active)


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.CalledProcessError, RuntimeError, ValueError, KeyError) as error:
        sys.exit(f'Pemeriksaan terhenti: {error}')
