"""Run bundled helper entrypoints with the installed interpreter, offline."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

from .environment import codex_environment
from .paths import checked_path

ENTRYPOINTS = ('inventory', 'harness_state', 'harness_plan_builder', 'harness_apply', 'validate_harness',
              'harness_doctor', 'validate_runtime_plan', 'validate_coordination_packet', 'evaluate_topology',
              'harness_runtime_receipt', 'harness_relay_receipt', 'harness_eval', 'harness_ops',
              'harness_checkpoint', 'harness_maintenance', 'harness_external_skills')


def register(commands):
    parser = commands.add_parser('helper', help='Run a bundled generator/validation helper with the installed Python; no Conda activation.')
    parser.add_argument('helper_name', choices=ENTRYPOINTS)
    parser.add_argument('helper_arguments', nargs=argparse.REMAINDER)


def run(args, source_root):
    script = checked_path(Path(source_root) / '.agents/skills/harness/scripts' / (args.helper_name + '.py'))
    # The interpreter is dedicated; checks launched by helpers retain the user's
    # project PATH and environment. Do not activate HarnEX in the project shell.
    environment = codex_environment()
    environment.pop('HARNESS_EVAL_CODEX_EXE', None)
    if (os.name == 'nt' and args.helper_name == 'harness_eval' and environment.get('HARNESS_TOOL_HOME')
            and args.helper_arguments and args.helper_arguments[0] in {'run', 'paired-run', 'skill-selection-suite',
                                                                        'route-selection-suite', 'change-discipline-suite'}
            and not any(word in {'--dry-run', '--validate-only', '--validate-materialization', '--help', '-h'}
                        or word.split('=')[0] == '--codex-binary' for word in args.helper_arguments)):
        from . import codex_integration, official_codex
        data_root = Path(environment['HARNESS_TOOL_HOME'])
        receipt = codex_integration.read(data_root)
        if receipt and receipt['schema'] == 2:
            environment['HARNESS_EVAL_CODEX_EXE'] = str(official_codex.binary(data_root))
    result = subprocess.run([sys.executable, '-B', str(script), *args.helper_arguments],
                            env=environment, check=False)
    return result.returncode if result.returncode >= 0 else 128 - result.returncode
