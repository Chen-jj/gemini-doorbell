"""Private adapter for the installed native Gemini client."""
import base64
from dataclasses import dataclass
import fcntl
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import struct
import subprocess
import sys
import time
from urllib.parse import urlencode

from ._platform import LocalDataError, fields


class ClientError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class Reply:
    response: str
    model: str
    thinking: str


def _read_keys_worker(sender):
    try:
        from ._platform import read_data_keys
        sender.send((True, read_data_keys()))
    except Exception:
        sender.send((False, None))
    finally:
        sender.close()


def _keys(timeout):
    context = multiprocessing.get_context('spawn')
    receiver, sender = context.Pipe(duplex=False)
    worker = context.Process(target=_read_keys_worker, args=(sender,), daemon=True)
    worker.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise ClientError('local_access_timeout', 'Local Gemini data access timed out; no request was sent.')
        success, keys = receiver.recv()
        if not success:
            raise ClientError('local_access_denied', 'Allow local Gemini data access on this Mac, then retry.')
        return keys
    finally:
        receiver.close()
        worker.join(timeout=1)
        if worker.is_alive():
            worker.terminate()
            worker.join(timeout=2)


def _profile():
    file = Path.home() / 'Library/Application Support/com.google.GeminiMacOS/account_config'
    try:
        for number, wire, value in fields(file.read_bytes()):
            if number == 4 and wire == 2:
                profile = value.decode()
                if re.fullmatch(r'user\d+', profile):
                    return profile
    except Exception:
        pass
    raise ClientError('client_profile_unavailable', 'Open Gemini and sign in before using doorbell.')


def _thinking(profile):
    try:
        file = Path.home() / 'Library/Preferences/com.google.GeminiMacOS.plist'
        values = plistlib.loads(file.read_bytes())
        if values.get(profile + '_enable_smart_model_selection'):
            raise ClientError('automatic_model_selection', 'Disable automatic model selection in Gemini.')
        value = values.get(profile + '_com.google.Gemini.selectedThinkingLevel')
        return {1: 'low', 2: 'high', 3: 'deep', 4: 'medium'}.get(value, 'unknown')
    except ClientError:
        raise
    except Exception:
        raise ClientError('client_settings_unavailable', 'Select the expected model and thinking level in Gemini.')


def _client(app):
    if sys.platform != 'darwin':
        raise ClientError('unsupported_platform', 'doorbell requires the native Gemini macOS app.')
    try:
        identity = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
        if identity.get('CFBundleIdentifier') == 'com.google.GeminiMacOS':
            return identity
    except Exception:
        pass
    raise ClientError('client_not_found', 'Install Gemini or pass its application path with --app.')


def _decoder(timeout):
    source = Path(__file__).with_name('_decrypt.swift')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()[:20]
    base = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache')))
    directory = base / 'gemini-doorbell'
    project = Path(__file__).resolve().parent.parent
    if directory.resolve().is_relative_to(project):
        raise ClientError('unsafe_cache_location', 'Keep the runtime cache outside the project checkout.')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    executable = directory / ('decrypt-' + digest)
    if executable.is_file():
        return executable
    temporary = directory / ('build-' + str(os.getpid()))
    try:
        process = subprocess.run(['/usr/bin/swiftc', '-O', str(source), '-o', str(temporary)],
                                 capture_output=True, timeout=timeout)
        if process.returncode:
            raise ClientError('compiler_unavailable', 'Install Apple Command Line Tools or Xcode, then retry.')
        temporary.chmod(0o700)
        temporary.replace(executable)
    finally:
        if temporary.exists():
            temporary.unlink()
    return executable


