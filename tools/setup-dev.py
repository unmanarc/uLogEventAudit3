#!/usr/bin/env python3
"""Install an isolated development configuration; preserve existing local settings."""
import argparse
import json
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess


def write_new(path, content, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x') as stream:
            stream.write(content)
        path.chmod(mode)
    except FileExistsError:
        pass


def link_new(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() and path.resolve() == target.resolve():
        return
    if path.exists() or path.is_symlink():
        raise RuntimeError(f'Refusing to replace {path}')
    path.symlink_to(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', type=Path, default=Path.home() / 'Devel/ROOT')
    parser.add_argument('--build-dir', type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    prefix = args.prefix.resolve()
    build = (args.build_dir or Path.home() / 'Devel/builds/uLogEventAudit3').resolve()
    config = prefix / 'etc/ulogeventaudit3'
    ssl_dir = config / 'ssl'
    logs = prefix / 'var/log/ulogeventaudit3'
    logs.mkdir(parents=True, exist_ok=True)
    ssl_dir.mkdir(parents=True, exist_ok=True)
    if not (ssl_dir / 'server.crt').exists() and not (ssl_dir / 'server.key').exists():
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-nodes',
            '-keyout', str(ssl_dir / 'server.key'), '-out', str(ssl_dir / 'server.crt'),
            '-days', '825', '-subj', '/CN=localhost',
            '-addext', 'subjectAltName=DNS:localhost,DNS:audit.localhost,IP:127.0.0.1',
            '-addext', 'basicConstraints=critical,CA:TRUE',
        ], check=True, capture_output=True)
    if not (ssl_dir / 'server.key').exists() or not (ssl_dir / 'server.crt').exists():
        raise RuntimeError('Incomplete TLS key/certificate pair')
    (ssl_dir / 'server.key').chmod(0o600)
    auth_ca = prefix / 'etc/ufastauthd3/tls/ca.crt'
    if not (ssl_dir / 'auth-ca.crt').exists():
        shutil.copyfile(auth_ca, ssl_dir / 'auth-ca.crt')
    url = 'https://localhost:33100'
    text = (repo / 'etc/ulogeventaudit3/appvars.conf').read_text()
    for old, new in {
        'REPLACEME_RPC_ALERTS_PSK': secrets.token_hex(32),
        'REPLACEME_RPC_LOG2JSON_PSK': secrets.token_hex(32),
        '/var/log/ulogeventaudit3': str(logs),
        '/var/www/ulogeventaudit3': str(prefix / 'var/www/ulogeventaudit3'),
        '33000': '33100', '33001': '33101',
        'https://audit.localhost:33100': url,
        'RPCServerHost "audit.localhost"': 'RPCServerHost "localhost"',
        'WebListenAddr "0.0.0.0"': 'WebListenAddr "127.0.0.1"',
    }.items():
        text = text.replace(old, new)
    # Secrets live only in appvars.conf; service files retain references to them.
    write_new(config / 'appvars.conf', text)
    for source in (repo / 'etc/ulogeventaudit3/services').glob('*.conf'):
        write_new(config / 'services' / source.name, source.read_text())
    write_new(config / 'managed/alert-inputs.d/00000000-dev-local.json', json.dumps({
        'Description': 'Local development JSON input', 'ListenAddr': '127.0.0.1',
        'ListenPort': 19999, 'id': 'dev-local',
    }, indent=2) + '\n')
    for collection in ['rules.d', 'actions.d']:
        (config / 'managed' / collection).mkdir(parents=True, exist_ok=True)
    source = repo / 'etc/ulogeventaudit3'
    for file in sorted((source / 'managed/syslog-inputs.d').glob('*.json')):
        endpoint = json.loads(file.read_text())
        endpoint['ListenAddr'] = '127.0.0.1'
        endpoint['ListenPort'] = 11514
        write_new(config / 'managed/syslog-inputs.d' / file.name, json.dumps(endpoint, indent=2) + '\n')
    for file in sorted((source / 'managed/outputs.d').glob('*.json')):
        endpoint = json.loads(file.read_text())
        if endpoint['id'] == 'alerts':
            endpoint['Port'] = 19999
            write_new(config / 'managed/outputs.d' / file.name, json.dumps(endpoint, indent=2) + '\n')
    (config / 'managed/syslog_modules.d').mkdir(parents=True, exist_ok=True)
    link_new(prefix / 'var/www/ulogeventaudit3', repo / 'ul3_web/var/www/ulogeventaudit3')
    for name in ['ul3_web', 'ul3_alert', 'ul3_log2json']:
        binary = build / name / name
        if not binary.is_file():
            raise RuntimeError(f'Build first: missing {binary}')
        link_new(prefix / 'bin' / name, binary)
        launcher = prefix / 'bin' / (name + '-dev')
        # Launchers are generated code; refresh their shared configuration root on every run.
        launcher.write_text('#!/bin/bash\nset -e\n'
                  + f'export LD_LIBRARY_PATH={shlex.quote(str(prefix / "lib"))}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}\n'
                  + f'exec {shlex.quote(str(prefix / "bin" / name))} -c {shlex.quote(str(config))} "$@"\n')
        launcher.chmod(0o755)
        write_new(prefix / 'lib/systemd/user' / (name + '-dev.service'),
                  f'[Unit]\nDescription=uLogEventAudit3 development {name}\n\n'
                  f'[Service]\nExecStart={shlex.quote(str(launcher))}\n'
                  + ('Restart=always\n' if name == 'ul3_log2json' else 'Restart=on-failure\n')
                  + 'RestartSec=5\n\n'
                  '[Install]\nWantedBy=default.target\n', 0o644)
    write_new(config / 'README.txt', f'''Local uLogEventAudit3 development installation

Web: {url}/ (loopback only)
RPC TLS-PSK: localhost:33101
Audit syslog TCP input: 127.0.0.1:11514
Alert JSON TCP input: 127.0.0.1:19999
Web resources: {prefix}/var/www/ulogeventaudit3
Web logs: {logs}
Local browser certificate: {ssl_dir}/server.crt

Start in three terminals:
  {prefix}/bin/ul3_web-dev
  {prefix}/bin/ul3_alert-dev
  {prefix}/bin/ul3_log2json-dev
Stop with Ctrl+C. Optional user units: {prefix}/lib/systemd/user.

All services use {config}. Edit appvars.conf for shared deployment values;
services/ holds service settings, ssl/ holds TLS files, and managed/ holds GUI collections.
Register ULOGEVENTAUDIT3 in uFastAuthD3 (https://iamadmin.localhost:9443).
Allow origin {url}, redirect {url}/ and callback {url}/auth/api/v1/callback.
Enable embedded authentication for this application.
Set ApplicationAPIKey in {config}/appvars.conf (0600), or export UL3_API_KEY.
Assign AUDIT_ADMIN to the test user.
APISync: login.localhost:7081; auth proxy: login.localhost:7080; login portal: 8443.
The existing uFastAuthD3 CA is reused. Its server certificate must cover login.localhost.

Rules and actions start empty; the converter sends events to the local alert engine.
Running tools/setup-dev.py again preserves existing configuration and credentials.
Rebuild: cmake --build {build} -j 4
''', 0o644)
    print(f'Installation ready at {prefix}; web: {url}/')


if __name__ == '__main__':
    main()
