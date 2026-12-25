"""Isolate Windows subprocesses and their descendants in private jobs."""
from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import subprocess
import time
import weakref

CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class _Accounting(ctypes.Structure):
    """Read the active process count from JOBOBJECT_BASIC_ACCOUNTING_INFORMATION."""
    _fields_ = [('times', ctypes.c_int64 * 4), ('page_faults', wintypes.DWORD), ('total', wintypes.DWORD),
                ('active', wintypes.DWORD), ('terminated', wintypes.DWORD)]


class _Limits(ctypes.Structure):
    """Lay out JOBOBJECT_EXTENDED_LIMIT_INFORMATION, keeping unused limits zero."""
    _fields_ = [('times', ctypes.c_int64 * 2), ('flags', wintypes.DWORD),
                ('working_sets', ctypes.c_size_t * 2), ('active_process_limit', wintypes.DWORD),
                ('affinity', ctypes.c_size_t), ('priority_class', wintypes.DWORD), ('scheduling_class', wintypes.DWORD),
                ('io_counters', ctypes.c_uint64 * 6), ('memory_limits_and_peaks', ctypes.c_size_t * 4)]


class Job:
    """Own one process tree, nested inside any existing supported Windows job."""
    def __init__(self):
        """Create an unnamed, non-inheritable job that dies with its last handle."""
        self.kernel = kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        # Popen retains the original process handle but closes the primary thread
        # handle. Resume by handle without ever looking up a process by PID.
        self.resume = ctypes.WinDLL('ntdll').NtResumeProcess
        self.resume.argtypes = [wintypes.HANDLE]
        self.resume.restype = wintypes.LONG
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self._close = weakref.finalize(self, kernel.CloseHandle, self.handle)
        limits = _Limits(flags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        if not kernel.SetInformationJobObject(self.handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                              ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def start(self, process):
        """Bind the suspended child before any of its code can create descendants."""
        handle = process._handle
        if not self.kernel.AssignProcessToJobObject(self.handle, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        status = self.resume(handle)
        if status < 0:
            raise OSError(f'Could not start the isolated process (NTSTATUS {status & 0xffffffff:#x}).')

    def terminate_and_verify(self):
        """Confirm the job has zero active processes before accepting a verifier's result."""
        if not self.kernel.TerminateJobObject(self.handle, 1):
            return False
        deadline = time.monotonic() + 2
        counters = _Accounting()
        while self.kernel.QueryInformationJobObject(self.handle, JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
                                                    ctypes.byref(counters), ctypes.sizeof(counters), None):
            if counters.active == 0:
                return True
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return False

    def close(self):
        """Terminate only this tree even if its leader has already exited."""
        if self._close.alive and not self._close():
            raise ctypes.WinError(ctypes.get_last_error())
        self.handle = None


def popen(args, **options):
    """Launch a synchronous process and return its process and private job."""
    job = Job()
    process = None
    try:
        process = subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED, **options)
        job.start(process)
        return process, job
    except BaseException:
        job.close()
        if process is not None:
            with process:
                if process.poll() is None:
                    process.kill()
        raise


async def spawn(*args, **options):
    """Launch an asyncio process and return its process and private job."""
    job = Job()
    process = None
    try:
        process = await asyncio.create_subprocess_exec(*args, creationflags=subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED, **options)
        job.start(process._transport.get_extra_info('subprocess'))
        return process, job
    except BaseException:
        job.close()
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await asyncio.wait_for(process.wait(), 5)
        raise
