"""Public CLI contract checks; no account data or model calls are used."""
import json
import io
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gemini_doorbell.cli import main


COMMAND = Path(__file__).resolve().parents[1] / 'doorbell'


class CliContractTests(unittest.TestCase):
    def call(self, *arguments, input=''):
        return subprocess.run([str(COMMAND), *arguments], input=input, text=True, capture_output=True)

    def test_structured_json_failure_returns_original_request_token(self):
        reply = SimpleNamespace(response='{"decision":"keep",}', model='hydrogen', thinking='medium',
                                diagnostics={'submission': 'dispatched', 'assistant_state': 'complete'},
                                resume_token='a' * 32)
        output = io.StringIO()
        with patch('gemini_doorbell._engine.ask', return_value=reply) as request, \
                redirect_stdout(output), redirect_stderr(io.StringIO()):
            status = main(['--no-config', '--json', '--response-json', 'Synthetic judge request.'])
        result = json.loads(output.getvalue())
        self.assertEqual(status, 1)
        self.assertEqual(result['error']['code'], 'invalid_response_json')
        self.assertEqual(result['error']['resume_token'], reply.resume_token)
        self.assertNotIn('data', result)
        request.assert_called_once()

    def test_help_describes_only_the_public_interface(self):
        result = self.call('--help')
        self.assertEqual(result.returncode, 0)
        self.assertIn('--expect-model', result.stdout)
        self.assertIn('--config', result.stdout)
        for internal in ('ZENCRYPTEDPROTOBYTES', 'SecItemCopyMatching', 'Traceback', str(COMMAND.parent)):
            self.assertNotIn(internal, result.stdout + result.stderr)

    def test_configuration_errors_do_not_disclose_its_path_or_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'private-config.json'
            secret = 'synthetic-private-setting'
            file.write_text(json.dumps({'unsupported': secret}))
            result = self.call('--json', '--config', str(file), 'hello')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')
            self.assertNotIn(directory, result.stdout + result.stderr)
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_invalid_deadline_fails_before_a_client_request(self):
        result = self.call('--json', '--timeout', '0', 'hello')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')
        self.assertNotIn('Traceback', result.stdout + result.stderr)

    def test_explicit_json_format_also_applies_to_configuration_errors(self):
        result = self.call('--format', 'json', '--timeout', '0', 'hello')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')

    def test_empty_input_fails_before_a_client_request(self):
        result = self.call('--json', input='\n')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')

    def test_missing_prompt_file_does_not_disclose_its_path(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'private-input.txt'
            result = self.call('--no-config', '--json', '--input', str(file))
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(directory, result.stdout + result.stderr)

    def test_prompt_file_and_argument_are_mutually_exclusive(self):
        result = self.call('--no-config', '--json', '--input', 'unused.txt', 'hello')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')

    def test_no_config_does_not_allow_an_explicit_config_file(self):
        result = self.call('--no-config', '--json', '--config', 'unused.json', 'hello')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')


if __name__ == '__main__':
    unittest.main()
