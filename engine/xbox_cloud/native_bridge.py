# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
"""Own-account Xbox-app native broker. Credentials stay in the hidden broker process.

Windows only. windows/launch_xbox_app_broker.ps1 starts windows/native_storage_broker.ps1 inside the Xbox app's package
(Invoke-CommandInDesktopPackage), where the Xbox app's own sign-in can sign requests. The broker:
- runs as the signed-in Windows user, never elevated, and installs or downloads nothing;
- signs and sends only GETs of this account's Title Hub history (to find Minecraft) and requests under Minecraft's own
  Connected Storage for this account (titlestorage.xboxlive.com/connectedstorage/users/xuid(<you>)/scids/<Minecraft>);
- talks to this process over a named pipe only this Windows user can open, and exits when the pipe closes, or after a
  minute if nothing connects. No token, cookie or password is written anywhere or passed to this process."""
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from .common import ToolError, read_json, require_minecraft, target_metadata
from .errors import CodedError, broker_detail, broker_init

CREATE_NO_WINDOW = 0x08000000


# The broker loads the Xbox app's own sign-in library (Microsoft.GamePlatform.Services) into Windows PowerShell, so the
# PowerShell has to be the machine's own: on 64-bit Windows a 32-bit Wockcraft would get the 32-bit one from System32
# (redirected to SysWOW64), so it asks for Sysnative. On Windows on ARM (an ARM laptop, Discord 1.51.0: "Powershell pops
# up for a second") System32 holds ARM64 PowerShell, which can load the library only from an ARM64 Xbox app; nobody has
# tested Xbox cloud saves there, so a broker that doesn't start on ARM gets its own message (xbox_windows_arm).
MACHINES = {0xAA64: 'ARM64', 0x8664: 'AMD64', 0x014C: 'x86'}


def native_machine_info():
    """('ARM64' | 'AMD64' | 'x86' | ..., how it was found): the PC's own processor, not this process's. An x64 Save
    Garage emulated on an ARM PC reads AMD64 from its environment, and 1.54.0 reported exactly that on a Windows on ARM
    PC (the error was xbox_gaming_services, never xbox_windows_arm). So, in order: IsWow64Process2 with its argument
    types declared (a bare pseudo-handle through ctypes is not reliable), the machine-wide PROCESSOR_ARCHITECTURE in the
    registry (the real processor, whatever emulation shows), then this process's own environment."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.argtypes = []
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.IsWow64Process2.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
        k.IsWow64Process2.restype = wintypes.BOOL
        proc, machine = wintypes.USHORT(), wintypes.USHORT()
        if k.IsWow64Process2(k.GetCurrentProcess(), ctypes.byref(proc), ctypes.byref(machine)) and machine.value in MACHINES:
            return MACHINES[machine.value], 'IsWow64Process2'
    except Exception:       # no ctypes.WinDLL (not Windows), an old Windows without the call, a refused call
        pass
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment', 0,
                             winreg.KEY_READ | getattr(winreg, 'KEY_WOW64_64KEY', 0))
        try:
            value = str(winreg.QueryValueEx(key, 'PROCESSOR_ARCHITECTURE')[0]).strip().upper()
        finally:
            winreg.CloseKey(key)
        if value in ('ARM64', 'AMD64', 'X86'):
            return ('x86' if value == 'X86' else value), 'registry'
    except (ImportError, OSError, ValueError, AttributeError):
        pass
    env = os.environ
    return str(env.get('PROCESSOR_ARCHITEW6432') or env.get('PROCESSOR_ARCHITECTURE') or '').upper(), 'environment'


def native_machine():
    """The PC's own processor ('ARM64', 'AMD64', 'x86'); see native_machine_info."""
    return native_machine_info()[0]

def powershell():
    """Windows PowerShell by its full path, so a powershell.exe next to Wockcraft or in the current folder is never run.
    The machine's own one: Sysnative from a 32-bit process on 64-bit Windows, where System32 would give the 32-bit one."""
    root = Path(os.environ.get('SystemRoot') or r'C:\Windows')
    tail = Path('WindowsPowerShell') / 'v1.0' / 'powershell.exe'
    exe = root / 'System32' / tail
    if sys.maxsize <= 2 ** 32 and (root / 'Sysnative' / tail).is_file():
        exe = root / 'Sysnative' / tail
    if not exe.is_file():
        raise ToolError('xbox_windows_required')
    return str(exe)


