"""Public CLI contract checks; no account data or model calls are used."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


COMMAND = Path(__file__).resolve().parents[1] / 'doorbell'


class CliContractTests(unittest.TestCase):
    def call(self, *arguments, input=''):
        return subprocess.run([str(COMMAND), *arguments], input=input, text=True, capture_output=True)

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

    def test_proxy_validation_does_not_echo_credentials(self):
        secret = 'synthetic-proxy-secret'
        result = self.call('--json', '--proxy', 'http://reader:' + secret + '@proxy.example.invalid:8080', 'hello')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')
        self.assertNotIn(secret, result.stdout + result.stderr)

    def test_non_http_proxy_is_rejected_before_a_client_request(self):
        result = self.call('--json', '--proxy', 'socks5://proxy.example.invalid:1080', 'hello')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'invalid_configuration')


if __name__ == '__main__':
    unittest.main()
