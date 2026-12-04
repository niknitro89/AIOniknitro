"""Create a local administrator password without overwriting an existing .env."""
import os
import secrets
import json
import subprocess
import sys
import shlex
from pathlib import Path

path = Path(__file__).parent / '.env'
network = ''
zima = '--zima' in sys.argv
if zima:
    command = ['docker', 'inspect', 'extto-flaresolverr']
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError:
        result = subprocess.run(['sudo', *command], stdout=subprocess.PIPE, text=True, check=True)
    networks = json.loads(result.stdout)[0]['NetworkSettings']['Networks']
    candidates = [name for name in networks if name not in ('host', 'bridge', 'none')]
    if not candidates:
        raise SystemExit('Il container extto-flaresolverr non è su una rete Docker condivisibile.')
    network = candidates[0]
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    raise SystemExit('.env esiste già: non è stato modificato.')
except PermissionError:
    raise SystemExit('Permessi insufficienti per creare .env. Esegui: sudo python3 setup.py' + (' --zima' if zima else ''))
with os.fdopen(fd, 'w', encoding='utf-8') as output:
    output.write('ADMIN_PASSWORD=' + secrets.token_urlsafe(24) + '\nADDON_PORT=7020\nTMDB_API_KEY=\nSOURCE=ext\n')
    output.write('SOLVER_URL=http://' + ('extto-flaresolverr' if zima else 'flaresolverr') + ':8191/v1\n')
    output.write('TORZNAB_URL=\nEXT_NETWORK=' + network + '\n')
print('Creato .env. La password del pannello è nel campo ADMIN_PASSWORD.')
docker_config = shlex.quote(str(path.resolve().parent / '.docker'))
print('Prepara la configurazione Docker: sudo mkdir -p -m 700 ' + docker_config)
print('Ora avvia: sudo env DOCKER_CONFIG=' + docker_config + ' docker compose ' + ('-f compose.yaml -f compose.zima.yaml ' if zima else '--profile direct ') + 'up -d --build')