def broker_command(script, metadata, ready, pipe_name):
    """The launcher's command line. Paths are ours (the data folder); still, none may hold a quote the launcher could
    be confused by, and the pipe name is a fixed pattern."""
    if not re.fullmatch(r'XboxSaveTransfer-[0-9a-f]{32}', pipe_name):
        raise ToolError('Invalid broker pipe name')
    for p in (script, metadata, ready):
        if any(c in str(p) for c in '"\r\n\x00'):
            raise ToolError('The data folder path holds a character the Xbox broker cannot use')
    return [powershell(), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script),
            '-Metadata', str(metadata), '-Output', str(ready), '-PipeName', pipe_name]


# How long a starting broker may take to say ready or failed. The broker's own waits: the Xbox app's silent sign-in
# (up to 30 s) and the profile check, which asks again for up to ~25 s when Xbox Live refuses or is busy (1.53.0, #160).
STARTUP_SECONDS = 90
# 1.0.33: one broker request may take this long, no longer. The broker's own waits are bounded (30 s native
# authentication + 30 s HttpClient), but the pipe readline here was NOT: a broker that died or wedged mid-request
# left Wockcraft on "Sending to Xbox..." forever with no error. On timeout the stream is poisoned (a late reply
# could otherwise be read as the next request's answer) and the failure says so plainly.
EXCHANGE_SECONDS = 75
# A session folder (broker/<32 hex>) left by a Wockcraft that closed without cleaning up: it holds the account's XUID
# and gamertag and is never used again. Nothing else is touched: the Xbox app's own sign-in and its tokens are the Xbox
# app's, and Wockcraft keeps no sign-in of its own that could go stale.
STALE_SESSION_SECONDS = 3600
SESSION_RE = re.compile(r'[0-9a-f]{32}')
# Start failures worth one more go with a new broker (a new PowerShell and a new Xbox app sign-in object): an unexplained
# start failure, a profile check Xbox Live refused, a dropped connection. Not timeouts (another full wait), not a busy
# service (the broker already waited), not account problems (the person has to act).
RETRY_START = ('xbox_broker_failed', 'xbox_profile_check_failed', 'xbox_network')
RETRY_PAUSE = 3


def clear_stale_sessions(root, now=None):
    """Removes leftover broker session folders under root older than STALE_SESSION_SECONDS. Only folders named like a
    session (32 hex digits); never a link or a file. Returns how many went."""
    now = time.time() if now is None else now
    try:
        entries = list(Path(root).iterdir())
    except OSError:
        return 0
    removed = 0
    for p in entries:
        try:
            if not SESSION_RE.fullmatch(p.name) or p.is_symlink() or not p.is_dir():
                continue
            if now - p.stat().st_mtime < STALE_SESSION_SECONDS:
                continue
        except OSError:
            continue
        shutil.rmtree(p, ignore_errors=True)
        removed += 1
    return removed


def start(target=None, *, data_dir, scripts_dir, log=None):
    """A ready NativeBroker. A start that failed in a way a new broker might not (RETRY_START) is tried once more after a
    short pause; the first failure goes to the job log either way."""
    try:
        return NativeBroker(target, data_dir=data_dir, scripts_dir=scripts_dir)
    except CodedError as e:
        if e.code not in RETRY_START:
            raise
        if log:
            log('Xbox app sign-in failed (%s: %s); trying once more' % (e.code, e.detail))
    time.sleep(RETRY_PAUSE)
    return NativeBroker(target, data_dir=data_dir, scripts_dir=scripts_dir)


