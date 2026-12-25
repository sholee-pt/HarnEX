"""Exercise the installed Windows Auto relay against official Codex without a model turn."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys


async def model_picker(binary, relay_module):
    """Request the real app-server model catalog through the authenticated loopback relay."""
    from websockets.asyncio.client import connect
    relay = relay_module.Relay(binary, os.environ.copy())
    serve = relay_module.dependency()
    async with serve(relay.connect, '127.0.0.1', 0, max_size=relay_module.MAX_MESSAGE, compression=None) as server:
        port = server.sockets[0].getsockname()[1]
        headers = {'Authorization': 'Bearer ' + relay.token}
        async with connect(f'ws://127.0.0.1:{port}', additional_headers=headers, proxy=None,
                           max_size=relay_module.MAX_MESSAGE, compression=None) as client:
            async def request(identity, method, params):
                """Ignore intervening notifications and accept only a matching response."""
                await client.send(json.dumps({'id': identity, 'method': method, 'params': params}))
                while True:
                    message = json.loads(await client.recv())
                    if 'method' not in message and message.get('id') == identity:
                        if not isinstance(message.get('result'), dict):
                            raise ValueError('Official Codex rejected ' + method)
                        return message['result']
            await request(1, 'initialize', {'clientInfo': {'name': 'harnex_check', 'title': 'HarnEX', 'version': '1.0.0'}})
            await client.send(json.dumps({'method': 'initialized', 'params': {}}))
            result = await request(2, 'model/list', {'limit': 50})
            models = [item['model'] for item in result['data'] if not item.get('hidden')]
            if models.count(relay_module.ALIAS) != 1 or len(models) < 2:
                raise ValueError('The official Codex catalog did not expose Auto and a native model')
    if relay.error:
        raise ValueError(relay.error)


def verify(data):
    """Load the installed tool and cross-check the official package, wrapper and Auto transport."""
    state = json.loads((data / 'active.json').read_text(encoding='utf-8'))
    source = (data / 'releases' / state['releaseId']).resolve(strict=True)
    if source.parent != data / 'releases' or Path(state['python']).resolve() != Path(sys.executable).resolve():
        raise ValueError('The Windows test must use the installed source and selected interpreter')
    sys.path.insert(0, str(source))
    from harness_cli import auto_relay, codex_integration, official_codex
    integration = codex_integration.read(data)
    pointer = official_codex.read(data)
    if not integration or integration['schema'] != 2 or not pointer or pointer.get('mode') == 'native':
        raise ValueError('Official Windows integration with the Auto relay was not registered')
    binary = official_codex.binary(data)
    command = data / 'codex-bin/codex.cmd'
    if binary.name != 'codex.exe' or pointer['target'] != 'x86_64-pc-windows-msvc':
        raise ValueError('The installed Codex target must be Windows x86_64')
    for executable in (binary, command):
        version = subprocess.check_output([executable, '--version'], text=True, timeout=30).strip()
        if version != 'codex-cli ' + pointer['version']:
            raise ValueError('Codex command and official package versions differ')
    help_text = subprocess.check_output([command, '--help'], text=True, timeout=30)
    if '--remote' not in help_text or '--remote-auth-token-env' not in help_text:
        raise ValueError('The installed Codex CLI lacks authenticated remote support')
    asyncio.run(asyncio.wait_for(model_picker(binary, auto_relay), timeout=45))
    return {'harnex': state['version'], 'codex': pointer['version'], 'target': pointer['target'],
            'installedCommand': True, 'authenticatedRelay': True, 'autoInCatalog': True, 'modelTurn': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.data.resolve(strict=True))
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result))
