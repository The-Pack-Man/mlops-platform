"""Credential-free configuration checks; never start Compose or provision resources."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_COMMIT = '1234567890abcdef1234567890abcdef12345678'
DB_FIXTURE = 'a' * 64
GRAFANA_FIXTURE = 'b' * 64
ALLOWED_PORTS = {'serving': 8000, 'retraining': 8001, 'mlflow': 5000,
                 'grafana': 3000, 'prometheus': 9090}
DB_SERVICES = ('postgres', 'data_simulator', 'training', 'serving', 'retraining', 'monitoring')


def check_compose(command):
    env = dict(os.environ, MLOPS_POSTGRES_PASSWORD=DB_FIXTURE, MLOPS_GRAFANA_PASSWORD=GRAFANA_FIXTURE)
    # A zero-byte env file prevents a developer's existing .env from entering this check.
    with tempfile.NamedTemporaryFile() as empty:
        args = command + ['--env-file', empty.name, '-f', 'docker-compose.yml',
                          '-f', 'infra/compose.cloud.yml', 'config', '--format', 'json']
        config = json.loads(subprocess.check_output(args, cwd=ROOT, env=env, text=True))
    services = config['services']
    bindings = {}
    for service, definition in services.items():
        if definition.get('network_mode') == 'host':
            raise AssertionError(f'{service}: host networking is not permitted')
        ports = definition.get('ports', [])
        if ports:
            assert service in ALLOWED_PORTS, f'{service} should not publish ports'
            assert len(ports) == 1, f'{service} should publish exactly one port'
            port = ports[0]
            assert port.get('host_ip') == '127.0.0.1', f'{service}: non-loopback binding'
            assert int(port['published']) == ALLOWED_PORTS[service] == int(port['target']), service
            assert port.get('protocol', 'tcp') == 'tcp', service
            bindings[service] = int(port['published'])
    assert bindings == ALLOWED_PORTS, f'Unexpected published bindings: {bindings}'
    for name in DB_SERVICES:
        assert services[name]['environment']['POSTGRES_PASSWORD'] == DB_FIXTURE, name
    assert services['grafana']['environment']['GF_SECURITY_ADMIN_PASSWORD'] == GRAFANA_FIXTURE
    mlflow_command = services['mlflow']['command']
    assert mlflow_command[mlflow_command.index('--backend-store-uri') + 1] == f'postgresql+psycopg2://mlops:{DB_FIXTURE}@postgres:5432/mlops'
    print('Compose config: exactly five loopback TCP bindings, no public DB/Redis/cache ports, generated-secret overlay wired to all consumers.')


def check_bootstrap(terraform):
    # Evaluate the exact Terraform template using a provider-free temporary module.
    template = ROOT / 'infra/common/bootstrap.sh.tftpl'
    expression = f'jsonencode(templatefile({json.dumps(str(template))}, {{ repo_commit = "{FIXTURE_COMMIT}" }}))\n'
    with tempfile.TemporaryDirectory() as directory:
        rendered = subprocess.check_output([terraform, f'-chdir={directory}', 'console', '-no-color'],
                                           input=expression, text=True)
    script = json.loads(json.loads(rendered))
    assert script.startswith('#!/bin/bash\n') and f"COMMIT='{FIXTURE_COMMIT}'" in script
    assert '${repo_commit}' not in script
    subprocess.run(['bash', '-n'], input=script, text=True, check=True)
    print('Terraform template render and Bash syntax: passed (bootstrap not executed).')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--terraform', default='terraform')
    parser.add_argument('--compose-bin', help='Optional standalone Compose binary; default: docker compose')
    args = parser.parse_args()
    check_bootstrap(args.terraform)
    check_compose([args.compose_bin] if args.compose_bin else ['docker', 'compose'])


if __name__ == '__main__':
    main()