def _messages(rows, keys, decoder, timeout):
    records = []
    encode = lambda value: base64.b64encode(value).decode('ascii')
    try:
        for row in rows:
            blob = row['blob']
            if not 12 <= len(blob) <= 8 * 1024 * 1024:
                raise LocalDataError('Invalid record size')
            magic, size = struct.unpack_from('<QI', blob)
            if magic != 0xcafeba2ecafeba2e or size > 1024 or len(blob) < size + 28:
                raise LocalDataError('Invalid record format')
            header = {number: value for number, wire, value in fields(blob[12:12 + size])}
            sealed = blob[12 + size:]
            if header.get(1) != 2 or header.get(3) != 1 or header.get(5) != len(sealed):
                raise LocalDataError('Invalid record format')
            key = keys[header[2]]
            records.append({'id': row['pk'], 'key': encode(key), 'nonce': encode(header[4]),
                            'sealed': encode(sealed)})
        process = subprocess.run([str(decoder)], input=json.dumps({'records': records}),
                                 capture_output=True, text=True, timeout=timeout, check=True)
        result = {}
        for record in json.loads(process.stdout)['records']:
            if not record.get('plaintext'):
                raise LocalDataError('Record verification failed')
            data = base64.b64decode(record['plaintext'], validate=True)
            message = {number: value for number, wire, value in fields(data)}
            timestamp = {number: value for number, wire, value in fields(message.get(13, b''))}
            result[record['id']] = {
                'sender': message.get(2), 'text': message.get(3, b'').decode('utf-8'),
                'label': message.get(28, b'').decode('utf-8'), 'complete': message.get(32),
                'created': timestamp.get(1, 0) + timestamp.get(2, 0) / 1000000000,
                'delivery': message.get(7), 'abort': message.get(41),
            }
        return result
    except (LocalDataError, KeyError, ValueError, UnicodeError, struct.error,
            subprocess.CalledProcessError, json.JSONDecodeError):
        raise ClientError('client_data_changed', 'This Gemini client data format could not be verified.')


def _model_and_thinking(label):
    model = next((name for name in ('neon', 'hydrogen', 'carbon')
                  if re.search(r'\b' + name + r'\b', label, re.I)), 'unknown')
    patterns = {'medium': r'medium|中度思考', 'low': r'\blow\b|低度思考|标准思考',
                'high': r'\bhigh\b|高度思考|扩展思考', 'deep': r'deep.?think|深度思考'}
    thinking = next((name for name, pattern in patterns.items() if re.search(pattern, label, re.I)), 'unknown')
    return model, thinking


