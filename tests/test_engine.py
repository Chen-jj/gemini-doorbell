"""Synthetic native records exercise matching, completion and recovery contracts."""
from contextlib import contextmanager
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from gemini_doorbell import _engine as engine
from gemini_doorbell.cli import Settings, main


SETTINGS = Settings(Path('/synthetic/Gemini.app'), 10, 'json', 'any', 'any')
PROMPT = 'Translate A + B: 50% & "doors"?\n中文 #1'
RESPONSE = '{"items":[{"id":"k1","zh":"门开着。"}]}'


@contextmanager
def native_client(complete=2, unrelated=False, duplicate=False, abort=0, user_delivery=None, user_created=None):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        database = root / 'Library/Caches/com.google.GeminiMacOS/Gemini/synthetic-profile/ChatInfo2.store'
        database.parent.mkdir(parents=True)
        connection = sqlite3.connect(database)
        connection.execute('CREATE TABLE ZCHATMESSAGESTOREDMODEL (Z_PK INTEGER PRIMARY KEY, ZCHATUUID TEXT, ZISUSERTURN INTEGER, ZMESSAGEINDEX INTEGER, ZENCRYPTEDPROTOBYTES BLOB)')
        connection.close()
        commands = []
        clock = [100.0]

        def sleep(seconds):
            clock[0] += seconds

        def message(sender, text, state=None, aborted=0):
            return json.dumps({'sender': sender, 'text': text, 'complete': state,
                               'created': user_created if sender == 1 and user_created is not None else time.time(),
                               'delivery': user_delivery if sender == 1 else None, 'abort': aborted,
                               'label': 'Hydrogen 中阶' if sender == 2 else ''}).encode()

        def insert_user(connection, pk, chat, text):
            connection.execute('INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (?,?,?,?,?)',
                               (pk, chat, 1, 0, message(1, text)))

        def run(command, **kwargs):
            commands.append(command)
            if command[-1] != 'googlegemini://newchat':
                # Model the native client's percent decoding, which preserves '+'.
                query = dict(pair.split('=', 1) for pair in urlsplit(command[-1]).query.split('&'))
                text = unquote(query['prompt'])
                with sqlite3.connect(database) as connection:
                    insert_user(connection, 1, 'synthetic-chat', text)
                    connection.execute('INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (?,?,?,?,?)',
                                       (2, 'synthetic-chat', 0, 1, message(2, RESPONSE, complete, abort)))
                    if unrelated:
                        insert_user(connection, 3, 'unrelated-chat', 'another request')
                        connection.execute('INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (?,?,?,?,?)',
                                           (4, 'unrelated-chat', 0, 1, message(2, 'wrong reply', 2)))
                    if duplicate:
                        insert_user(connection, 5, 'duplicate-chat', text)
            return subprocess.CompletedProcess(command, 0)

        def decode(rows, *args):
            return {row['pk']: json.loads(row['blob']) for row in rows}

        with patch.object(Path, 'home', return_value=root), \
                patch.dict(os.environ, {'XDG_CACHE_HOME': str(root / 'cache')}), \
                patch.object(engine, '_client', return_value={'CFBundleShortVersionString': 'synthetic'}), \
                patch.object(engine, '_profile', return_value='synthetic-profile'), \
                patch.object(engine, '_decoder', return_value=root / 'synthetic-decoder'), \
                patch.object(engine, '_keys', return_value={}), \
                patch.object(engine.fcntl, 'flock'), \
                patch.object(engine, '_messages', side_effect=decode) as decoder, \
                patch.object(engine.subprocess, 'run', side_effect=run), \
                patch.object(engine.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(engine.time, 'sleep', side_effect=sleep):
            yield root, database, commands, decoder, message


class NativeRequestTests(unittest.TestCase):
    def test_structured_resume_checks_original_options_without_resubmission(self):
        for contract in ({'mode': 'json'}, {'mode': 'schema', 'schema_sha256': 'd' * 64}):
            with self.subTest(contract=contract), native_client() as (_, _, commands, _, _):
                reply = engine.ask(PROMPT, SETTINGS, response_contract=contract)
                before = len(commands)
                for changed in (None, {'mode': 'schema', 'schema_sha256': 'e' * 64}):
                    with self.assertRaises(engine.ClientError) as caught:
                        engine.ask(None, SETTINGS, resume_token=reply.resume_token, response_contract=changed)
                    self.assertEqual(caught.exception.code, 'response_contract_mismatch')
                    self.assertEqual(caught.exception.resume_token, reply.resume_token)
                recovered = engine.ask(None, SETTINGS, resume_token=reply.resume_token, response_contract=contract)
                self.assertEqual(recovered.response, RESPONSE)
                self.assertEqual(len(commands), before)

    def test_completed_reply_retains_its_opaque_recovery_token(self):
        with native_client():
            reply = engine.ask(PROMPT, SETTINGS)
            token = getattr(reply, 'resume_token', None)
            self.assertIsNotNone(token)
            self.assertRegex(token, r'^[a-f0-9]{32}$')

    def test_percent_decoding_preserves_the_exact_prompt_and_matches_its_reply(self):
        with native_client(unrelated=True) as (_, _, commands, _, _):
            reply = engine.ask(PROMPT, SETTINGS)
            self.assertEqual((reply.response, reply.model, reply.thinking), (RESPONSE, 'hydrogen', 'medium'))
            self.assertIn('%20', commands[-1][-1])
            self.assertIn('%2B', commands[-1][-1])
            self.assertEqual(reply.diagnostics['assistant_state'], 'complete')
            self.assertTrue(reply.diagnostics['user_message_matched'])

    def test_timeout_can_resume_completed_generation_without_native_submission(self):
        with native_client(complete=1) as (root, database, commands, decoder, message):
            with self.assertRaises(engine.ClientError) as caught:
                engine.ask(PROMPT, replace(SETTINGS, timeout=1.04))
            error = caught.exception
            self.assertEqual(error.code, 'timeout')
            self.assertEqual(error.diagnostics['submission'], 'dispatched')
            self.assertEqual(error.diagnostics['assistant_state'], 'generating')
            self.assertTrue(error.diagnostics['assistant_reply_found'])
            self.assertEqual(decoder.call_count, 2)  # Unchanged records are not decoded on every poll.
            receipt = root / 'cache/gemini-doorbell/requests' / (error.resume_token + '.json')
            data = receipt.read_text()
            for private in (PROMPT, RESPONSE, 'synthetic-profile', 'synthetic-chat'):
                self.assertNotIn(private, data)
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
            with sqlite3.connect(database) as connection:
                connection.execute('UPDATE ZCHATMESSAGESTOREDMODEL SET ZENCRYPTEDPROTOBYTES=? WHERE Z_PK=2',
                                   (message(2, RESPONSE, 2),))
                # A later identical request must not take over an already matched receipt.
                connection.execute('INSERT INTO ZCHATMESSAGESTOREDMODEL VALUES (?,?,?,?,?)',
                                   (3, 'later-identical-chat', 1, 0, message(1, PROMPT)))
            before = len(commands)
            reply = engine.ask(None, SETTINGS, resume_token=error.resume_token)
            self.assertEqual(reply.response, RESPONSE)
            self.assertEqual(len(commands), before)

    def test_changed_assistant_record_is_decoded_until_complete(self):
        with native_client(complete=1) as (_, database, _, _, message):
            def complete_generation(_):
                with sqlite3.connect(database) as connection:
                    connection.execute('UPDATE ZCHATMESSAGESTOREDMODEL SET ZENCRYPTEDPROTOBYTES=? WHERE Z_PK=2',
                                       (message(2, RESPONSE, 2),))
            with patch.object(engine.time, 'sleep', side_effect=complete_generation):
                self.assertEqual(engine.ask(PROMPT, SETTINGS).response, RESPONSE)

    def test_ambiguous_user_messages_are_not_resolved_by_guessing(self):
        with native_client(duplicate=True):
            with self.assertRaises(engine.ClientError) as caught:
                engine.ask(PROMPT, SETTINGS)
            self.assertEqual(caught.exception.code, 'ambiguous_reply')

    def test_aborted_assistant_is_not_returned_as_complete(self):
        with native_client(abort=1):
            with self.assertRaises(engine.ClientError) as caught:
                engine.ask(PROMPT, SETTINGS)
            self.assertEqual(caught.exception.code, 'generation_aborted')
            self.assertEqual(caught.exception.diagnostics['assistant_state'], 'aborted')

    def test_rejected_user_record_without_timestamp_does_not_turn_into_timeout(self):
        with native_client(user_delivery=2, user_created=0):
            with self.assertRaises(engine.ClientError) as caught:
                engine.ask(PROMPT, SETTINGS)
            self.assertEqual(caught.exception.code, 'client_rejected_request')
            self.assertTrue(caught.exception.diagnostics['user_message_matched'])

    def test_completed_reply_metadata_checks_do_not_switch_client_settings(self):
        with native_client() as (_, _, commands, _, _):
            with self.assertRaises(engine.ClientError) as caught:
                engine.ask(PROMPT, replace(SETTINGS, expect_model='neon'))
            self.assertEqual(caught.exception.code, 'model_mismatch')
            self.assertEqual(caught.exception.diagnostics['assistant_state'], 'complete')
            self.assertEqual(len(commands), 2)

    def test_missing_or_invalid_resume_receipts_do_not_submit(self):
        with native_client() as (_, _, commands, _, _):
            for token, code in (('../private', 'invalid_resume_token'), ('a' * 32, 'resume_unavailable')):
                with self.assertRaises(engine.ClientError) as caught:
                    engine.ask(None, SETTINGS, resume_token=token)
                self.assertEqual(caught.exception.code, code)
            self.assertEqual(commands, [])

    def test_concurrent_request_fails_before_dispatch(self):
        with native_client() as (_, _, commands, _, _):
            with patch.object(engine.fcntl, 'flock', side_effect=BlockingIOError):
                with self.assertRaises(engine.ClientError) as caught:
                    engine.ask(PROMPT, SETTINGS)
            self.assertEqual(caught.exception.code, 'request_in_progress')
            self.assertEqual(commands, [])

    def test_encoded_length_limit_fails_before_client_access(self):
        with patch.object(engine, '_client') as client:
            with self.assertRaises(engine.ClientError) as caught:
                engine.ask('中' * engine.MAX_URI_BYTES, SETTINGS)
            self.assertEqual(caught.exception.code, 'prompt_too_large')
            self.assertEqual(caught.exception.diagnostics['submission'], 'not_attempted')
            client.assert_not_called()


class DiagnosticContractTests(unittest.TestCase):
    def call(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch('sys.stdout', stdout), patch('sys.stderr', stderr):
            status = main(list(args))
        return status, stdout.getvalue(), stderr.getvalue()

    def test_json_diagnostics_and_resume_token_do_not_include_private_records(self):
        with native_client(complete=1) as (root, _, _, _, _):
            status, stdout, stderr = self.call('--no-config', '--json', '--diagnostics', '--timeout', '1.04', PROMPT)
            self.assertEqual(status, 1)
            data = json.loads(stdout)
            self.assertEqual(data['error']['code'], 'timeout')
            self.assertRegex(data['error']['resume_token'], r'^[a-f0-9]{32}$')
            self.assertTrue(data['diagnostics']['user_message_matched'])
            for private in (PROMPT, RESPONSE, str(root), 'synthetic-chat', 'synthetic-profile', 'Traceback'):
                self.assertNotIn(private, stdout + stderr)

    def test_success_without_diagnostics_keeps_the_original_json_shape(self):
        with native_client():
            status, stdout, _ = self.call('--no-config', '--json', PROMPT)
            self.assertEqual(status, 0)
            self.assertEqual(set(json.loads(stdout)), {'response', 'model', 'thinking'})

    def test_resume_does_not_accept_another_prompt(self):
        status, stdout, _ = self.call('--no-config', '--json', '--resume', 'a' * 32, 'another prompt')
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(stdout)['error']['code'], 'invalid_configuration')


if __name__ == '__main__':
    unittest.main()
