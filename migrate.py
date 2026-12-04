"""Copy cataloghiext and ext-search settings into a NEW AIOniknitro data directory."""
import argparse
import base64
import copy
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / 'app'))
from core import Store
from integrations import Integrations, DEFAULTS
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def import_ext_settings(data, secret):
    settings = copy.deepcopy(DEFAULTS)
    settings['stream'].update(data.get('settings', {}))
    # ext-search ignored sorting/availability during P2P retrieval. Preserve its
    # effective behavior rather than converting a previously inert option into an empty list.
    if not settings['stream'].get('sorting'):
        settings['stream']['sorting'] = ['language', 'seeders', 'size']
    settings['stream']['availability'] = 'show-all'
    encrypted = data.get('allDebrid')
    if encrypted:
        if not secret:
            raise ValueError('Serve il precedente APP_SECRET per decifrare AllDebrid.')
        key = hashlib.scrypt(secret.encode(), salt=b'italia-streams:v1', n=16384, r=8, p=1, dklen=32)
        settings['allDebridKey'] = AESGCM(key).decrypt(base64.b64decode(encrypted['iv']), base64.b64decode(encrypted['value']) + base64.b64decode(encrypted['tag']), None).decode()
    return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog-db', type=Path, help='Database cataloghiext da copiare, senza modificarlo')
    parser.add_argument('--ext-settings', type=Path, help='settings.json di ext-search')
    parser.add_argument('--secret-file', type=Path, help='File contenente solo il precedente APP_SECRET; non passarlo nella riga di comando')
    parser.add_argument('--destination', required=True, type=Path)
    args = parser.parse_args()
    target = args.destination.resolve()
    if target.exists() and any(target.iterdir()):
        raise SystemExit('La destinazione deve essere nuova o vuota: nessun dato è stato sovrascritto.')
    settings = None
    if args.ext_settings:
        secret = args.secret_file.read_text().strip() if args.secret_file else os.environ.get('APP_SECRET', '')
        settings = import_ext_settings(json.loads(args.ext_settings.read_text()), secret)
    if args.catalog_db and not args.catalog_db.is_file():
        raise SystemExit('Database sorgente non trovato.')
    os.umask(0o077)
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = target / 'catalog.sqlite'
    if args.catalog_db:
        with sqlite3.connect(args.catalog_db.resolve().as_uri() + '?mode=ro', uri=True) as source, sqlite3.connect(database) as dest:
            source.backup(dest)
    store = Store(database)
    try:
        if settings is not None:
            Integrations(store, target).save(settings)
            store.put('migration:ext-search-preferences', json.loads(args.ext_settings.read_text()).get('settings', {}))
        # A new public URL is chosen explicitly; never retain an old tunnel by accident.
        config = store.get('config')
        if config:
            config['publicUrl'] = ''
            store.put('config', config)
    finally:
        store.close()
    print('Migrazione completata nella nuova directory. Sorgenti originali conservate.')


if __name__ == '__main__':
    main()
