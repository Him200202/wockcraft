# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
"""Turns what went wrong in the Xbox cloud branch into a code the page can explain.

Before 1.51.0 everything that wasn't already an xbox_* code became xbox_cloud_failed ("Check the Xbox app account"),
and the real reason only reached the job log. classify() maps the broker's and the service's common failures to their
own codes; anything it doesn't recognise still ends as xbox_cloud_failed. The detail (for the job log) never holds a
token: the broker and transport already strip those before a message is made."""
import re

from .common import ToolError


class CodedError(ToolError):
    """A failure that already knows its xbox_* code, with a short detail for the log."""
    def __init__(self, code, detail=''):
        super().__init__(detail or code)
        self.code, self.detail = code, detail


# Reasons the broker script itself throws (native_storage_broker.ps1 copies only these into its state file). A script's
# own throw is a RuntimeException, whose HRESULT is always 0x80131501 (COR_E_SYSTEM): the reason says what happened.
# "Native server profile verification failed" means an account IS signed in and the Xbox app signed the request, but
# Xbox Live answered the profile check with something other than 200 (#160, 1.52.0); it was xbox_signed_out before
# 1.53.0, which told people who were signed in to sign in.
BROKER_REASONS = {
    'No Xbox app account is signed in': 'xbox_signed_out',
    'Native server profile verification failed': 'xbox_profile_check_failed',
    'Selected Xbox app account mismatch': 'xbox_account_changed',
    'Native profile identity mismatch': 'xbox_account_changed',
    'Native authentication timed out': 'xbox_broker_timeout',
}

# .NET exception types that mean the Xbox app's sign-in libraries (Gaming Services) are missing or too old.
MISSING_PARTS = ('TypeLoadException', 'FileNotFoundException', 'FileLoadException', 'TypeInitializationException',
                 'MissingMethodException', 'BadImageFormatException')
# HRESULTs from those libraries: class not registered, no such interface, Gaming Services not installed.
MISSING_HRESULTS = {'0x80040154', '0x80004002', '0x80070002', '0x80073CF3', '0x80073D19'}
# Not signed in / no user / user cancelled the silent sign-in.
SIGNED_OUT_HRESULTS = {'0x8015DC09', '0x8015DC0A', '0x8015DC12', '0x8015DC13', '0x89235172', '0x89235175', '0x800704C7'}

# 1.56.0 (jayeng12, Discord, 8 Dec 2026): "AcquireLock: HTTP 409, service code=2019; The requested context is locked by
# another client and the requestor didn't specify breakLock=true". That is the cloud's lock on the save, held while Minecraft
# runs on an Xbox or a PC, not a newer save: it was xbox_cloud_changed ("Your Xbox save changed since you downloaded it")
# before, which sent people to download and redo their edits for nothing, again and again (denis_2_).
# Wockcraft never asks for breakLock=true: breaking the lock takes the save from a game that is still running, and its
# unsaved progress with it, and nothing public says that is how the Xbox app does it.
LOCK_CODES = {'2019'}
LOCK_TEXT = re.compile(r'(?i)locked by another client|\bAcquireLock: HTTP 409\b')
# A request that got no answer in time, rather than one that couldn't connect (1.56.0, qo30, Discord, 8 Dec 2026: "no
# answer from Xbox cloud storage" said neither). The broker's HttpClient gives up after 30 s (TaskCanceledException on
# .NET Framework, TimeoutException under it on newer .NET); the upload addresses' own requests raise TimeoutError.
TIMEOUT_TYPES = ('TaskCanceledException', 'TimeoutException', 'OperationCanceledException', 'TimeoutError', 'timeout')
# ERROR_INTERNET_TIMEOUT / WINHTTP timeout, COR_E_OPERATIONCANCELED, COR_E_TIMEOUT, ERROR_TIMEOUT, WSAETIMEDOUT
TIMEOUT_HRESULTS = {'0x80072EE2', '0x8013153B', '0x80131505', '0x800705B4', '0x8007274C'}
TIMEOUT_TEXT = re.compile(r'(?i)timed out|time-?out|task was canceled|operation was canceled')

CHANGED = ('Cloud save changed since download', 'Cloud world changed since download', 'Concurrent cloud modification', 'Cloud changed while preparing',
           'Container changed while downloading', 'Container index changed during backup')


