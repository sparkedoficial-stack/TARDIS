import subprocess
import re
import json
from pathlib import Path
import socket
import ssl
import hashlib
import ast
import os
import stat
import ipaddress
import urllib

FTL_CYBER_CAPABILITY = True

TOOL_METADATA = {
    'name': 'cyber_ssh_hardening_auditor',
    'domain': 'custom_defense',
    'description': 'Audita /etc/ssh/sshd_config y permisos de ~/.ssh y ~/.ssh/authorized_keys.',
    'mitre_tags': ['T1112', 'T1568'],
    'parameters': {
        'type': 'object',
        'properties': {},
        'required': []
    }
}

def run(args: dict | None = None) -> dict:
    if args is None:
        args = {}

    score = 100
    hallazgos = []

    ssh_config_path = Path('/etc/ssh/sshd_config')
    if ssh_config_path.exists() and ssh_config_path.is_file():
        try:
            output = subprocess.check_output(['sudo', 'cat', ssh_config_path]).decode('utf-8')
            lines = output.split('\n')

            permit_root_login = False
            password_authentication = False
            pubkey_authentication = False

            for line in lines:
                if re.search(r'PermitRootLogin\s+yes', line):
                    permit_root_login = True
                elif re.search(r'PasswordAuthentication\s+yes', line):
                    password_authentication = True
                elif re.search(r'PubkeyAuthentication\s+yes', line):
                    pubkey_authentication = True

            if permit_root_login:
                score -= 10
                hallazgos.append('PermitRootLogin está habilitado.')
            if password_authentication:
                score -= 20
                hallazgos.append('PasswordAuthentication está habilitado.')

        except subprocess.CalledProcessError as e:
            print(f'Error leyendo /etc/ssh/sshd_config: {e}')

    ssh_dir = Path('~').expanduser() / '.ssh'
    if ssh_dir.exists():
        try:
            authorized_keys_path = ssh_dir / 'authorized_keys'
            if authorized_keys_path.exists():
                stat_info = authorized_keys_path.stat()
                if stat.S_IMODE(stat_info.st_mode) != 0o600:
                    score -= 10
                    hallazgos.append('El archivo ~/.ssh/authorized_keys no tiene permisos 0600.')

        except Exception as e:
            print(f'Error verificando permisos de ~/.ssh: {e}')

    return {
        'ok': True,
        'result': {'score': score, 'hallazgos': hallazgos},
        'details': f'El auditor ha encontrado {len(hallazgos)} hallazgos.'
    }

if __name__ == '__main__':
    print(json.dumps(run({}), indent=2, ensure_ascii=False))
