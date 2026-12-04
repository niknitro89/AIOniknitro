import hmac
import json
import os
import re
import signal
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from core import Store
from service import Service
from providers import ProviderError

STATIC = Path(__file__).parent / 'static'


def make_handler(service, password):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(20)

        def log_message(self, *args):
            # Request paths contain the private install token: never log them.
            pass

        def send(self, data, status=200, mime='application/json', public=False):
            body = json.dumps(data, ensure_ascii=False).encode() if mime == 'application/json' else data
            self.send_response(status)
            self.send_header('Content-Type', mime if mime.startswith('font/') else mime + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            if public:
                self.send_header('Access-Control-Allow-Origin', '*')
                self.send_header('Access-Control-Allow-Methods', 'GET, OPTIONS')
            else:
                self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' https://image.tmdb.org; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            return hmac.compare_digest(self.headers.get('Authorization', '').encode(), ('Bearer ' + password).encode())

        def do_OPTIONS(self):
            self.send({}, public=self.path.startswith('/addon/'))

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/health':
                return self.send({'ok': True})
            if path in ('/', '/configure') or re.fullmatch(r'/addon/[^/]+/configure', path):
                return self.send((STATIC / 'index.html').read_bytes(), mime='text/html')
            assets = {'/icon.svg': 'image/svg+xml', '/app.js': 'application/javascript', '/clipboard.js': 'application/javascript',
                      '/integrations.js': 'application/javascript', '/style.css': 'text/css', '/display.woff2': 'font/woff2'}
            if path in assets:
                return self.send((STATIC / path[1:]).read_bytes(), mime=assets[path])
            if path.startswith('/api/'):
                if not self.authorized():
                    return self.send({'error': 'Password amministratore richiesta.'}, 401)
                if path == '/api/config':
                    config = service.public_config()
                    config['addonPath'] = '/addon/' + service.store.get('addonToken') + '/manifest.json'
                    return self.send(config)
                if path == '/api/status':
                    return self.send(service.status())
                match = re.fullmatch(r'/api/preview/([\w-]+)', path)
                if match:
                    result = service.preview(match[1])
                    return self.send(result if result is not None else {'error': 'Catalogo inesistente.'}, 200 if result is not None else 404)
            prefix = '/addon/' + service.store.get('addonToken')
            if path == prefix + '/manifest.json':
                return self.send(service.manifest(), public=True)
            stream_match = re.fullmatch(re.escape(prefix) + r'/stream/(movie|series)/([^/]+)\.json', path)
            if stream_match and hasattr(service, 'search'):
                return self.send(service.search.streams(stream_match[1], unquote(stream_match[2])), public=True)
            if path.startswith(prefix + '/catalog/'):
                match = re.fullmatch(re.escape(prefix) + r'/catalog/(movie|series)/([\w-]+)(?:/([^/]*))?\.json', path)
                if match:
                    extra = parse_qs(match[3] or '')
                    try:
                        skip = max(0, int(extra.get('skip', ['0'])[0]))
                    except ValueError:
                        return self.send({'error': 'skip non valido'}, 400, public=True)
                    result = service.catalog(match[1], match[2], skip, extra.get('search', [''])[0])
                    return self.send(result or {'metas': []}, 200 if result is not None else 404, public=True)
            self.send({'error': 'Risorsa non trovata.'}, 404)

        def do_POST(self):
            if not self.authorized():
                return self.send({'error': 'Password amministratore non valida.'}, 401)
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.send({'error': 'JSON richiesto.'}, 415)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length < 0 or length > 250000:
                    return self.send({'error': 'Richiesta troppo grande.'}, 413)
                data = json.loads(self.rfile.read(length) or b'{}')
                preview_match = re.fullmatch(r'/api/preview/([\w-]+)', self.path)
                if preview_match:
                    result = service.preview(preview_match[1], data)
                    return self.send(result if result is not None else {'error': 'Catalogo inesistente.'}, 200 if result is not None else 404)
                if self.path == '/api/search' and hasattr(service, 'search'):
                    return self.send(service.search.run(data.get('type', 'movie'), data.get('query', '')))
                if self.path == '/api/indexers' and hasattr(service, 'integrations'):
                    return self.send({'indexers': service.integrations.indexers(data.get('id', ''))})
                if self.path == '/api/addon/test' and hasattr(service, 'integrations'):
                    return self.send(service.integrations.discover(data.get('id', '')))
                if self.path == '/api/alldebrid/test' and hasattr(service, 'integrations'):
                    return self.send(service.integrations.test_debrid())
                if self.path == '/api/config':
                    service.save(data)
                    return self.send({'ok': True})
                if self.path == '/api/refresh':
                    service.wake.set()
                    return self.send({'ok': True, 'message': 'Aggiornamento richiesto.'}, 202)
            except (ValueError, TypeError, KeyError, ProviderError) as exc:
                return self.send({'error': str(exc) if isinstance(exc, (ValueError, ProviderError)) else 'Configurazione non valida.'}, 400)
            self.send({'error': 'Risorsa non trovata.'}, 404)
    return Handler


def main():
    password = os.environ.get('ADMIN_PASSWORD', '')
    if len(password) < 16:
        raise SystemExit('Imposta ADMIN_PASSWORD con almeno 16 caratteri nel file .env.')
    data_dir = Path(os.environ.get('DATA_DIR', '/data'))
    try:
        store = Store(data_dir / 'catalog.sqlite')
    except sqlite3.OperationalError as exc:
        raise SystemExit(
            f'Impossibile aprire il database in {data_dir}. '
            'Verifica che la directory esista e sia scrivibile dall’utente del container. '
            'Su ZimaOS, se /data è un bind mount, assegna la directory host a UID/GID 1000:1000.'
        ) from exc
    service = Service(store)
    server = ThreadingHTTPServer(('0.0.0.0', int(os.environ.get('PORT', '7000'))), make_handler(service, password))
    service.start()
    print('AIOniknitro pronto sulla porta ' + str(server.server_port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.stopping.set()
        service.wake.set()
        server.server_close()


if __name__ == '__main__':
    main()
