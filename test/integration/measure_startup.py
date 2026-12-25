"""Measure offline CLI startup on disposable projects without collecting user content."""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]


def measure():
    """Report one cold status invocation per size and the largest Linux child RSS."""
    samples = []
    with tempfile.TemporaryDirectory(prefix='harnex-startup-') as directory:
        base = Path(directory)
        environment = dict(os.environ, CODEX_HOME=str(base / 'codex'), XDG_DATA_HOME=str(base), LOCALAPPDATA=str(base),
                           HARNESS_GRAFT_HOME=str(base / 'retrieval'), HARNESS_CREDENTIAL_HOME=str(base / 'credentials'),
                           HARNESS_STATE_HOME=str(base / 'state'), HARNESS_NO_UPDATE_CHECK='1', TYPESAFE_API_KEY='')
        environment.pop('HARNESS_TOOL_HOME', None)
        for count in (10, 1000):
            project = base / str(count)
            project.mkdir()
            for number in range(count):
                (project / f'module_{number}.py').write_bytes(b'VALUE = 1\n')
            started = time.perf_counter()
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'harness.py'), '--no-update-check',
                                     'status', '--project', str(project), '--json'], cwd=ROOT, env=environment,
                                    timeout=60, check=True, capture_output=True)
            elapsed = time.perf_counter() - started
            if json.loads(result.stdout)['state'] != 'absent':
                raise ValueError('Unexpected synthetic project state')
            samples.append({'projectFiles': count, 'statusMs': round(elapsed * 1000)})
    peak = None
    if sys.platform.startswith('linux'):
        import resource
        peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
    return {'os': platform.system(), 'architecture': platform.machine(), 'python': platform.python_version(),
            'samples': samples, 'maxChildRssBytes': peak, 'modelRequests': 0,
            'scope': 'offline status on unconfigured synthetic projects, one process per sample'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    options = parser.parse_args()
    report = measure()
    with options.output.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(report, indent=2) + '\n')
