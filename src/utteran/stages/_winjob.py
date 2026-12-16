"""Windows: one kill-on-close Job Object per stage child (same Win32 calls as
utteran_gui.processes, which core must not import).

The launcher holds the only handle. If the launcher dies for any reason, Windows closes
the handle and ends every process in the job, so a stage child and its descendants never
outlive the parent. ``ActiveProcesses == 0`` is the exit proof for the whole stage tree
after a normal exit, which ``taskkill /T`` cannot give once the direct child is gone.
Jobs nest (Windows 8+), so the stage job sits inside any supervising GUI/B3 job. The
child is created suspended and resumed only after it joined the job: a venv
``python.exe`` is a redirector that starts the real interpreter at once, and a process
started before the assignment would not belong to the job.
"""

from __future__ import annotations

import subprocess
import sys
import time


def create() -> int:
    if sys.platform != "win32":
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ("r", "w", "o", "rt", "wt", "ot")]

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    information = ExtendedLimitInformation()
    information.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
    # JobObjectExtendedLimitInformation = 9
    if not kernel32.SetInformationJobObject(
        handle, 9, ctypes.byref(information), ctypes.sizeof(information)
    ):
        error = ctypes.get_last_error()
        close(int(handle))
        raise ctypes.WinError(error)
    return int(handle)


def assign(handle: int, process: subprocess.Popen[bytes]) -> None:
    if sys.platform != "win32":
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    process_handle = getattr(process, "_handle", None)
    if process_handle is None or not kernel32.AssignProcessToJobObject(handle, process_handle):
        raise ctypes.WinError(ctypes.get_last_error())


def resume(process: subprocess.Popen[bytes]) -> None:
    """Resume a child created with CREATE_SUSPENDED (after it joined the job)."""
    if sys.platform != "win32":
        raise OSError("NtResumeProcess requires Windows")
    import ctypes
    from ctypes import wintypes

    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    process_handle = getattr(process, "_handle", None)
    if process_handle is None or ntdll.NtResumeProcess(process_handle) != 0:
        raise OSError("NtResumeProcess failed")


def active_processes(handle: int) -> int:
    if sys.platform != "win32":
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    class BasicAccountingInformation(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_longlong),
            ("TotalKernelTime", ctypes.c_longlong),
            ("ThisPeriodTotalUserTime", ctypes.c_longlong),
            ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    information = BasicAccountingInformation()
    # JobObjectBasicAccountingInformation = 1
    if not kernel32.QueryInformationJobObject(
        handle, 1, ctypes.byref(information), ctypes.sizeof(information), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(information.ActiveProcesses)


def terminate(handle: int, timeout: float) -> None:
    """End every process in the job and wait until Windows reports none active."""
    if sys.platform != "win32":
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    if not kernel32.TerminateJobObject(handle, 1):
        raise ctypes.WinError(ctypes.get_last_error())
    deadline = time.monotonic() + timeout
    while active_processes(handle):
        if time.monotonic() >= deadline:
            raise TimeoutError("job processes still active")
        time.sleep(0.05)


def close(handle: int) -> None:
    if sys.platform != "win32":
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    if not kernel32.CloseHandle(handle):
        raise ctypes.WinError(ctypes.get_last_error())
