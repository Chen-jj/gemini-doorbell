"""Private lifecycle control for native-client HTTP CONNECT configuration."""
import ctypes
from pathlib import Path
import re
import subprocess
import time


class ProxyError(Exception):
    pass


def _processes(app):
    executable = (app / 'Contents/MacOS/Gemini').resolve()
    result = subprocess.run(['/usr/bin/pgrep', '-x', 'Gemini'], capture_output=True, text=True, timeout=5)
    if result.returncode not in (0, 1):
        raise ProxyError('Could not inspect the native Gemini process.')
    library = ctypes.CDLL('/usr/lib/libproc.dylib')
    library.proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    library.proc_pidpath.restype = ctypes.c_int
    processes = []
    for value in result.stdout.split():
        process = int(value)
        buffer = ctypes.create_string_buffer(4096)
        if library.proc_pidpath(process, buffer, len(buffer)):
            path = Path(buffer.value.decode()).resolve()
            if path != executable:
                raise ProxyError('Close other Gemini installations before configuring the proxy.')
            processes.append(process)
    if len(processes) > 1:
        raise ProxyError('Close extra Gemini instances before configuring the proxy.')
    return processes


def _environment(proxy):
    local = 'localhost,127.0.0.1,::1'
    return {name: proxy for name in ('grpc_proxy', 'https_proxy', 'http_proxy',
                                     'HTTPS_PROXY', 'HTTP_PROXY', 'all_proxy', 'ALL_PROXY')} | {
        'no_proxy': local, 'NO_PROXY': local, 'no_grpc_proxy': local}


def _matches(process, proxy):
    result = subprocess.run(['/bin/ps', 'eww', '-p', str(process), '-o', 'command='],
                            capture_output=True, text=True, timeout=5)
    if result.returncode:
        return False
    expected = _environment(proxy)
    for name in ('grpc_proxy', 'https_proxy', 'http_proxy', 'no_proxy', 'no_grpc_proxy'):
        value = re.search(r'(?:^|\s)' + name + r'=([^\s]*)', result.stdout)
        if not value or value.group(1) != expected[name]:
            return False
    return True


def _quit(process):
    ctypes.CDLL('/System/Library/Frameworks/AppKit.framework/AppKit')
    runtime = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
    pointer = ctypes.c_void_p
    runtime.objc_getClass.argtypes = [ctypes.c_char_p]
    runtime.objc_getClass.restype = pointer
    runtime.sel_registerName.argtypes = [ctypes.c_char_p]
    runtime.sel_registerName.restype = pointer
    selector = lambda value: runtime.sel_registerName(value.encode())
    send = ctypes.CFUNCTYPE(pointer, pointer, pointer)(('objc_msgSend', runtime))
    with_pid = ctypes.CFUNCTYPE(pointer, pointer, pointer, ctypes.c_int)(('objc_msgSend', runtime))
    boolean = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer)(('objc_msgSend', runtime))
    pool = send(runtime.objc_getClass(b'NSAutoreleasePool'), selector('new'))
    try:
        application = with_pid(runtime.objc_getClass(b'NSRunningApplication'),
                               selector('runningApplicationWithProcessIdentifier:'), process)
        return bool(application and boolean(application, selector('terminate')))
    finally:
        if pool:
            send(pool, selector('drain'))


def ensure_proxy(app, proxy, remaining):
    processes = _processes(app)
    if processes and _matches(processes[0], proxy):
        return
    if processes:
        if not _quit(processes[0]):
            raise ProxyError('Close Gemini, then retry to apply its proxy configuration.')
        deadline = time.monotonic() + remaining(10)
        while _processes(app):
            if time.monotonic() >= deadline:
                raise ProxyError('Gemini is still open. Close it, then retry the proxy configuration.')
            time.sleep(0.2)
    command = ['/usr/bin/open', '-a', str(app)]
    for name, value in _environment(proxy).items():
        command.extend(['--env', name + '=' + value])
    if subprocess.run(command, capture_output=True, timeout=remaining(10)).returncode:
        raise ProxyError('Could not start Gemini with its proxy configuration.')
    deadline = time.monotonic() + remaining(15)
    while time.monotonic() < deadline:
        processes = _processes(app)
        if processes and _matches(processes[0], proxy):
            time.sleep(remaining(2))
            return
        time.sleep(0.2)
    raise ProxyError('Could not verify the native Gemini proxy configuration.')
