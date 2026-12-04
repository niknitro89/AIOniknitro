import os
import re
from pathlib import Path

from core import validate_config
from integrations import Integrations, validate
from providers import ProviderError
from resilience import ResilientService
from search import Search


class UnifiedService(ResilientService):
    def __init__(self, store):
        super().__init__(store)
        self.integrations = Integrations(store, os.environ.get('DATA_DIR', '/data'))
        self.search = Search(self, self.integrations)

    def public_config(self):
        config = super().public_config()
        config['integrations'] = self.integrations.public()
        return config

    def save(self, data):
        validate_config(data, self.config())
        incoming = data.get('integrations', self.integrations.public())
        settings = validate(incoming, self.integrations.config())
        for cat in data.get('catalogs', []):
            source_id = cat.get('sourceId', '')
            if source_id:
                parts = source_id.split(':')
                source = next((s for s in settings['sources'] if s['id'] == parts[0] and s['enabled']), None)
                if not source or (source['kind'] == 'prowlarr' and (len(parts) != 2 or not parts[1].isdigit())):
                    raise ValueError('Scegli una sorgente attiva per ogni catalogo.')
        with self.lock:
            self.integrations.save(incoming)
            super().save(data)
            with self.search.lock:
                self.search.cache.clear()

    def catalog_config(self, config, catalog):
        source_id = catalog.get('sourceId', '')
        if not source_id:
            return config
        parts = source_id.split(':')
        source = next((s for s in self.integrations.config()['sources'] if s['id'] == parts[0]), None)
        if not source or not source['enabled']:
            raise ProviderError('Sorgente del catalogo disabilitata o rimossa.')
        url = source['url'] + (f'/{parts[1]}/api' if source['kind'] == 'prowlarr' else '')
        return {**config, 'source': 'torznab', 'torznabUrl': url, 'torznabKey': source['apiKey']}

    def manifest(self):
        manifest = super().manifest()
        manifest.update(id='io.aioniknitro.' + self.store.get('addonToken')[:8], name='AIOniknitro', version='1.0.0',
                        description='Cataloghi e ricerca release da EXT e indexer personali.',
                        resources=['catalog', {'name': 'stream', 'types': ['movie', 'series']}])
        manifest.pop('idPrefixes', None)
        return manifest


def main():
    import server
    server.Service = UnifiedService
    server.main()


if __name__ == '__main__':
    main()
