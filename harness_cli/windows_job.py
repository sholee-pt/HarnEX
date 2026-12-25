"""Share the generator's Windows job implementation without changing import paths."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from .paths import checked_path

_path = checked_path(Path(__file__).resolve().parents[1] / '.agents/skills/harness/scripts/harness_windows_job.py')
_spec = importlib.util.spec_from_file_location('_harness_shared_windows_job', _path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
Job = _module.Job
popen = _module.popen
spawn = _module.spawn