def broker_init(state):
    """The code for a broker that wrote an error into its state file instead of becoming ready."""
    reason = str(state.get('reason') or '')
    if reason == 'Native server profile verification failed':
        # the broker already asked again after a pause; a busy or broken service says so (profileStatus, 1.53.0)
        try:
            status = int(state.get('profileStatus'))
        except (TypeError, ValueError):
            status = 0
        if status == 429 or 500 <= status <= 599:
            return 'xbox_service_busy'
    if reason in BROKER_REASONS:
        return BROKER_REASONS[reason]
    kind = str(state.get('errorType') or '').rsplit('.', 1)[-1]
    hresult = str(state.get('hresult') or '').upper().replace('0X', '0x')
    if kind in MISSING_PARTS or hresult in MISSING_HRESULTS:
        return 'xbox_gaming_services'
    if hresult in SIGNED_OUT_HRESULTS:
        return 'xbox_signed_out'
    if state.get('stage') == 'ProfileCheck':
        # the profile check's own request failed: signing it (the Xbox app's sign-in) or sending it (the network: no
        # answer in time, or no connection)
        if state.get('requestStage') == 'GetNativeCredentials':
            return 'xbox_signin_expired'
        if state.get('requestStage') == 'HttpSend':
            return 'xbox_cloud_timeout' if kind in TIMEOUT_TYPES or hresult in TIMEOUT_HRESULTS else 'xbox_network'
    return 'xbox_broker_failed'


def arch_summary(arch):
    """One log line from the broker's architecture report (1.55.0): the processor the broker ran as and what the Xbox
    app's sign-in library was built for. Everything is shortened and stripped to plain characters first."""
    if not isinstance(arch, dict):
        return ''
    def clean(v, n=80):
        return re.sub(r'[^A-Za-z0-9 .:_()+/-]', '', str(v))[:n]
    parts = []
    if arch.get('process'):
        parts.append('broker ' + clean(arch['process']))
    if arch.get('os'):
        parts.append('OS ' + clean(arch['os']))
    if arch.get('hostMachine'):
        parts.append('powershell.exe ' + clean(arch['hostMachine']))
    if arch.get('powershell'):
        parts.append('PS ' + clean(arch['powershell'], 20))
    libs = arch.get('libraries')
    if isinstance(libs, str):
        libs = [libs]
    if isinstance(libs, list) and libs:
        parts.append('libraries ' + ', '.join(clean(x, 60) for x in libs[:6]))
    elif libs is not None:
        parts.append('no sign-in library found')
    return 'arch: ' + '; '.join(parts) if parts else ''


def broker_detail(state):
    """The job log's line for a broker that failed to start: what it threw, and how far it got (1.53.0, #160)."""
    parts = [str(state.get('hresult')), str(state.get('errorType'))]
    if state.get('reason'):
        parts.append(str(state['reason']))
    if state.get('profileStatus') is not None:
        parts.append('HTTP ' + str(state['profileStatus']))
    if state.get('profileXErr'):
        parts.append('x-err ' + str(state['profileXErr']))
    if state.get('profileAttempts'):
        parts.append('tries ' + str(state['profileAttempts']) + (' (new token)' if state.get('forceRefresh') else ''))
    where = [str(state['stage'])] if state.get('stage') else []
    if state.get('requestStage') and not state.get('reason'):
        where.append(str(state['requestStage']))
    if state.get('errorLine'):
        where.append('line ' + str(state['errorLine']))
    if where:
        parts.append(' '.join(where))
    if state.get('languageMode') and state['languageMode'] != 'FullLanguage':
        parts.append('PowerShell ' + str(state['languageMode']))    # a PC policy (AppLocker, WDAC) limits scripts
    summary = arch_summary(state.get('arch'))
    if summary:
        parts.append(summary)
    return 'Native broker initialization failed: ' + ' / '.join(parts)


