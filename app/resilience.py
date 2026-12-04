"""Optional resilient entry point: python resilience.py (Docker restart: always)."""
import os
import threading
import urllib.request

from service import Service


def retry_delay(failures, interval):
    return min(interval, 60 * 2 ** min(max(failures - 1, 0), 3), 300) if failures else interval


class ResilientService(Service):
    def loop(self):
        failures = 0
        while not self.stopping.is_set():
            self.wake.clear()
            try:
                self.refresh()
                failed = any(c.get('error') for c in self.status()['catalogs'])
                failures = min(failures + 1, 4) if failed else 0
                interval = self.config()['refreshMinutes'] * 60
            except Exception:
                # Do not log configuration or credentials. Keep retrying after transient failures.
                print('Recupero automatico: aggiornamento non riuscito.', flush=True)
                failures = min(failures + 1, 4)
                interval = 300
            self.wake.wait(retry_delay(failures, interval))

    def watchdog(self, worker):
        failures = 0
        if self.stopping.wait(90):
            return
        while not self.stopping.is_set():
            try:
                port = int(os.environ.get('PORT', '7000'))
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=5) as response:
                    healthy = response.status == 200 and worker.is_alive()
            except Exception:
                healthy = False
            failures = 0 if healthy else failures + 1
            if failures >= 3:
                print('Recupero automatico: servizio non responsivo, riavvio richiesto.', flush=True)
                os._exit(1)  # Docker restarts the process; no dependence on Internet availability.
            if self.stopping.wait(30):
                return

    def start(self):
        worker = super().start()
        threading.Thread(target=self.watchdog, args=(worker,), daemon=True).start()
        return worker


if __name__ == '__main__':
    import server
    server.Service = ResilientService
    server.main()
