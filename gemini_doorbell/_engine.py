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
import secrets
import sqlite3
import struct
import subprocess
import sys
import time
from urllib.parse import quote, urlencode

from ._platform import LocalDataError, fields


class ClientError(Exception):
    def __init__(self, code, message, diagnostics=None, resume_token=None):
        self.code = code
        self.diagnostics = diagnostics
        self.resume_token = resume_token
        super().__init__(message)


@dataclass(frozen=True)
class Reply:
    response: str
    model: str
    thinking: str
    diagnostics: dict = None
    resume_token: str = None


# A transport bound, separate from Gemini's account/model context limits.
MAX_URI_BYTES = 128 * 1024


def _request_uri(prompt):
    # The native client percent-decodes query values, but does not form-decode '+'.
    uri = 'googlegemini://?' + urlencode({'prompt': prompt, 'action': 'submit'}, quote_via=quote)
    if len(uri.encode('utf-8')) > MAX_URI_BYTES:
        raise ClientError('prompt_too_large', 'The encoded request exceeds the 128 KiB transport limit; split the prompt.')
    return uri


def _cache_directory():
    base = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache')))
    directory = base / 'gemini-doorbell'
    project = Path(__file__).resolve().parent.parent
    if directory.resolve().is_relative_to(project):
        raise ClientError('unsafe_cache_location', 'Keep the runtime cache outside the project checkout.')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory


