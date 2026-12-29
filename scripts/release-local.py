"""Deploy the tested release or restore the running 1.0.0 images on the lab Mac."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = 'ghcr.io/blidedok/devops-group02-2026'
RELEASE_COMMIT = '19a89fc7fba8225c389347152d1b9ffe8aaaa126'
# Manifest lists published by the successful v1.1.0 workflow, run 52341257645.
DIGESTS = {
    'backend': 'sha256:ccd2b3f5c7f92c1267a2809d7debd255868aa794b72fc193591fc45c77800b98',
    'frontend': 'sha256:efe7418b0ed9e19eed0446d6e2754549d131f95f22c4e4d04e95e947f410e565',
}
COMPOSE = ['compose', '-p', 'devops-individu-14', '--env-file', 'deployments/.env',
           '-f', 'deployments/docker-compose.yml', '-f', 'deployments/compose.images.yml']
LAST_GOOD = ROOT / '.last_good_release'
SERVICES = ('api', 'worker', 'frontend')
OLD = '1.0.0'
NEW = '1.1.0'


def require(test, message):
    if not test:
        raise RuntimeError(message)


def docker(*args, capture=False):
    result = subprocess.run(['docker', *args], cwd=ROOT, check=True, text=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout.strip() if capture else None


def running_id(service):
    cid = docker(*COMPOSE, 'ps', '--status', 'running', '-q', service, capture=True)
    require(len(cid.splitlines()) == 1, f'Periksa container {service} di Docker Desktop.')
    return cid


def request(path, port=3000):
    with urlopen(f'http://127.0.0.1:{port}{path}', timeout=3) as response:
        require(response.status == 200, f'HTTP {response.status} untuk {path}')
        return json.load(response)


def ready(version, port=3000):
    live = request('/healthz/live', port)
    if live.get('version') != version or live.get('status') != 'UP':
        return False
    status = request('/healthz/ready', port)
    return status['status'] == 'READY' and all(
        status['dependencies'][name]['status'] == 'UP' for name in ('database', 'redis'))


def wait_ready(version, port, deadline):
    while time.monotonic() < deadline:
        try:
            if ready(version, port):
                return time.monotonic()
        except (OSError, URLError, ValueError, RuntimeError):
            pass
        time.sleep(.4)
    raise RuntimeError(f'API {version} belum siap di port {port}. Periksa log API dan Nginx.')


def preserve():
    # Both the worker and the API use the same backend source and Dockerfile.
    for service, component in [('api', 'backend'), ('frontend', 'frontend')]:
        image_id = docker('inspect', '--format', '{{.Image}}', running_id(service), capture=True)
        saved = f'local/ope-{component}:{OLD}'
        if docker('image', 'ls', '-q', saved, capture=True):
            require(docker('image', 'inspect', '-f', '{{.Id}}', saved, capture=True) == image_id,
                    f'Tag {saved} sudah menunjuk ke image lain. Tidak ditimpa.')
        else:
            docker('image', 'tag', image_id, saved)
        print(f'Rollback siap: {saved} ({image_id[7:19]})', flush=True)
    LAST_GOOD.write_text(OLD + '\n')


def pull_release():
    for component, digest in DIGESTS.items():
        repo = f'{REGISTRY}/ope-{component}'
        image = f'{repo}:{NEW}'
        try:
            docker('pull', image)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(
                'Gagal mengambil image GHCR. Untuk membangun dari tag Git lokal, jalankan '
                'python3 scripts/release-local.py deploy-local'
            ) from error
        refs = json.loads(docker('image', 'inspect', '-f', '{{json .RepoDigests}}', image,
                                 capture=True))
        require(repo + '@' + digest in refs, f'Digest {component} tidak cocok dengan rilis teruji.')


def build_release():
    """Build only tracked release sources, excluding the working tree and local credentials."""
    tag = f'refs/tags/v{NEW}'
    revision = subprocess.check_output(
        ['git', 'rev-parse', '--verify', tag + '^{commit}'], cwd=ROOT, text=True
    ).strip()
    require(revision == RELEASE_COMMIT, f'Tag v{NEW} tidak cocok dengan commit yang lulus CI.')
    for component in DIGESTS:
        image = f'local/ope-{component}:{NEW}'
        print(f'Membangun {image} dari v{NEW} ({revision[:7]})', flush=True)
        archive = subprocess.check_output(
            ['git', 'archive', '--format=tar', f'{revision}:{component}'], cwd=ROOT
        )
        subprocess.run(
            ['docker', 'build', '--load', '--tag', image, '--label', f'org.opencontainers.image.revision={revision}',
             '--label', f'org.opencontainers.image.version={NEW}', '-'],
            input=archive, cwd=ROOT, check=True
        )
        label = docker('image', 'inspect', '--format',
                       '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                       image, capture=True)
        require(label == revision, f'Revisi image {component} tidak sesuai.')


def main(action):
    rollback = action == 'rollback'
    source, target = (NEW, OLD) if rollback else (OLD, NEW)
    os.environ.update(IMAGE_PREFIX=REGISTRY if action == 'deploy' else 'local', IMAGE_TAG=target)
    docker(*COMPOSE, 'config', '--quiet')
    if ready(target):
        require(ready(target, 8081), 'Periksa frontend pada port 8081.')
        print(f'API dan Nginx sudah siap pada {target}. Tidak ada perubahan.')
        return
    require(ready(source), f'Pastikan versi aktif {source} dan API sehat sebelum simulasi.')
    dependencies = {name: running_id(name) for name in ('postgres', 'redis')}
    orders = request('/api/v1/orders?limit=1&status=confirmed')['data']
    order_id = orders[0]['id'] if orders else None
    if rollback:
        require(LAST_GOOD.exists() and LAST_GOOD.read_text().strip() == OLD,
                'Versi stabil belum tercatat. Periksa .last_good_release.')
        for component in DIGESTS:
            docker('image', 'inspect', '-f', '{{.Id}}', f'local/ope-{component}:{OLD}')
    else:
        preserve()
        if action == 'deploy-local':
            build_release()
        else:
            pull_release()
    # No new migrations between these releases. Keep the database and queue running.
    start_date = datetime.now().astimezone()
    started = time.monotonic()
    docker(*COMPOSE, 'up', '-d', '--no-deps', '--pull', 'never', '--no-build', *SERVICES)
    elapsed = wait_ready(target, 3000, started + 180) - started
    print(f'HTTP 200 /healthz/ready — API {target}, PostgreSQL UP, Redis UP')
    print(f'{"MTTR" if rollback else "Waktu deploy"}: {elapsed:.2f} detik', flush=True)
    wait_ready(target, 8081, time.monotonic() + 35)
    require(all(running_id(s) == cid for s, cid in dependencies.items()),
            'Container PostgreSQL atau Redis berubah selama pengujian.')
    if order_id:
        order = request('/api/v1/orders/' + order_id, 8081)['data']
        require(order['status'] == 'confirmed', 'Periksa kembali pesanan sebelum pergantian versi.')
        print('Pesanan lama tetap confirmed melalui Nginx.')
    containers = [running_id(name) for name in SERVICES]
    deadline = time.monotonic() + 75
    while True:
        states = docker('inspect', '-f', '{{.State.Health.Status}}', *containers, capture=True)
        if states.splitlines() == ['healthy'] * len(SERVICES):
            break
        require(time.monotonic() < deadline, 'Periksa hasil docker compose ps dan log layanan.')
        time.sleep(2)
    docker(*COMPOSE, 'ps', '--format', '{{.Service}}  {{.Health}}  {{.Image}}')
    if rollback:
        history = ROOT / 'deployments' / 'monitoring' / '.local'
        history.mkdir(exist_ok=True, mode=0o700)
        output = history / start_date.strftime('rollback-%Y%m%d-%H%M%S.json')
        output.write_text(json.dumps({'start': start_date.isoformat(), 'version': target,
                                      'http_status': 200, 'mttr_seconds': round(elapsed, 2),
                                      'confirmed_order_preserved': bool(order_id)}, indent=2) + '\n')
        require(elapsed < 180, 'Waktu rollback melampaui batas 3 menit.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('deploy', 'deploy-local', 'rollback'))
    try:
        main(parser.parse_args().action)
    except (OSError, subprocess.CalledProcessError, RuntimeError, ValueError) as error:
        sys.exit(f'Proses dihentikan: {error}')
