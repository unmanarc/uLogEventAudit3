#!/usr/bin/env python3
"""Exercise the three real daemons using a temporary APISync fixture and TLS certificates.
Checks APISync, authentication, the REST console and audit-to-action processing.
No existing configuration, account, or running service is modified.
"""
import argparse
import base64
import concurrent.futures
import hashlib
import hmac
import http.client
import http.server
import json
import os
import re
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
SECRET = 'integration-only-secret-with-at-least-32-bytes'
ALERTS_PSK = 'integration-alerts-literal_PSK-0123456789'
LOG2JSON_PSK = 'integration-converter-literal_PSK-0123456789'


def read_collection(path):
    """Read ordered object files for persistence assertions."""
    return [json.loads(file.read_text()) for file in sorted(path.glob('*.json'))]


def write_collection(path, definitions):
    """Seed a backend collection using one file per object."""
    path.mkdir(parents=True, exist_ok=True)
    for file in path.glob('*.json'):
        file.unlink()
    for index, definition in enumerate(definitions):
        (path / f'{index:08d}.json').write_text(json.dumps(definition))


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def token(scopes, app='ULOGEVENTAUDIT3', expired=False, subject='test-user'):
    def b64(value):
        return base64.urlsafe_b64encode(value).rstrip(b'=')
    head = b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode())
    body = b64(json.dumps({'sub': subject, 'app': app, 'type': 'access',
                          'scopes': scopes, 'jti': 'test-csrf-id', 'iat': int(time.time())-60,
                          'exp': int(time.time()) + (-1 if expired else 3600)}).encode())
    data = head+b'.'+body
    return (data+b'.'+b64(hmac.new(SECRET.encode(), data, hashlib.sha256).digest())).decode()