def _fingerprint(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _save_receipt(token, receipt):
    directory = _cache_directory() / 'requests'
    directory.mkdir(exist_ok=True, mode=0o700)
    temporary = directory / (token + '-' + secrets.token_hex(8) + '.tmp')
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as file:
            json.dump(receipt, file)
        temporary.replace(directory / (token + '.json'))
    finally:
        temporary.unlink(missing_ok=True)


def _load_receipt(token, profile):
    if not re.fullmatch(r'[a-f0-9]{32}', token):
        raise ClientError('invalid_resume_token', 'Use the opaque resume token returned by a previous request.')
    try:
        receipt = json.loads((_cache_directory() / 'requests' / (token + '.json')).read_text())
        if (receipt['version'] != 1 or receipt['profile_hash'] != _fingerprint(profile)
                or not isinstance(receipt['baseline'], int)
                or not isinstance(receipt['submitted'], (int, float))
                or ('user_pk' in receipt and (not isinstance(receipt['user_pk'], int) or receipt['user_pk'] <= 0))
                or not re.fullmatch(r'[a-f0-9]{64}', receipt['prompt_hash'])
                or receipt['submission'] not in ('unknown', 'dispatched')):
            raise ValueError()
        contract = receipt.get('response_contract')
        if contract is not None and not (
                contract == {'mode': 'json'} or
                isinstance(contract, dict) and set(contract) == {'mode', 'schema_sha256'}
                and contract.get('mode') == 'schema'
                and isinstance(contract.get('schema_sha256'), str)
                and re.fullmatch(r'[a-f0-9]{64}', contract['schema_sha256'])):
            raise ValueError()
        return receipt
    except (OSError, ValueError, KeyError, TypeError):
        raise ClientError('resume_unavailable', 'The local request receipt is unavailable for the current Gemini account.')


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
            raise ClientError('local_access_timeout', 'Local Gemini data access timed out. Check local access before retrying.')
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
    directory = _cache_directory()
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
    patterns = {'medium': r'medium|中度思考|中阶', 'low': r'\blow\b|低度思考|标准思考|低阶',
                'high': r'\bhigh\b|高度思考|扩展思考|高阶', 'deep': r'deep.?think|深度思考'}
    thinking = next((name for name, pattern in patterns.items() if re.search(pattern, label, re.I)), 'unknown')
    return model, thinking


def _observe(connection, receipt, keys, decoder, remaining, decoded, digests, diagnostics, settings, token):
    raw = connection.execute(
        'SELECT Z_PK,ZCHATUUID,ZISUSERTURN,ZMESSAGEINDEX,ZENCRYPTEDPROTOBYTES '
        'FROM ZCHATMESSAGESTOREDMODEL WHERE Z_PK>? ORDER BY Z_PK', (receipt['baseline'],)).fetchall()
    rows = [{'pk': pk, 'chat': chat, 'user': bool(user), 'index': index, 'blob': blob}
            for pk, chat, user, index, blob in raw]

    def decode(candidates):
        changed = []
        for row in candidates:
            digest = hashlib.sha256(row['blob']).digest()
            if digests.get(row['pk']) != digest:
                changed.append(row)
        if changed:
            decoded.update(_messages(changed, keys, decoder, remaining(20)))
            for row in changed:
                digests[row['pk']] = hashlib.sha256(row['blob']).digest()

    users = [row for row in rows if row['user']]
    decode(users)
    # Rejected native requests can lack a creation timestamp. Preserve their
    # terminal status instead of waiting forever for a timestamp to appear.
    rejected = [row for row in users
                if receipt.get('user_pk', row['pk']) == row['pk']
                and _fingerprint(decoded.get(row['pk'], {}).get('text', '')) == receipt['prompt_hash']
                and (decoded[row['pk']].get('delivery') == 2 or decoded[row['pk']].get('abort', 0))]
    if rejected:
        diagnostics['user_message_matched'] = True
        raise ClientError('client_rejected_request', 'Gemini rejected the request. Check the client before retrying.')
    matched = [row for row in users
               if receipt.get('user_pk', row['pk']) == row['pk']
               and _fingerprint(decoded.get(row['pk'], {}).get('text', '')) == receipt['prompt_hash']
               and decoded.get(row['pk'], {}).get('created', 0) >= receipt['submitted'] - 2]
    if len({row['chat'] for row in matched}) > 1 or len(matched) > 1:
        raise ClientError('ambiguous_reply', 'More than one new user message matches this request.')
    if not matched:
        return None
    diagnostics['user_message_matched'] = True
    user = matched[0]
    if 'user_pk' not in receipt:
        receipt['user_pk'] = user['pk']
        _save_receipt(token, receipt)
    message = decoded[user['pk']]
    if message.get('delivery') == 2 or message.get('abort', 0):
        raise ClientError('client_rejected_request', 'Gemini rejected the request. Check the client before retrying.')
    assistants = [row for row in rows if not row['user'] and row['chat'] == user['chat']
                  and row['index'] > user['index']]
    decode(assistants)
    for row in assistants:
        message = decoded.get(row['pk'], {})
        if message.get('sender') != 2:
            continue
        diagnostics['assistant_reply_found'] = True
        if message.get('abort', 0):
            diagnostics['assistant_state'] = 'aborted'
            raise ClientError('generation_aborted', 'Gemini stopped generating the reply. Check the client before retrying.')
        if message.get('complete') != 2 or not message.get('text'):
            diagnostics['assistant_state'] = 'generating' if message.get('complete') == 1 else 'unknown'
            continue
        diagnostics['assistant_state'] = 'complete'
        model, thinking = _model_and_thinking(message['label'])
        if settings.expect_model != 'any' and model != settings.expect_model:
            raise ClientError('model_mismatch', 'The reply did not confirm the expected model.')
        if settings.expect_thinking != 'any' and thinking != settings.expect_thinking:
            raise ClientError('thinking_mismatch', 'The reply did not confirm the expected thinking level.')
        return Reply(message['text'].rstrip('\n'), model, thinking, diagnostics, token)
    return None


def ask(prompt, settings, resume_token=None, response_contract=None):
    started = time.monotonic()
    deadline = started + settings.timeout
    diagnostics = {'submission': 'not_attempted', 'user_message_matched': False,
                   'assistant_reply_found': False, 'assistant_state': 'not_observed'}
    token = None

    def remaining(limit):
        value = deadline - time.monotonic()
        if value <= 0:
            raise ClientError('timeout', 'The request timed out. Resume this request to check for a completed reply before resubmitting.')
        return min(limit, value)

    try:
        # Validate length before any native operation, including opening a new chat.
        uri = _request_uri(prompt) if resume_token is None else None
        identity = _client(settings.app)
        diagnostics['client_version'] = identity.get('CFBundleShortVersionString', 'unknown')
        profile = _profile()
        receipt = _load_receipt(resume_token, profile) if resume_token is not None else None
        if receipt is not None:
            token = resume_token
            diagnostics['submission'] = receipt['submission']
            saved_contract = receipt.get('response_contract')
            if saved_contract is not None and saved_contract != response_contract:
                raise ClientError('response_contract_mismatch', 'Resume with the original response options and the same schema.')
        elif settings.expect_thinking != 'any':
            thinking = _thinking(profile)
            if thinking != settings.expect_thinking:
                raise ClientError('thinking_mismatch', 'Select the expected thinking level in Gemini before sending.')
        lock_file = Path('/private/tmp') / ('gemini-doorbell-' + str(os.getuid()) + '.lock')
        with lock_file.open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ClientError('request_in_progress', 'Another doorbell request is already running.')
            decoder = _decoder(remaining(60))
            keys = _keys(remaining(30))
            if receipt is None:
                process = subprocess.run(['/usr/bin/open', '-a', str(settings.app), 'googlegemini://newchat'],
                                         capture_output=True, timeout=remaining(10))
                if process.returncode:
                    raise ClientError('client_request_failed', 'Gemini could not open a new conversation.')
                time.sleep(remaining(1))
            database = Path.home() / ('Library/Caches/com.google.GeminiMacOS/Gemini/' + profile + '/ChatInfo2.store')
            try:
                connection = sqlite3.connect('file:' + str(database) + '?mode=ro', uri=True,
                                             timeout=remaining(5))
            except sqlite3.Error:
                raise ClientError('client_data_unavailable', 'Open a conversation in Gemini, then retry.')
            try:
                if receipt is None:
                    baseline = connection.execute('SELECT COALESCE(MAX(Z_PK),0) FROM ZCHATMESSAGESTOREDMODEL').fetchone()[0]
                    receipt = {'version': 1, 'baseline': baseline, 'submitted': time.time(),
                               'profile_hash': _fingerprint(profile), 'prompt_hash': _fingerprint(prompt),
                               'submission': 'unknown'}
                    if response_contract is not None:
                        receipt['response_contract'] = response_contract
                    candidate_token = secrets.token_hex(16)
                    _save_receipt(candidate_token, receipt)
                    token = candidate_token
                    # Persist the cursor before handing off. Interrupted dispatch is uncertain.
                    remaining(10)
                    diagnostics['submission'] = 'unknown'
                    process = subprocess.run(['/usr/bin/open', '-a', str(settings.app), uri],
                                             capture_output=True, timeout=remaining(10))
                    if process.returncode:
                        raise ClientError('client_request_failed', 'Gemini did not confirm request dispatch. Resume before retrying.')
                    receipt['submission'] = 'dispatched'
                    diagnostics['submission'] = 'dispatched'
                    _save_receipt(token, receipt)
                decoded, digests = {}, {}
                while True:
                    remaining(20)
                    reply = _observe(connection, receipt, keys, decoder, remaining, decoded, digests, diagnostics, settings, token)
                    diagnostics['elapsed_seconds'] = round(time.monotonic() - started, 3)
                    if reply is not None:
                        return reply
                    time.sleep(min(0.5, remaining(1)))
            finally:
                connection.close()
    except Exception as error:
        diagnostics['elapsed_seconds'] = round(time.monotonic() - started, 3)
        if isinstance(error, subprocess.TimeoutExpired):
            error = ClientError('timeout', 'The local operation timed out. Resume if a token is available before resubmitting.')
        elif isinstance(error, sqlite3.Error):
            error = ClientError('client_data_unavailable', 'Gemini local records could not be read; resume before retrying.')
        elif not isinstance(error, ClientError):
            error = ClientError('local_client_error', 'The local Gemini request failed. Check the client and local prerequisites.')
        error.diagnostics = diagnostics
        error.resume_token = token
        raise error from None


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
