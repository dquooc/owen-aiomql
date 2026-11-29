"""Resolve an explicitly selected running Windows terminal without starting it."""

from ctypes import WinDLL, byref, create_unicode_buffer, get_last_error
from ctypes import wintypes
import os
from pathlib import Path


def running_terminal_path(pid: int) -> Path:
    """Require a live terminal in this Windows session and return its image path."""
    kernel = WinDLL('kernel32', use_last_error=True)
    process_session = kernel.ProcessIdToSessionId
    process_session.argtypes = (wintypes.DWORD, wintypes.LPDWORD)
    process_session.restype = wintypes.BOOL
    target_session, current_session = wintypes.DWORD(), wintypes.DWORD()
    if (not process_session(pid, byref(target_session))
            or not process_session(os.getpid(), byref(current_session))
            or target_session.value != current_session.value):
        raise OSError('selected MT5 terminal is unavailable in this Windows session')

    open_process = kernel.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    # SYNCHRONIZE and PROCESS_QUERY_LIMITED_INFORMATION.
    handle = open_process(0x00101000, False, pid)
    if not handle:
        raise OSError(get_last_error(), 'selected MT5 terminal process is unavailable')
    try:
        query_image = kernel.QueryFullProcessImageNameW
        query_image.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPDWORD)
        query_image.restype = wintypes.BOOL
        buffer = create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not query_image(handle, 0, buffer, byref(size)):
            raise OSError(get_last_error(), 'selected MT5 terminal image is unavailable')
        wait = kernel.WaitForSingleObject
        wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        wait.restype = wintypes.DWORD
        if wait(handle, 0) != 0x102:  # WAIT_TIMEOUT means the process is still running.
            raise OSError('selected MT5 terminal is no longer running')
        path = Path(buffer.value).resolve(strict=True)
        if path.name.casefold() not in {'terminal64.exe', 'terminal.exe'}:
            raise OSError('selected process is not a MetaTrader 5 terminal')
        return path
    finally:
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        close(handle)