def ask(prompt, settings):
    started = time.monotonic()
    deadline = started + settings.timeout
    def remaining(limit):
        value = deadline - time.monotonic()
        if value <= 0:
            raise ClientError('timeout', 'The request timed out; check Gemini before submitting it again.')
        return min(limit, value)

    _client(settings.app)
    profile = _profile()
    thinking = _thinking(profile)
    if settings.expect_thinking != 'any' and thinking != settings.expect_thinking:
        raise ClientError('thinking_mismatch', 'Select the expected thinking level in Gemini before sending.')
    lock_file = Path('/private/tmp') / ('gemini-doorbell-' + str(os.getuid()) + '.lock')
    with lock_file.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ClientError('request_in_progress', 'Another doorbell request is already running.')
        if settings.proxy:
            from ._proxy import ProxyError, ensure_proxy
            try:
                ensure_proxy(settings.app, settings.proxy, remaining)
            except ProxyError as error:
                raise ClientError('proxy_configuration_failed', str(error))
        decoder = _decoder(remaining(60))
        keys = _keys(remaining(30))
        process = subprocess.run(['/usr/bin/open', '-a', str(settings.app), 'googlegemini://newchat'],
                                 capture_output=True, timeout=remaining(10))
        if process.returncode:
            raise ClientError('client_request_failed', 'Gemini could not open a new conversation.')
        time.sleep(remaining(1))
        database = Path.home() / ('Library/Caches/com.google.GeminiMacOS/Gemini/' + profile + '/ChatInfo2.store')
        try:
            connection = sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True, timeout=5)
            baseline = connection.execute('SELECT COALESCE(MAX(Z_PK),0) FROM ZCHATMESSAGESTOREDMODEL').fetchone()[0]
        except sqlite3.Error:
            raise ClientError('client_data_unavailable', 'Open a conversation in Gemini, then retry.')
        try:
            submitted = time.time()
            uri = 'googlegemini://?' + urlencode({'prompt': prompt, 'action': 'submit'})
            process = subprocess.run(['/usr/bin/open', '-a', str(settings.app), uri],
                                     capture_output=True, timeout=remaining(10))
            if process.returncode:
                raise ClientError('client_request_failed', 'Gemini did not accept the request.')
            decoded, digests = {}, {}
            while time.monotonic() < deadline:
                raw = connection.execute(
                    'SELECT Z_PK,ZCHATUUID,ZISUSERTURN,ZMESSAGEINDEX,ZENCRYPTEDPROTOBYTES '
                    'FROM ZCHATMESSAGESTOREDMODEL WHERE Z_PK>? ORDER BY Z_PK', (baseline,)).fetchall()
                rows = [{'pk': pk, 'chat': chat, 'user': bool(user), 'index': index, 'blob': blob}
                        for pk, chat, user, index, blob in raw]
                users = [row for row in rows if row['user']]
                changed = []
                for row in users:
                    digest = hashlib.sha256(row['blob']).digest()
                    if digests.get(row['pk']) != digest:
                        digests[row['pk']] = digest
                        changed.append(row)
                if changed:
                    decoded.update(_messages(changed, keys, decoder, remaining(20)))
                rejected = [row for row in users if decoded.get(row['pk'], {}).get('text') == prompt
                            and (decoded.get(row['pk'], {}).get('delivery') == 2
                                 or decoded.get(row['pk'], {}).get('abort', 0))]
                if rejected:
                    raise ClientError('client_rejected_request', 'Gemini rejected the request. Check the client account and conversation before retrying.')
                matched = [row for row in users if decoded.get(row['pk'], {}).get('text') == prompt
                           and decoded.get(row['pk'], {}).get('created', 0) >= submitted - 2]
                chats = {row['chat'] for row in matched}
                if len(chats) > 1:
                    raise ClientError('ambiguous_reply', 'More than one new conversation matches this request.')
                if matched:
                    user = matched[0]
                    assistants = [row for row in rows if not row['user'] and row['chat'] == user['chat']
                                  and row['index'] > user['index']]
                    changed = []
                    for row in assistants:
                        digest = hashlib.sha256(row['blob']).digest()
                        if digests.get(row['pk']) != digest:
                            digests[row['pk']] = digest
                            changed.append(row)
                    if changed:
                        decoded.update(_messages(changed, keys, decoder, remaining(20)))
                    for row in assistants:
                        message = decoded.get(row['pk'], {})
                        if message.get('sender') != 2 or message.get('complete') != 2 or not message.get('text'):
                            continue
                        model, thinking = _model_and_thinking(message['label'])
                        if settings.expect_model != 'any' and model != settings.expect_model:
                            raise ClientError('model_mismatch', 'The reply did not confirm the expected model.')
                        if settings.expect_thinking != 'any' and thinking != settings.expect_thinking:
                            raise ClientError('thinking_mismatch', 'The reply did not confirm the expected thinking level.')
                        return Reply(message['text'].rstrip('\n'), model, thinking)
                time.sleep(min(0.5, remaining(1)))
        finally:
            connection.close()
    raise ClientError('timeout', 'No complete reply arrived; check Gemini before sending again.')


def check(settings):
    result = {'macos': sys.platform == 'darwin', 'client_installed': False,
              'local_profile_available': False, 'compiler_available': False, 'local_data_access': False}
    if not result['macos']:
        return result
    try:
        _client(settings.app)
        result['client_installed'] = True
        _profile()
        result['local_profile_available'] = True
        process = subprocess.run(['/usr/bin/swiftc', '--version'], capture_output=True,
                                 timeout=min(5, settings.timeout))
        result['compiler_available'] = process.returncode == 0
        _keys(min(30, settings.timeout))
        result['local_data_access'] = True
    except Exception:
        pass
    return result