# On Windows on ARM64 the Xbox app's sign-in library is pure ARM64 code, which only an ARM64 process can load. Windows
# PowerShell is an ARM64X program: the system may run it as ARM64 or as x64-compatible (ARM64EC), and started from
# Wockcraft's emulated x64 process it comes up x64-compatible, which makes Activator.CreateInstance fail with
# BadImageFormatException 0x800700C1 (1.54.0; the broker reported "process X64" with an ARM64 powershell.exe). The
# package-context PowerShell takes after the launcher that starts it, so the launcher is started as ARM64, by asking
# CreateProcess for it with PROC_THREAD_ATTRIBUTE_MACHINE_TYPE (Windows 11 24H2 and newer). Anything that goes wrong
# there falls back to the plain start, which is how it always was.
IMAGE_FILE_MACHINE_ARM64 = 0xAA64
PROC_THREAD_ATTRIBUTE_MACHINE_TYPE = 0x00020019    # ProcThreadAttributeValue(25, FALSE, TRUE, FALSE)
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102


class LauncherStarted(Exception):
    """The ARM64 launcher did start, but waiting for it failed: never followed by a plain start, which would start a
    second broker for the same session."""


def run_as_arm64(command, timeout):
    """Runs `command` (a list) as an ARM64 process and waits for it. Returns an object with .returncode; raises
    subprocess.TimeoutExpired like subprocess.run, LauncherStarted when the process started but could not be waited for,
    and OSError (or another error) when Windows will not start it that way, before anything ran."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR), ('lpDesktop', wintypes.LPWSTR),
                    ('lpTitle', wintypes.LPWSTR), ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
                    ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD), ('dwXCountChars', wintypes.DWORD),
                    ('dwYCountChars', wintypes.DWORD), ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                    ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD), ('lpReserved2', ctypes.c_void_p),
                    ('hStdInput', ctypes.c_void_p), ('hStdOutput', ctypes.c_void_p), ('hStdError', ctypes.c_void_p)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [('StartupInfo', STARTUPINFOW), ('lpAttributeList', ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [('hProcess', ctypes.c_void_p), ('hThread', ctypes.c_void_p),
                    ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD)]

    k.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    k.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                            ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    k.UpdateProcThreadAttribute.restype = wintypes.BOOL
    k.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k.DeleteProcThreadAttributeList.restype = None
    k.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
                                 wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
    k.CreateProcessW.restype = wintypes.BOOL
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    k.GetExitCodeProcess.restype = wintypes.BOOL
    k.TerminateProcess.argtypes = [ctypes.c_void_p, wintypes.UINT]
    k.TerminateProcess.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.CloseHandle.restype = wintypes.BOOL

    size = ctypes.c_size_t(0)
    k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))      # fails by design: it reports the size
    if not size.value:
        raise ctypes.WinError(ctypes.get_last_error())
    storage = ctypes.create_string_buffer(size.value)
    attributes = ctypes.cast(storage, ctypes.c_void_p)
    if not k.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    info = PROCESS_INFORMATION()
    try:
        # the value must outlive the attribute list: `machine` is held until DeleteProcThreadAttributeList below
        machine = wintypes.WORD(IMAGE_FILE_MACHINE_ARM64)
        if not k.UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_MACHINE_TYPE, ctypes.byref(machine),
                                           ctypes.sizeof(machine), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(startup)
        startup.lpAttributeList = attributes
        # the program by its full path as well as in the (writable) command line, so CreateProcess never searches
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(c) for c in command]))
        if not k.CreateProcessW(str(command[0]), line, None, None, False, CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT,
                                None, None, ctypes.byref(startup), ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            waited = k.WaitForSingleObject(info.hProcess, int(timeout * 1000))
            if waited != WAIT_OBJECT_0:
                k.TerminateProcess(info.hProcess, 1)
                if waited == WAIT_TIMEOUT:
                    raise subprocess.TimeoutExpired(command, timeout)
                raise LauncherStarted('wait failed (%d)' % ctypes.get_last_error())
            code = wintypes.DWORD(1)
            if not k.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
                code.value = 1
            return subprocess.CompletedProcess(command, code.value)
        finally:
            k.CloseHandle(info.hProcess)
            k.CloseHandle(info.hThread)
    finally:
        k.DeleteProcThreadAttributeList(attributes)


def run_launcher(command, timeout, notes=None):
    """Starts the broker launcher and waits for it: as an ARM64 process on an ARM64 PC (see above), else exactly as
    before 1.55.0. Adds to `notes` (a list) which processor was found and how, and whether the ARM64 start was used,
    so a failure report, a timeout included, says whether this code ran at all."""
    notes = [] if notes is None else notes
    machine, how = native_machine_info()
    notes.append('PC %s via %s' % (machine or 'unknown', how))
    if machine == 'ARM64':
        try:
            result = run_as_arm64(command, timeout)
            notes.append('launcher started as ARM64')
            return result
        except subprocess.TimeoutExpired:
            notes.append('ARM64 launcher timed out')
            raise
        except LauncherStarted:
            raise
        except Exception as e:
            # Windows too old for the attribute, a policy, anything else before the process existed: the plain start
            notes.append('ARM64 start refused (%s), plain start' % re.sub(r'[^A-Za-z0-9 .:_()-]', '', str(e))[:80])
    else:
        notes.append('plain start')
    return subprocess.run(command, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)


# broker failures that, on Windows on ARM, may well be the processor: the sign-in library didn't load or never answered
ARM_SUSPECT = ('xbox_app_missing', 'xbox_gaming_services', 'xbox_broker_failed', 'xbox_broker_timeout')


class NativeBroker:
    def __init__(self, target=None, *, data_dir, scripts_dir):
        from .common import write_json
        if target:
            self.target = require_minecraft(target_metadata(target))
            if not self.target['xuid']:
                raise ToolError('Native broker requires a confirmed account XUID')
        else:   # sign-in: the profile and Title Hub only; no storage address is usable with this all-zero SCID
            self.target = {'xuid': '', 'scid': '00000000-0000-0000-0000-000000000000', 'pfn': ''}
        script = Path(scripts_dir) / 'launch_xbox_app_broker.ps1'
        if os.name != 'nt' or not script.is_file():
            raise ToolError('xbox_windows_required')
        self.stream = None
        self.state = {}
        self.launch_notes = []
        clear_stale_sessions(Path(data_dir) / 'broker')
        self.job = Path(data_dir) / 'broker' / uuid.uuid4().hex
        self.job.mkdir(parents=True)
        try:
            metadata, ready = self.job / 'target.json', self.job / 'state.json'
            write_json(metadata, self.target)
            self.pipe_name = 'XboxSaveTransfer-' + uuid.uuid4().hex
            command = broker_command(script, metadata, ready, self.pipe_name)
            try:
                launched = run_launcher(command, 30, self.launch_notes)
            except subprocess.TimeoutExpired:
                raise CodedError('xbox_broker_timeout', 'The Xbox app broker launcher did not finish in 30 s') from None
            except LauncherStarted as e:
                raise CodedError('xbox_broker_failed', 'The ARM64 Xbox app broker launcher started, then ' + str(e)) from None
            if launched.returncode:
                # Invoke-CommandInDesktopPackage fails when the Xbox app (Microsoft.GamingApp) isn't installed for
                # this Windows user, or is too old to host the broker.
                raise CodedError('xbox_app_missing', 'Could not start the native Xbox package-context broker (exit '
                                 + str(launched.returncode) + ')')
            self._connect(ready)
        except CodedError as e:
            self.close()
            machine = native_machine()
            if self.launch_notes:
                e.detail = (e.detail + ' / ' + '; '.join(self.launch_notes))[:1500]
            if machine == 'ARM64' and e.code in ARM_SUSPECT:
                raise CodedError('xbox_windows_arm', e.detail + ' (' + e.code + ', Windows on ARM)') from None
            raise
        except BaseException:
            self.close()
            raise

    def _connect(self, ready):
        deadline = time.monotonic() + STARTUP_SECONDS
        while time.monotonic() < deadline:
            try:
                state = read_json(ready)
            except (FileNotFoundError, PermissionError, ValueError):
                time.sleep(0.1)
                continue
            if state.get('errorType'):
                raise CodedError(broker_init(state), broker_detail(state))
            if state.get('ready'):
                # Connect first, so a refusal below can tell the broker to stop rather than leave it waiting.
                raw = open('\\\\.\\pipe\\' + self.pipe_name, 'r+b', buffering=0)
                self.stream = io.BufferedRWPair(raw, raw, 65536)
                if ((self.target['xuid'] and state.get('xuid') != self.target['xuid']) or not state.get('server_profile_verified')
                        or not re.fullmatch(r'\d{1,20}', str(state.get('xuid', '')))):
                    raise CodedError('xbox_account_changed', 'Native broker account/profile mismatch')
                self.target['xuid'] = state['xuid']
                self.state = state
                return
            time.sleep(0.1)
        raise CodedError('xbox_broker_timeout', 'Native broker startup timed out; no app login state inferred')

    def exchange(self, payload):
        # 1.0.33: one pipe, so exchanges serialise on a lock -- parallel
        # atom uploads may overlap their direct blob PUTs, but two
        # broker requests must never interleave write/readline and take
        # each other's replies. The wait is bounded (EXCHANGE_SECONDS).
        lock = getattr(self, '_exchange_lock', None)
        if lock is None:
            lock = self._exchange_lock = threading.Lock()
        with lock:
            if self.stream is None:
                raise ToolError('Native broker connection is closed')
            stream = self.stream
            box = {}
            def run():
                try:
                    raw = json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode() + b'\n'
                    stream.write(raw)
                    stream.flush()
                    box['line'] = stream.readline()
                except BaseException as e:   # re-raised on the calling thread
                    box['error'] = e
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            worker.join(getattr(self, 'exchange_seconds', EXCHANGE_SECONDS))
            if worker.is_alive():
                # Poison the stream: whatever eventually arrives on it
                # is this request's late reply, never the next one's.
                self.stream = None
                raise CodedError('xbox_broker_timeout',
                                 'The Xbox app did not answer one cloud request in %d s; '
                                 'the request was stopped instead of waiting forever. '
                                 'Whether Xbox acted on it is unknown, so download '
                                 'the world again and check it before retrying.'
                                 % getattr(self, 'exchange_seconds', EXCHANGE_SECONDS))
            if 'error' in box:
                self.stream = None   # 1.0.39: dead pipe, reconnectable
                raise box['error']
            line = box.get('line')
            if not line:
                self.stream = None
                raise ToolError('Native broker disconnected; inspect the upload journal before retrying')
            result = json.loads(line)
            if result.get('native_error'):
                raise ToolError('Native request failed: ' + str(result.get('hresult')) + ' / ' +
                                str(result.get('stage')) + ' / ' + str(result.get('native_error')) + ' / ' +
                                str(result.get('diagnostic', '')))
            return result

    def close(self):
        if self.stream:
            try:
                self.exchange({'command': 'close'})
            except (OSError, ValueError, ToolError):
                pass
            try:
                self.stream.close()
            except OSError:
                pass
            self.stream = None
        # target.json and state.json hold the account's XUID and gamertag: they go with the session.
        if getattr(self, 'job', None) is not None:
            shutil.rmtree(self.job, ignore_errors=True)


class NativeIdentity:
    strategy = 'native'
    signer = None
    native_signing = True
    sandbox = 'RETAIL'
    relying_party = 'http://xboxlive.com'
    device_present = None  # Native broker owns the actual device context; no invented token claims.

    def __init__(self, broker):
        self.broker = broker
        self.xuid = broker.target['xuid']
        self.token = self

    def validate(self):
        if self.broker.stream is None or not self.broker.state.get('server_profile_verified'):
            raise ToolError('Native broker session is not authenticated')

    def authorization_header(self):
        # This marker is removed by Transport before the broker sees the request and is NEVER sent to a service.
        return 'NativeBroker-PerRequest-Credentials'

    def summary(self):
        self.validate()
        return {'xuid': self.xuid, 'gamertag': self.broker.state.get('gamertag'), 'strategy': 'native',
                'server_profile_verified': True, 'signature': True, 'sandbox': self.sandbox,
                'device_present': None, 'credential_source': 'current Windows Xbox app native broker'}