class AppSync(http.server.BaseHTTPRequestHandler):
    requests = []
    audit_origin = ""
    branding_fields = {'icon', 'logo'}
    branding_status = 200
    branding_validated = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        """Model embedded portal responses to check the real proxy's routing and cookies."""
        assert self.headers.get('x-api-key') == 'integration-app-key'
        assert self.headers.get('Origin') == self.audit_origin
        if self.path == '/retokenize/':
            self.send_response(302)
            self.send_header('Location', '/login/?loggedIn=false')
            payload = b''
        elif self.path == '/logout/':
            self.send_response(302)
            self.send_header('Location', '/')
            self.send_header('Set-Cookie', 'PortalSession=; Path=/; Max-Age=0; Secure; HttpOnly')
            payload = b''
        else:
            assert self.path in ('/', '/assets/probe.js'), self.path
            self.send_response(200)
            self.send_header('Set-Cookie', 'PortalSession=fixture; Path=/; Secure; HttpOnly')
            payload = b'embedded login fixture'
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if self.path == '/api/v1/callback':
            # Verify callback transport and cookie paths, not uFastAuthD3 token validation.
            assert self.headers.get('x-api-key') == 'integration-app-key'
            assert self.headers.get('Origin') == self.audit_origin
            self.rfile.read(int(self.headers['Content-Length']))
            payload = b'{"callback":"embedded"}'
            self.send_response(200)
            self.send_header('Set-Cookie', 'AccessToken=fixture; Path=/; Secure; HttpOnly')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert body['APIKEY'] == 'integration-app-key'
        assert 'APP=ULOGEVENTAUDIT3' in self.path
        name = urllib.parse.urlsplit(self.path).path.rsplit('/', 1)[-1]
        self.requests.append((name, body))
        if name == 'getApplicationJWTConfig':
            result = {'tokensConfiguration': {'signAlgorithm': 'HS256'}}
        elif name == 'getApplicationJWTValidationKey':
            result = SECRET
        elif name == 'updateAccessControlContext':
            assert {s['id'] for s in body['scopes']} == {'stats', 'control'}
            result = {}
        elif name == 'updateApplicationBranding':
            images = ROOT/'ul3_web/var/www/ulogeventaudit3/global/assets/images'
            assert set(body['branding']) == self.branding_fields
            for field, limit in [('icon', 64 * 1024), ('logo', 256 * 1024)]:
                if field not in body['branding']:
                    continue
                prefix, encoded = body['branding'][field].split(',', 1)
                assert prefix == 'data:image/png;base64'
                image = base64.b64decode(encoded, validate=True)
                assert image == (images/f'{field}.png').read_bytes()
                assert image.startswith(b'\x89PNG\r\n\x1a\n') and len(image) <= limit
            type(self).branding_validated += 1
            result = {}
        else:
            raise AssertionError(name)
        payload = json.dumps(result).encode()
        self.send_response(self.branding_status if name == 'updateApplicationBranding' else 200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--build-dir', type=Path, default=ROOT/'build/mantids30')
    parser.add_argument('--library-dir', type=Path, help='Directory containing libMantids30 shared libraries')
    args = parser.parse_args()
    if args.library_dir:
        os.environ['LD_LIBRARY_PATH'] = str(args.library_dir.resolve()) + ':' + os.environ.get('LD_LIBRARY_PATH', '')
    processes = []
    logfiles = []
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), AppSync)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix='ul3-rest-') as temp:
        tmp = Path(temp)
        try:
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                            '-keyout', str(tmp/'server.key'), '-out', str(tmp/'server.crt'),
                            '-days', '1', '-subj', '/CN=localhost',
                            '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'],
                           check=True, capture_output=True)
            web_port, rpc_port, alert_port, input_port = [free_port() for _ in range(4)]
            # Exercise the shipped login/proxy configuration, with plain HTTP fixture upstreams.
            sample = (ROOT/'etc/ulogeventaudit3/services/webserver.conf').read_text()
            embedded_config = sample[sample.index('    Proxies\n'):sample.index('\n}\n\n; OS')]
            embedded_config = embedded_config.replace('UseTLS true', 'UseTLS false')
            AppSync.audit_origin = f'https://localhost:{web_port}'
            config = f'''
Logs {{ ShowColors false ShowDate false }}
ResourceMonitor {{ SamplesPerSeries 2 }}
AppVars {{
    ApplicationName ULOGEVENTAUDIT3
    ApplicationKey integration-app-key
    AlertsPSK {ALERTS_PSK}
    Log2JSONPSK {LOG2JSON_PSK}
    AuthHost 127.0.0.1
    AuthHandlerPort {server.server_port}
    LoginPortalPort {server.server_port}
    RPCPort {rpc_port}
    RPCServerHost localhost
    ResourceSamplesPerSeries 2
    WebPort {web_port}
    SyncPort {server.server_port}
    TLSCert {tmp}/server.crt
    TLSKey {tmp}/server.key
    WebRoot {ROOT}/ul3_web/var/www/ulogeventaudit3
    AuditURL https://localhost:{web_port}
    APP ignored-app-name
    APIKEY ignored-app-key
}}
Authentication {{ AppName %ApplicationName% APIKey %ApplicationKey% }}
RPCServer {{
    AlertsPSK %AlertsPSK%
    Log2JSONPSK %Log2JSONPSK%
    ListenAddr 127.0.0.1
    ListenPort %RPCPort%
}}
WebService {{
    Listener_TLS {{
        Protocol TLS
        ListenAddr 127.0.0.1
        ListenPort %WebPort%
        TLS {{ CertFile %TLSCert% KeyFile %TLSKey% }}
    }}
    Logs {{ Dir {tmp} File access.log }}
    ResourcesPath %WebRoot%/webroot
    OverlappedDirectories {{ /assets {{ Path %WebRoot%/global/assets }} }}
    JWT {{ UseAPISync true }}
    APISync {{ APISyncHost %AuthHost% APISyncPort %SyncPort% UseTLS false }}
    Branding {{ IconPath %WebRoot%/global/assets/images/icon.png LogoPath %WebRoot%/global/assets/images/logo.png }}
    API {{ Origins %AuditURL% }}
    Threads {{ UseThreadPool false MaxConcurrentClients 32 }}
{embedded_config}
}}
'''
            # Every daemon reads the same private deployment file and configuration root.
            shared_start = config.index('AppVars {')
            shared_end = config.index('\nAuthentication')
            (tmp/'appvars.conf').write_text(config[shared_start:shared_end])
            (tmp/'appvars.conf').chmod(0o600)
            (tmp/'services').mkdir()
            (tmp/'services/webserver.conf').write_text(config[:shared_start] + config[shared_end:])
            (tmp/'services/webserver.conf').chmod(0o600)

            def launch(name, directory):
                log = open(tmp/(name+'.log'), 'w+')
                logfiles.append(log)
                proc = subprocess.Popen([str(args.build_dir.resolve()/name/name), '-c', str(directory)],
                                        stdout=log, stderr=subprocess.STDOUT)
                processes.append(proc)
                return proc

            # Duplicate identities must not collapse onto one shared secret at server startup.
            shared_file = tmp/'appvars.conf'
            shared_config = shared_file.read_text()
            shared_file.write_text(shared_config.replace(LOG2JSON_PSK, ALERTS_PSK))
            rejected = subprocess.run([str(args.build_dir.resolve()/'ul3_web/ul3_web'), '-c', str(tmp)],
                                      text=True, capture_output=True, timeout=10)
            diagnostic = rejected.stdout + rejected.stderr
            assert rejected.returncode != 0 and 'Configure distinct RPC PSKs' in diagnostic, diagnostic
            assert ALERTS_PSK not in diagnostic
            shared_file.write_text(shared_config)

            web_process = launch('ul3_web', tmp)
            context = ssl.create_default_context(cafile=str(tmp/'server.crt'))

            def request(path, jwt=None, method='GET', data=None, csrf=None, include_headers=False):
                conn = http.client.HTTPSConnection('localhost', web_port, context=context, timeout=5)
                headers = {'User-Agent': 'curl/8.0', 'Origin': f'https://localhost:{web_port}'}
                if jwt:
                    headers['Cookie'] = 'AccessToken='+jwt
                if csrf:
                    headers['X-CSRF-Token'] = csrf
                if method == 'GET' and data is not None:
                    path += '?'+urllib.parse.quote(json.dumps(data), safe='')
                body = None if data is None or method == 'GET' else json.dumps(data)
                if body:
                    headers['Content-Type'] = 'application/json'
                conn.request(method, path, body, headers)
                response = conn.getresponse()
                result = response.status, response.read().decode()
                if include_headers:
                    result += (dict(response.getheaders()),)
                conn.close()
                return result

            def rpc(target, method, jwt=None, data=None, csrf=None):
                """Call the scoped POST gateway with a bare backend method name."""
                scope, name = method.split('.', 1)
                return request('/api/v1/remote.'+scope, jwt, 'POST',
                               {'target': target, 'method': name, 'payload': data or {}}, csrf)

            def eventually(check, description):
                deadline = time.monotonic()+15
                while time.monotonic() < deadline:
                    try:
                        if check():
                            return
                    except (ConnectionError, OSError, http.client.HTTPException):
                        pass
                    if any(proc.poll() is not None for proc in processes):
                        raise AssertionError('A service exited: '+description)
                    time.sleep(.1)
                raise AssertionError('Timed out: '+description)

            admin, reader = token(['stats', 'control']), token(['stats'])
            eventually(lambda: request('/api/v1/session', admin)[0] == 200, 'web startup / APISync')
            assert (tmp/'managed').is_dir(), 'Web startup must create the managed root'
            assert sum(name == 'updateApplicationBranding' for name, _ in AppSync.requests) == 1

            def restart_web(web_config):
                """Check branding failure policies through the real service startup path."""
                nonlocal web_process
                web_process.terminate()
                web_process.wait(timeout=10)
                processes.remove(web_process)
                (tmp/'services/webserver.conf').write_text(web_config)
                web_process = launch('ul3_web', tmp)
                eventually(lambda: request('/api/v1/session', admin)[0] == 200, 'web restart / branding')

            web_config = (tmp/'services/webserver.conf').read_text()
            icon_setting = 'IconPath %WebRoot%/global/assets/images/icon.png'
            logo_setting = 'LogoPath %WebRoot%/global/assets/images/logo.png'
            AppSync.branding_fields = {'logo'}
            # Missing and oversized icons must be omitted while the logo still synchronizes.
            oversized_icon = tmp/'oversized-icon.png'
            oversized_icon.write_bytes(b'x' * (64 * 1024 + 1))
            for icon_path in [tmp/'missing-icon.png', oversized_icon]:
                previous = len(AppSync.requests)
                restart_web(web_config.replace(icon_setting, f'IconPath {icon_path}'))
                assert sum(name == 'updateApplicationBranding' for name, _ in AppSync.requests[previous:]) == 1
            previous = len(AppSync.requests)
            restart_web(web_config.replace(icon_setting, f'IconPath {tmp}/missing-icon.png')
                        .replace(logo_setting, f'LogoPath {tmp}/missing-logo.png'))
            assert not any(name == 'updateApplicationBranding' for name, _ in AppSync.requests[previous:])
            # A rejected upload must not prevent authenticated service startup.
            AppSync.branding_fields = {'icon', 'logo'}
            AppSync.branding_status = 503
            previous = len(AppSync.requests)
            restart_web(web_config)
            assert any(name == 'updateApplicationBranding' for name, _ in AppSync.requests[previous:])
            AppSync.branding_status = 200
            assert AppSync.branding_validated == sum(name == 'updateApplicationBranding' for name, _ in AppSync.requests)
            # Unauthenticated navigation, portal assets and callback transport stay on this origin.
            status, _, headers = request('/', include_headers=True)
            assert status == 302 and headers['Location'] == '/auth/retokenize/', (status, headers)
            status, _, headers = request('/auth/retokenize/', include_headers=True)
            assert status == 302 and headers['Location'] == '/login/?loggedIn=false', (status, headers)
            for path in ['/login/', '/login/assets/probe.js']:
                status, body, headers = request(path, include_headers=True)
                assert status == 200 and body == 'embedded login fixture', (path, status, body)
                assert re.search(r'Path=/login/?(?:;|$)', headers['Set-Cookie'], re.I), headers
            status, body, headers = request('/auth/api/v1/callback', method='POST', data={}, include_headers=True)
            assert status == 200 and json.loads(body)['callback'] == 'embedded', (status, body)
            assert re.search(r'Path=/(?:;|$)', headers['Set-Cookie'], re.I), headers
            status, _, headers = request('/login/logout/', include_headers=True)
            assert status == 302 and headers['Location'] == '/', (status, headers)
            assert re.search(r'Path=/login/?(?:;|$)', headers['Set-Cookie'], re.I), headers
            status, payload = request('/api/v1/session', admin)
            assert json.loads(payload)['csrfToken'] == 'test-csrf-id'
            for jwt in (None, admin+'bad', token(['stats'], app='OTHER'), token(['stats'], expired=True)):
                assert request('/api/v1/session', jwt)[0] == 403
            assert rpc('ALERTS', 'stats.SystemStats', jwt=token([]))[0] == 401
            assert rpc('ALERTS', 'stats.SystemStats', jwt=reader)[0] == 503
            for invalid in [None, {}, {'target': 'OTHER', 'method': 'SystemStats'},
                            {'target': 'ALERTS', 'method': 'control.ReloadApp'},
                            {'target': 'ALERTS', 'method': 'SystemStats', 'payload': 1}]:
                assert request('/api/v1/remote.stats', reader, 'POST', invalid)[0] == 400
            assert request('/api/v1/alerts/stats', reader)[0] == 404
            assert request('/api/v1/resources/3s', reader)[0] == 404
            for target in ['WEB', 'ALERTS', 'LOG2JSON']:
                assert rpc(target, 'stats.ResourceMonitor', token([]), {'resolution': '3s'})[0] == 401
                assert rpc(target, 'stats.ResourceMonitor', data={'resolution': '3s'})[0] == 403
            for data in [{}, {'resolution': '5m'}, {'resolution': 3}]:
                status, body = rpc('WEB', 'stats.ResourceMonitor', reader, data)
                assert status == 200 and json.loads(body) == {'error': 'invalid_resolution'}, (status, body)
            assert rpc('WEB', 'stats.MissingMethod', reader)[0] == 502
            assert rpc('WEB', 'control.ResourceMonitor', admin, {'resolution': '3s'}, 'test-csrf-id')[0] == 502
            status, body = rpc('WEB', 'stats.ResourceMonitor', reader, {'resolution': '3s'})
            history = json.loads(body)
            assert status == 200 and history['capacity'] == 2 and history['component'] == 'web', (status, body)
            for target in ['ALERTS', 'LOG2JSON']:
                assert rpc(target, 'stats.ResourceMonitor', reader, {'resolution': '3s'})[0] == 503
            assert rpc('ALERTS', 'control.SaveRunningRules', jwt=reader, data={}, csrf='test-csrf-id')[0] == 401
            assert rpc('ALERTS', 'control.SaveRunningRules', jwt=admin, data={})[0] == 403
            assert request('/api/v1/not-a-resource', admin)[0] == 404
            assert request('/resources.conf', admin)[0] in (403,404)
            status, page = request('/mods/alerts/rules.html', admin)
            assert status == 200 and '<!doctype html>' in page and '<%include:' not in page and '{{' not in page, (status, page[:400])
            assert '<span id="welcome">test-user</span>' in page and 'ruleCmd(' in page
            assert '>Remove</a>' in page and '/assets/js/jquery.min.js' in page
            assert '/auth/assets/js/auth.js' in page
            assert 'cdn.jsdelivr.net' not in page and 'code.jquery.com' not in page
            for path in ['/mods/alerts/rules.html', '/mods/alerts/rules', '/mods/alerts/']:
                status, page = request(path, reader)
                assert status == 200 and '{{' not in page, (path, status, page[:400])
                assert '>Remove</a>' not in page and 'href="/mods/alerts/rule-add.html"' not in page
            for path in ['/includes/layout/inc.header.html', '/includes/alerts/inc.links.html']:
                assert request(path, admin)[0] in (403, 404), path
            for path in ['/mods/alerts/rule-add.html', '/mods/alerts/action-add', '/mods/alerts/input-add.html']:
                assert request(path, reader)[0] == 403, path
                status, page = request(path, admin)
                assert status == 200 and '{{' not in page and 'id="editor-form"' in page, (path, status)
            assert request('/mods/alerts/stats.html', token([]))[0] == 403
            assert request('/mods/system/resources.html', token([]))[0] == 403
            for jwt in [reader, admin]:
                status, page = request('/mods/system/resources.html', jwt)
                assert status == 200 and '{{' not in page, (status, page)
                assert 'id="resource-dashboard"' in page and '/assets/js/resources.js' in page
                assert page.index('>Overview</a>') < page.index('>System resources</a>') < page.index('>Rules &amp; alerts</a>')
            status, page = request('/mods/alerts/rules.html', token(['stats', 'controller']))
            assert status == 200 and '>Remove</a>' not in page
            assert request('/mods/alerts/rule-add.html', token(['stats', 'controller']))[0] == 403
            for jwt in [reader, admin]:
                status, page = request('/mods/log2json/modules.html', jwt)
                assert status == 200 and '{{' not in page, (status, page)
                assert '<tbody id="modules-list">' in page and '<dialog id="module-dialog"' in page
            for path in ['/', '/index.html', '/mods/log2json/eventsph.html']:
                status, page = request(path, admin)
                assert status == 200 and '{{' not in page and '<span id="welcome">test-user</span>' in page, (path, status)
                if path in ['/', '/index.html']:
                    assert 'id="resource-dashboard"' not in page and '/assets/js/resources.js' not in page
            # Each endpoint page contains configuration and activity with one navigation entry.
            for path, config_id, activity_id in [
                    ('/mods/alerts/inputs.html', 'span-alerts-inputsconfig-body', 'span-alerts-input-body'),
                    ('/mods/log2json/inputs.html', 'endpoints-list', 'span-log2json-input-body'),
                    ('/mods/log2json/outputs.html', 'endpoints-list', 'span-log2json-output-body')]:
                for jwt in [reader, admin]:
                    status, page = request(path, jwt)
                    assert status == 200 and '{{' not in page, (path, status)
                    assert f'id="{config_id}"' in page and f'id="{activity_id}"' in page, path
                    assert 'href="/mods/alerts/inputsconfig.html"' not in page
                    assert 'href="/mods/log2json/inputsconfig.html"' not in page
                    assert 'href="/mods/log2json/outputsconfig.html"' not in page
                    if path.startswith('/mods/alerts/'):
                        assert ('href="/mods/alerts/input-add.html"' in page) == (jwt == admin)
                        assert ('class="btn btn-danger btn-sm remove-input"' in page) == (jwt == admin)
            status, page = request('/mods/alerts/input-add.html', admin)
            assert status == 200 and '/mods/alerts/inputsconfig.html' not in page
            assert 'href="/mods/alerts/inputs.html"' in page
            # Check navigation in rendered pages, including the independent overview shortcuts.
            for path in ['/', '/mods/log2json/inputs.html']:
                status, page = request(path, reader)
                assert status == 200, (path, status)
                assert 'id="mainview-log2json-modules-link"' in page, (path, 'missing sidebar module link')
                assert 'id="mainview-alerts-rules-link"' in page, (path, 'missing alerts sidebar links')
                content = page.split('<main ', 1)[1]
                assert 'href="/mods/log2json/modules.html"' in content, (path, 'missing content module link')
            for path in ['/index.html', '/assets/js/jquery.min.js', '/mods/alerts/rules.html']:
                assert request(path)[0] == 302, path
            for path in ['/assets/js/jquery.min.js', '/assets/css/bootstrap.min.css', '/assets/js/bootstrap.bundle.min.js',
                         '/assets/css/console.css', '/assets/js/console.js', '/assets/js/endpoints.js', '/assets/js/actions.js',
                         '/assets/js/resources.js', '/assets/css/resources.css']:
                status, asset = request(path, reader)
                assert status == 200 and len(asset) > 1000, (path, status)
            for path in ['/package.json', '/node_modules/jquery/dist/jquery.min.js']:
                assert request(path, admin)[0] in (403, 404), path

            status, page = request('/index.html', token(['stats'], subject='<img src=x onerror=alert(1)>'))
            assert status == 200 and '<img src=x' not in page and '&lt;img' in page
            # Check every rendered inline script, including controls emitted for each scope set.
            for page_file in (ROOT/'ul3_web/var/www/ulogeventaudit3/webroot/mods').glob('*/*.html'):
                path = '/'+str(page_file.relative_to(ROOT/'ul3_web/var/www/ulogeventaudit3/webroot'))
                for jwt in (admin, reader):
                    status, page = request(path, jwt)
                    if status == 403:
                        assert page_file.stem in ('rule-add', 'action-add', 'input-add') and jwt == reader
                        continue
                    assert status == 200 and '{{' not in page, (path, status)
                    scripts = re.findall(r'<script>(.*?)</script>', page, re.S)
                    if shutil.which('node'):
                        subprocess.run(['node', '--check'], input='\n'.join(scripts), text=True,
                                       capture_output=True, check=True)

            def probe_rpc_psk(identity, key, *, accepted=False, cipher='DHE-PSK-AES256-GCM-SHA384', protocol='-tls1_2'):
                """Use an independent OpenSSL client to verify RPC handshake authentication."""
                command = ['openssl', 's_client', '-connect', f'localhost:{rpc_port}', protocol,
                           '-cipher', cipher, '-brief', '-no_ign_eof']
                if identity is not None:
                    # libMantids30 treats configured PSKs as literal text; OpenSSL expects key bytes in hex.
                    command += ['-psk_identity', identity, '-psk', key.encode().hex()]
                result = subprocess.run(command, input='', text=True, capture_output=True, timeout=10)
                diagnostic = result.stdout + result.stderr
                if accepted:
                    assert result.returncode == 0 and 'CONNECTION ESTABLISHED' in diagnostic, diagnostic
                    assert 'TLSv1.2' in diagnostic and cipher in diagnostic, diagnostic
                else:
                    assert result.returncode != 0 and 'CONNECTION ESTABLISHED' not in diagnostic, diagnostic

            # Wrong keys, unknown identities and certificate/plain-PSK fallback must fail during TLS.
            probe_rpc_psk('ALERTS', LOG2JSON_PSK)
            probe_rpc_psk('LOG2JSON', ALERTS_PSK)
            probe_rpc_psk('UNKNOWN', ALERTS_PSK)
            probe_rpc_psk(None, '', cipher='ECDHE-RSA-AES256-GCM-SHA384')
            probe_rpc_psk('ALERTS', ALERTS_PSK, cipher='PSK-AES256-GCM-SHA384')
            probe_rpc_psk('ALERTS', ALERTS_PSK, protocol='-tls1_3')
            probe_rpc_psk('ALERTS', ALERTS_PSK, accepted=True)
            probe_rpc_psk('LOG2JSON', LOG2JSON_PSK, accepted=True)
            eventually(lambda: request('/api/v1/session', admin)[0] == 200, 'web remains available after rejected RPC handshakes')

            # Start actual alert and converter backends with empty temporary configurations.
            for name, service_file in [('ul3_alert', 'alerts.conf'), ('ul3_log2json', 'log2json.conf')]:
                directory = tmp
                source = ROOT/'etc/ulogeventaudit3/services'/service_file
                (directory/'services'/service_file).write_text(source.read_text())
                (directory/'services'/service_file).chmod(0o600)
                if name == 'ul3_alert':
                    write_collection(directory/'managed/alert-inputs.d', [{'Description':'test input', 'ListenAddr':'127.0.0.1', 'ListenPort':alert_port, 'id':'test-input'}])
                else:
                    write_collection(directory/'managed/syslog-inputs.d', [{
                        'id': 'syslog-test', 'Description': 'Test syslog input',
                        'ListenAddr': '127.0.0.1', 'ListenPort': input_port}])
                    write_collection(directory/'managed/outputs.d', [{
                        'id': 'alerts-test', 'Description': 'Test alert output',
                        'Host': '127.0.0.1', 'Port': alert_port, 'TransmissionMode': 0}])
                launch(name, directory)
            eventually(lambda: rpc('ALERTS', 'stats.SystemStats', jwt=reader)[0] == 200, 'alert backend DHE-PSK / FastRPC1')
            eventually(lambda: rpc('LOG2JSON', 'stats.Inputs', jwt=reader)[0] == 200, 'converter DHE-PSK / FastRPC1')
            for collection in ['rules.d', 'actions.d', 'syslog_modules.d']:
                assert (tmp/'managed'/collection).is_dir(), 'Service startup must create missing collections: '+collection
            # The endpoint chooses the namespace even when the body supplies another scope.
            assert request('/api/v1/remote.stats', reader, 'POST',
                           {'target': 'ALERTS', 'method': 'ReloadApp', 'scope': 'control'})[0] == 502
            # Every process owns its histories and exposes them through its own FastRPC handler.
            for resolution, interval in [('3s', 3), ('1m', 60), ('60m', 3600)]:
                pids = set()
                for target in ['WEB', 'ALERTS', 'LOG2JSON']:
                    status, body = rpc(target, 'stats.ResourceMonitor', reader, {'resolution': resolution})
                    history = json.loads(body)
                    assert status == 200, (status, body)
                    assert history['component'] == target.lower(), body
                    assert history['capacity'] == 2 and history['intervalSeconds'] == interval, body
                    assert 1 <= len(history['samples']) <= 2, body
                    assert history['latest'] == history['samples'][-1], body
                    latest = history['latest']
                    assert latest['residentMemoryBytes'] > 0 and latest['threadCount'] > 0, body
                    assert 'systemMemory' in latest and 'processIO' in latest and 'handleCount' in latest, body
                    pids.add(latest['processId'])
                    if resolution != '3s':
                        assert latest['processCpuPercent'] is None and latest['processIO']['readBytesPerSecond'] is None, body
                assert len(pids) == 3, 'ResourceMonitor sampled the web process on behalf of a backend'

            def resource_rates_ready():
                """Wait for interval deltas from all three independent sensor threads."""
                for target in ['WEB', 'ALERTS', 'LOG2JSON']:
                    status, body = rpc(target, 'stats.ResourceMonitor', reader, {'resolution': '3s'})
                    history = json.loads(body)
                    if status != 200 or history['latest']['processCpuPercent'] is None or history['latest']['processIO']['readBytesPerSecond'] is None:
                        return False
                return True

            eventually(resource_rates_ready, 'resource CPU and I/O baselines for all three processes')

            def check_resource_poll(target):
                """Regress resource replies stalled by an accidentally tiny TCP receive window."""
                started = time.monotonic()
                status, body = rpc(target, 'stats.ResourceMonitor', reader, {'resolution': '3s'})
                elapsed = time.monotonic() - started
                assert status == 200, (target, status, body)
                assert elapsed < 2, (target, 'Resource poll stalled', elapsed)
                assert json.loads(body)['component'] == target.lower(), (target, body)

            # Several dashboards share each backend connection and must receive their own replies.
            with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
                list(pool.map(check_resource_poll, ['WEB', 'ALERTS', 'LOG2JSON'] * 12))
            original_converter_pid = json.loads(rpc('LOG2JSON', 'stats.ResourceMonitor', reader, {'resolution': '1m'})[1])['latest']['processId']
            # RPC payloads and results must survive JSON and FastRPC1.
            for target, method, member in [('ALERTS', 'stats.ReadRunningRules', None),
                                           ('ALERTS', 'stats.ReadRunningActions', None),
                                           ('LOG2JSON', 'stats.EventsPerHost', 'hosts'),
                                           ('LOG2JSON', 'stats.Inputs', 'inputs'),
                                           ('LOG2JSON', 'stats.Outputs', 'outputs')]:
                status, body = rpc(target, method, reader)
                result = json.loads(body)
                assert status == 200 and isinstance(result if member is None else result[member], list), (method, body)
            # Endpoint edits validate and persist without changing running workers.
            for kind, port_key, stats_key in [('inputs', 'ListenPort', 'inputs'), ('outputs', 'Port', 'outputs')]:
                config_method = 'InputsFileConfig' if kind == 'inputs' else 'OutputsFileConfig'
                status, body = rpc('LOG2JSON', 'stats.Read'+config_method, reader)
                original = json.loads(body)[kind]
                assert status == 200 and not json.loads(body)['modified'], body
                changed = [dict(original[0], Description='Updated λ "endpoint"')]
                changed[0][port_key] = free_port()
                assert rpc('LOG2JSON', 'control.Write'+config_method, reader, {kind: changed}, 'test-csrf-id')[0] == 401
                assert rpc('LOG2JSON', 'control.Write'+config_method, admin, {kind: changed})[0] == 403
                status, body = rpc('LOG2JSON', 'control.Write'+config_method, admin, {kind: changed}, 'test-csrf-id')
                result = json.loads(body)
                assert status == 200 and result['ok'] and result['modified'] and result['restartRequired'], body
                assert result[kind] == changed
                file = tmp/'managed'/('syslog-inputs.d' if kind == 'inputs' else kind+'.d')
                assert read_collection(file) == changed
                other = 'outputs' if kind == 'inputs' else 'inputs'
                assert json.loads(rpc('LOG2JSON', 'stats.Read'+('InputsFileConfig' if other == 'inputs' else 'OutputsFileConfig'), reader)[1])['restartRequired']
                for invalid in [None, {}, [42], [dict(changed[0], **{port_key: 65536})],
                                [dict(changed[0], **{port_key: True})], changed+changed]:
                    before = read_collection(file)
                    status, body = rpc('LOG2JSON', 'control.Write'+config_method, admin, {kind: invalid}, 'test-csrf-id')
                    assert status == 200 and not json.loads(body)['ok'], (status, body)
                    assert read_collection(file) == before
                running = json.loads(rpc('LOG2JSON', 'stats.'+kind.title(), reader)[1])[stats_key]
                if kind == 'inputs':
                    assert running[0]['description'] == original[0]['Description']
                else:
                    assert running[0]['id'].endswith(':'+str(original[0]['Port']))
                # Full-array writes also add and remove endpoints, including the last one.
                second = dict(changed[0], id='second', **{port_key: free_port()})
                for definitions in [changed+[second], changed, [], original]:
                    status, body = rpc('LOG2JSON', 'control.Write'+config_method, admin, {kind: definitions}, 'test-csrf-id')
                    assert status == 200 and json.loads(body)['ok'], body
                    assert read_collection(file) == definitions
                assert not json.loads(body)['modified'] and not json.loads(body)['restartRequired'], body
            assert rpc('LOG2JSON', 'control.ReloadApp', jwt=reader, data={}, csrf='test-csrf-id')[0] == 401
            assert rpc('LOG2JSON', 'control.ReloadApp', jwt=admin, data={})[0] == 403
            # Input configuration writes preserve Unicode, escapes, numbers and booleans.
            new_input = {'Description': 'test \u03bb "quoted"\ninput', 'ListenAddr': '127.0.0.1',
                         'ListenPort': 12345, 'enabled': False}
            status, body = rpc('ALERTS', 'control.AddInputToFileConfig', jwt=admin, data=new_input, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'stats.ReadInputsFileConfig', jwt=reader)
            added_input = json.loads(body)['inputs'][0]
            assert all(added_input[key] == value for key, value in new_input.items()), body
            status, body = rpc('ALERTS', 'control.RemInputFromFileConfig', jwt=admin, data={'id': added_input['id']}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            assert len(read_collection(tmp/'managed/alert-inputs.d')) == 1
            input_file = tmp/'managed/alert-inputs.d'
            original_inputs = read_collection(input_file)
            status, body = rpc('ALERTS', 'control.RemInputFromFileConfig', jwt=admin, data={'id': 'test-input'}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            assert read_collection(input_file) == []
            for invalid_document in ['null', '[{}]', '{', '[] trailing']:
                invalid_file = input_file/'invalid.json'
                invalid_file.write_text(invalid_document)
                status, body = rpc('ALERTS', 'control.AddInputToFileConfig', jwt=admin, data=new_input, csrf='test-csrf-id')
                assert status == 200 and json.loads(body) is False, (status, body)
                assert invalid_file.read_text() == invalid_document
            invalid_file.unlink()
            write_collection(input_file, original_inputs)
            for resource in ['actions', 'rules']:
                status, body = rpc('ALERTS', 'control.SaveRunning'+resource.title(), admin, {}, 'test-csrf-id')
                assert status == 200 and json.loads(body) is True, (status, body)
                config_file = tmp/'managed'/(resource+'.d')
                assert read_collection(config_file) == []
                status, body = rpc('ALERTS', 'control.Write'+resource.title()+'FileConfig', admin, {}, 'test-csrf-id')
                assert status == 200 and json.loads(body) is False, (status, body)
                assert read_collection(config_file) == []
            assert rpc('ALERTS', 'stats.ReadRunningRule', jwt=admin, data={'id': 0})[0] == 200
            action = {'name': 'test-action', 'description': 'test', 'path': '/bin/true', 'args': ['/bin/true']}
            status, body = rpc('ALERTS', 'control.AddAction', jwt=admin, data=action, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'stats.ReadRunningAction', jwt=admin, data={'name': 'test-action'})
            assert status == 200 and json.loads(body)['name'] == 'test-action', (status, body)
            assert rpc('ALERTS', 'control.RemoveAction', jwt=admin, data={'name': 'test-action'}, csrf='test-csrf-id')[0] == 200
            # Tokens are write-only across every read API, including saved-file reads.
            telegram = {'name': 'telegram-secret', 'type': 'telegram', 'botToken': '123:test_secret',
                        'chatId': '@security', 'messageTemplate': '{{#print_json[$]!}}'}
            status, body = rpc('ALERTS', 'control.AddAction', jwt=admin, data=telegram, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'stats.ReadRunningAction', jwt=reader, data={'name': telegram['name']})
            public_action = json.loads(body)
            assert status == 200 and public_action['hasBotToken'] and 'botToken' not in public_action, body
            public_action['description'] = 'Edited without retrieving the token'
            status, body = rpc('ALERTS', 'control.EditAction', jwt=admin, data=public_action, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'control.SaveRunningActions', jwt=admin, data={}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            action_file = tmp/'managed/actions.d'
            assert read_collection(action_file)[0]['botToken'] == telegram['botToken']
            assert all(file.stat().st_mode & 0o777 == 0o600 for file in action_file.glob('*.json'))
            for method in ['stats.ReadRunningActions', 'stats.ReadActionsFileConfig']:
                status, body = rpc('ALERTS', method, reader)
                assert status == 200 and 'test_secret' not in body and 'botToken' not in body, (status, body)
            status, body = rpc('ALERTS', 'control.RulesActions', jwt=admin, data={}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'control.RemoveAction', jwt=admin, data={'name': telegram['name']}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            marker = tmp/'rule-executed'
            capture = 'import json,sys; from pathlib import Path; Path(sys.argv[1] + ".stdin").write_text(sys.stdin.read()); Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))'
            action = {'name': 'pipeline-action', 'path': sys.executable,
                      'args': [sys.executable, '-c', capture, str(marker),
                               '%-.INFO.id%', '%-.CWD[0].cwd%', '%+.CWD[0].cwd%',
                               '%$.CWD[0]%', '%-.missing[0]%', '%#rule.name%', '%-.EXECVE[0].argv%',
                               '%%/%#rule.name%/%#rule.name%/%N%/tail%', '%-.CWD[0].literal%']}
            status, body = rpc('ALERTS', 'control.AddAction', jwt=admin, data=action, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            rule = {'name': 'pipeline-rule', 'action': 'EXEC', 'actionId': 'pipeline-action',
                    'filter': 'IS_EQUAL($.CWD[0].cwd,"/tmp")'}
            status, body = rpc('ALERTS', 'control.AddRule', jwt=admin, data={'pos': 0, 'rule': rule}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            # Replacements and reordering must retain ownership and the configured values.
            action['description'] = 'updated pipeline action'
            status, body = rpc('ALERTS', 'control.EditAction', jwt=admin, data=action, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'control.EditRule', jwt=admin, data={'pos': 0, 'rule': rule}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            spare_rule = dict(rule, name='spare-rule')
            status, body = rpc('ALERTS', 'control.AddRule', jwt=admin, data={'pos': 1, 'rule': spare_rule}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            for direction, position in [('up', 1), ('down', 0)]:
                status, body = rpc('ALERTS', 'control.Rule'+direction.title(), admin, {'pos': position}, 'test-csrf-id')
                assert status == 200 and json.loads(body) is True, (status, body)
            status, body = rpc('ALERTS', 'stats.ReadRunningRule', jwt=reader, data={'id': 0})
            assert status == 200 and json.loads(body)['name'] == rule['name'], (status, body)
            status, body = rpc('ALERTS', 'control.RemoveRule', jwt=admin, data={'pos': 1}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            # Invalid numeric positions must never wrap or truncate to rule zero.
            for invalid_id in [-1, 0.5, 1 << 32, '0', None]:
                status, body = rpc('ALERTS', 'stats.ReadRunningRule', jwt=reader, data={'id': invalid_id})
                assert status == 200 and json.loads(body) is None, (status, body)
                status, body = rpc('ALERTS', 'control.RemoveRule', jwt=admin, data={'pos': invalid_id}, csrf='test-csrf-id')
                assert status == 200 and json.loads(body) is False, (status, body)
            with socket.create_connection(('127.0.0.1', input_port), timeout=5) as incoming:
                event_id = (1 << 64) - 1
                stamp = f'{int(time.time())}.123:{event_id}'
                lines = [f'node=integration type=CWD msg=audit({stamp}): cwd="/tmp" literal="%N%"',
                         f'<14>Jun 22 12:19:47 relay audispd: node=integration type=EXECVE msg=audit({stamp}): argc=2 a0[0]=6563',
                         f'Jun 22 12:19:47 relay audisp-syslog[673]: node=integration type=EXECVE msg=audit({stamp}): a0[1]=686F a1="hello"']
                incoming.sendall(('\n'.join(lines)+'\n').encode())
            eventually(marker.exists, 'audit input -> reconstructed JSON -> TCP output -> expression -> action')
            captured = json.loads(marker.read_text())
            stdin_event = json.loads(Path(str(marker) + '.stdin').read_text())
            assert stdin_event['INFO']['id'] == event_id and stdin_event['CWD'][0]['cwd'] == '/tmp', stdin_event
            assert captured[0] == str(event_id), captured
            assert json.loads(captured[1]) == '/tmp', captured
            assert json.loads(captured[2]) == '/TMP', captured
            assert json.loads(captured[3]) == {'cwd': '/tmp', 'literal': '%N%'} and captured[3].endswith('\n'), captured
            assert captured[4:6] == ['null', 'pipeline-rule'], captured
            assert json.loads(captured[6]) == ['echo', 'hello'], captured
            assert captured[7] == '%/pipeline-rule/pipeline-rule/\n/tail%', captured
            assert json.loads(captured[8]) == '%N%', captured
            # GUI module configuration must survive REST/RPC and drive the same output pipeline.
            modules = [{'name': 'syslog-pipeline', 'loggerRegex': '^sshd$',
                        'messageRegex': r'^path=(\S+) id=(\d+) command=(.*)$',
                        'jsonTemplate': '{"INFO":{"id":(unsigned)<$2>},"CWD":[{"cwd":(string)<$1>,"literal":"syslog"}],"EXECVE":[{"argv":[(string)<$3>]}]}'}]
            module_payload = {'modules': modules}
            assert rpc('LOG2JSON', 'control.SyslogModules', jwt=reader, data=module_payload, csrf='test-csrf-id')[0] == 401
            assert rpc('LOG2JSON', 'control.SyslogModules', jwt=admin, data=module_payload)[0] == 403
            status, body = rpc('LOG2JSON', 'control.SyslogModules', jwt=admin, data=module_payload, csrf='test-csrf-id')
            assert status == 200 and json.loads(body)['ok'], (status, body)
            module_file = tmp/'managed/syslog_modules.d'
            assert read_collection(module_file) == modules
            status, body = rpc('LOG2JSON', 'stats.SyslogModules', jwt=reader)
            assert status == 200 and json.loads(body)['modules'] == modules, (status, body)
            invalid_modules = [dict(modules[0], messageRegex='(')]
            status, body = rpc('LOG2JSON', 'control.SyslogModules', jwt=admin, data={'modules': invalid_modules}, csrf='test-csrf-id')
            assert status == 200 and not json.loads(body)['ok'], (status, body)
            assert read_collection(module_file) == modules
            for serial, prefix in [(73, '<14>Jun 22 12:19:47 relay sshd[42]: '),
                                   (74, '<14>1 2026-11-26T12:19:47Z relay sshd 42 auth [meta x="y"] ')]:
                marker.unlink()
                with socket.create_connection(('127.0.0.1', input_port), timeout=5) as incoming:
                    incoming.sendall((prefix + f'path=/tmp id={serial} command=hello "λ"\n').encode())
                eventually(marker.exists, 'syslog -> regex template -> shared queue -> TCP output -> action')
                captured = json.loads(marker.read_text())
                assert captured[0] == str(serial) and json.loads(captured[1]) == '/tmp', captured
                assert json.loads(captured[6]) == ['hello "λ"'] and json.loads(captured[8]) == 'syslog', captured
            status, body = rpc('LOG2JSON', 'control.SyslogModules', jwt=admin, data={'modules': []}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body)['ok'] and read_collection(module_file) == [], (status, body)
            for resource in ['actions', 'rules']:
                status, body = rpc('ALERTS', 'control.SaveRunning'+resource.title(), admin, {}, 'test-csrf-id')
                assert status == 200 and json.loads(body) is True, (status, body)
                assert read_collection(tmp/'managed'/(resource+'.d'))
            # Emulate systemd after the authorized restart and verify saved endpoints become active.
            restarted_port = free_port()
            for kind in ['inputs', 'outputs']:
                config_method = 'InputsFileConfig' if kind == 'inputs' else 'OutputsFileConfig'
                definitions = json.loads(rpc('LOG2JSON', 'stats.Read'+config_method, reader)[1])[kind]
                definitions[0]['Description'] = 'Applied after restart'
                if kind == 'inputs':
                    definitions[0]['ListenPort'] = restarted_port
                status, body = rpc('LOG2JSON', 'control.Write'+config_method, admin, {kind: definitions}, 'test-csrf-id')
                assert status == 200 and json.loads(body)['restartRequired'], body
            rpc('LOG2JSON', 'control.SyslogModules', jwt=admin, data=module_payload, csrf='test-csrf-id')
            converter = processes[-1]
            status, body = rpc('LOG2JSON', 'control.ReloadApp', jwt=admin, data={}, csrf='test-csrf-id')
            assert status == 200 and json.loads(body) is True, (status, body)
            assert converter.wait(timeout=8) == 0
            processes.remove(converter)
            eventually(lambda: rpc('LOG2JSON', 'stats.ResourceMonitor', reader, {'resolution': '3s'})[0] == 503,
                       'resource RPC reports converter disconnect')
            assert rpc('WEB', 'stats.ResourceMonitor', reader, {'resolution': '3s'})[0] == 200
            assert rpc('ALERTS', 'stats.ResourceMonitor', reader, {'resolution': '3s'})[0] == 200
            launch('ul3_log2json', tmp)
            eventually(lambda: rpc('LOG2JSON', 'stats.ReadInputsFileConfig', jwt=reader)[0] == 200,
                       'converter reconnect after restart')
            status, body = rpc('LOG2JSON', 'stats.ResourceMonitor', reader, {'resolution': '1m'})
            restarted_resources = json.loads(body)
            assert status == 200 and len(restarted_resources['samples']) == 1
            assert restarted_resources['latest']['processId'] != original_converter_pid
            assert restarted_resources['latest']['processCpuPercent'] is None
            for kind in ['inputs', 'outputs']:
                result = json.loads(rpc('LOG2JSON', 'stats.Read'+kind.title()+'FileConfig', reader)[1])
                assert not result['modified'] and not result['restartRequired'], result
                assert result[kind][0]['Description'] == 'Applied after restart'
            marker.unlink()
            with socket.create_connection(('127.0.0.1', restarted_port), timeout=5) as incoming:
                incoming.sendall(b'<14>Jun 22 12:19:47 relay sshd: path=/tmp id=91 command=restarted\n')
            eventually(marker.exists, 'saved endpoint configuration -> restart -> input -> output -> action')
            assert json.loads(marker.read_text())[0] == '91'
            assert {'getApplicationJWTConfig', 'getApplicationJWTValidationKey',
                    'updateAccessControlContext', 'updateApplicationBranding'} <= {name for name, _ in AppSync.requests}
            print('PASS: embedded login proxy routing and cookie paths, JWT, scopes, CSRF, resources, APISync, startup branding uploads and failure handling, DHE-PSK authentication, both FastRPC1 backends, scoped POST gateways, RPC payloads, persisted endpoint edits, service restart, audit-to-action and configurable syslog-to-action pipelines')
        except Exception:
            for log in logfiles:
                log.flush()
                print('\n--- '+log.name+' ---\n'+Path(log.name).read_text()[-9000:])
            raise
        finally:
            for proc in reversed(processes):
                proc.terminate()
            for proc in processes:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for log in logfiles:
                log.close()
            server.shutdown()


if __name__ == '__main__':
    main()