def timed_out(text):
    """True when a failed request's text says it got no answer in time: the transport's "network failure (<type>, timed
    out)" or the broker's "Native request failed: <hresult> / HttpSend / <type> / <message>"."""
    if text.startswith('Native request failed'):
        parts = [p.strip() for p in text[len('Native request failed:'):].split(' / ', 3)]
        hresult = parts[0].upper().replace('0X', '0x') if parts else ''
        kind = parts[2].rsplit('.', 1)[-1] if len(parts) > 2 else ''
        return hresult in TIMEOUT_HRESULTS or kind in TIMEOUT_TYPES or bool(TIMEOUT_TEXT.search(parts[3] if len(parts) > 3 else ''))
    m = re.search(r'network failure \(([^)]*)\)', text)
    return bool(m) and (bool(TIMEOUT_TEXT.search(m.group(1))) or any(t in re.split(r'[^A-Za-z]+', m.group(1)) for t in TIMEOUT_TYPES))


def locked(exc, text, status):
    """True for the cloud's lock held by another device (409 with service code 2019, or at AcquireLock): not a change."""
    if str(status) != '409':
        return False
    m = re.search(r'\bservice code=(\d+)', text)
    return (getattr(exc, 'stage', None) == 'AcquireLock' or str(getattr(exc, 'code', None)) in LOCK_CODES
            or bool(LOCK_TEXT.search(text)) or bool(m and m.group(1) in LOCK_CODES))


def lock_refusal(exc):
    """True when the cloud answered a request with its lock held by another device (a send may wait and ask again)."""
    status = getattr(exc, 'status', None)
    return status is not None and locked(exc, str(exc), status)


def from_status(status):
    status = int(status)
    if status in (401, 403):
        return 'xbox_cloud_denied'
    if status == 404:
        return 'xbox_cloud_not_found'
    if status in (409, 412):
        return 'xbox_cloud_changed'
    if status == 429 or 500 <= status <= 599:
        return 'xbox_service_busy'
    return None


def classify(exc):
    """(code, detail) for an exception from the Xbox cloud branch."""
    if isinstance(exc, CodedError):
        return exc.code, exc.detail
    text = str(exc)
    if re.fullmatch(r'xbox_[a-z_]+|busy', text):
        return text, ''
    status = getattr(exc, 'status', None)
    if status is None:
        m = re.search(r'\bHTTP (\d{3})\b', text)
        status = m and m.group(1)
    if status and locked(exc, text, status):
        waited = getattr(exc, 'lock_waited', 0) or 0
        if waited >= 60:                        # the send waited for the lock first (uploads.take_lock): the card says how long
            text += ' (still locked after waiting %d min)' % (waited // 60)
        return 'xbox_cloud_locked', text
    # 1.0.24: a 409/412 at CreateSavedGame is Xbox refusing to create a
    # NEW world (standalone import / seeded world), not a downloaded
    # world changing -- never tell the user to download anything again.
    if str(status) in ('409', '412') and (getattr(exc, 'stage', None) == 'CreateSavedGame'
                                          or text.startswith('CreateSavedGame:')):
        return 'xbox_create_refused', text
    # 1.0.47: the experimental cloud delete. A 404 there is that one
    # world already gone (not "no worlds for this account"), a 412 is
    # the world changing under its etag, and anything else with a
    # status -- 405 included -- is Xbox refusing a route no public
    # prior art proves. The verified backup was made first either way.
    if status and (getattr(exc, 'stage', None) == 'DeleteSavedGame'
                   or text.startswith('DeleteSavedGame:')):
        if str(status) == '404':
            return 'xbox_delete_not_found', text
        if str(status) == '412':
            return 'xbox_delete_changed', text
        return 'xbox_delete_refused', text
    code = from_status(status) if status else None
    if code:
        return code, text
    if 'network failure' in text:
        return ('xbox_cloud_timeout' if timed_out(text) else 'xbox_network'), text
    if any(s in text for s in CHANGED):
        return 'xbox_cloud_changed', text
    if text.startswith('Native request failed'):
        # "<hresult> / <stage> / <type> / <message>": signing happens in GetNativeCredentials, sending in HttpSend.
        if '/ GetNativeCredentials /' in text:
            return 'xbox_signin_expired', text
        if '/ HttpSend /' in text:
            return ('xbox_cloud_timeout' if timed_out(text) else 'xbox_network'), text
    if text.startswith(('Native broker disconnected', 'Native broker connection is closed',
                        'Native broker session is not authenticated')):
        return 'xbox_broker_closed', text
    return 'xbox_cloud_failed', text
