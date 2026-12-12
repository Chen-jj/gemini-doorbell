"""Structured CLI contracts use synthetic model replies and local schemas only."""
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout, redirect_stderr

from gemini_doorbell.cli import main


JUDGE_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['decision', 'target_chunk_ids', 'guidance', 'reason'],
    'properties': {'decision': {'type': 'string', 'enum': ['keep', 'revise_text', 'adjust_boundary']},
                   'target_chunk_ids': {'type': 'array', 'items': {'type': 'string'}},
                   'guidance': {'type': 'string'}, 'reason': {'type': 'string'}},
}
JUDGE = {'decision': 'keep', 'target_chunk_ids': ['s1'], 'guidance': '', 'reason': '合成字幕翻译正确。'}


class StructuredCliTests(unittest.TestCase):
    def call(self, text, *options, schema=None):
        with tempfile.TemporaryDirectory() as directory:
            args = ['--no-config', '--json', *options]
            if schema is not None:
                file = Path(directory) / 'synthetic-schema.json'
                file.write_text(json.dumps(schema))
                args += ['--response-schema', str(file)]
            args += ['Synthetic judge request.']
            reply = SimpleNamespace(response=text, model='hydrogen', thinking='medium', resume_token='b' * 32,
                                    diagnostics={'submission': 'dispatched', 'assistant_state': 'complete'})
            out, err = io.StringIO(), io.StringIO()
            with patch('gemini_doorbell._engine.ask', return_value=reply) as request, \
                    redirect_stdout(out), redirect_stderr(err):
                status = main(args)
            return status, json.loads(out.getvalue()), err.getvalue(), request

    def test_judge_schema_enforces_fields_enum_and_array_items(self):
        cases = [('valid', JUDGE, None)]
        for name, update, keyword in (
                ('invalid-enum', {'decision': 'other'}, 'enum'),
                ('invalid-array-item', {'target_chunk_ids': [1]}, 'type'),
                ('extra-field', {'unexpected': 'synthetic-private-content'}, 'additionalProperties'),
                ('null-string', {'reason': None}, 'type')):
            cases.append((name, {**JUDGE, **update}, keyword))
        cases.append(('missing-required', {key: value for key, value in JUDGE.items() if key != 'reason'}, 'required'))
        for name, value, keyword in cases:
            with self.subTest(name=name):
                status, result, stderr, request = self.call(json.dumps(value), '--diagnostics', schema=JUDGE_SCHEMA)
                request.assert_called_once()
                self.assertEqual(stderr, '')
                if keyword is None:
                    self.assertEqual(status, 0)
                    self.assertEqual(result['data'], JUDGE)
                    self.assertEqual(result['model'], 'hydrogen')
                    self.assertTrue(result['diagnostics']['response_schema_valid'])
                    self.assertEqual(request.call_args.kwargs['response_contract']['mode'], 'schema')
                    self.assertIn('JSON Schema', request.call_args.args[0])
                else:
                    self.assertEqual(status, 1)
                    self.assertEqual(result['error']['code'], 'response_schema_mismatch')
                    self.assertEqual(result['error']['resume_token'], 'b' * 32)
                    self.assertEqual(result['diagnostics']['schema_keyword'], keyword)
                    self.assertNotIn('data', result)
                    self.assertNotIn('response', result)
                    self.assertNotIn('synthetic-private-content', json.dumps(result))

    def test_anyof_and_nullable_translation_schema(self):
        schema = {'type': 'object', 'required': ['translation'], 'additionalProperties': False,
                  'properties': {'translation': {'anyOf': [{'type': 'string'}, {'type': 'null'}]}}}
        for value, expected_status in (('门开着。', 0), (None, 0), (7, 1)):
            with self.subTest(value=value):
                status, result, _, request = self.call(json.dumps({'translation': value}), schema=schema)
                self.assertEqual(status, expected_status)
                request.assert_called_once()
                if status == 0:
                    self.assertEqual(result['data'], {'translation': value})
                else:
                    self.assertEqual(result['error']['code'], 'response_schema_mismatch')

    def test_strict_json_accepts_one_fence_and_rejects_invalid_content(self):
        quoted = {'guidance': 'Quote "The door is open."\nPath: A\\B',
                  'reason': 'Keep the original "words" and backslash \\.'}
        cases = [('{"ok":true}', {'ok': True}), ('```json\n{"ok":true}\n```', {'ok': True}),
                 ('```json\n' + json.dumps(quoted) + '\n```', quoted),
                 ('null', None), ('false', False), ('[1,"中文"]', [1, '中文']),
                 ('{"ok":true,}', ...), ('{"ok":true,"ok":false}', ...),
                 ('{"value":NaN}', ...), ('{"value":1e999}', ...),
                 ('Result: {"ok":true}', ...), ('```json\n{}\n```\nextra', ...)]
        for text, expected in cases:
            with self.subTest(text=text):
                status, result, _, request = self.call(text, '--response-json', '--diagnostics')
                request.assert_called_once()
                if expected is ...:
                    self.assertEqual(status, 1)
                    self.assertEqual(result['error']['code'], 'invalid_response_json')
                    self.assertEqual(result['error']['resume_token'], 'b' * 32)
                    self.assertFalse(result['diagnostics']['response_json_valid'])
                else:
                    self.assertEqual(status, 0)
                    self.assertEqual(result['data'], expected)
                    self.assertIsInstance(result['response'], str)
                    self.assertTrue(result['diagnostics']['response_json_valid'])

    def test_invalid_schema_is_rejected_before_a_native_request(self):
        for schema in ({'type': 'not-a-type'}, {'type': 'object', 'additionalPropeties': False},
                       {'$ref': 'https://example.invalid/private-schema'}):
            with self.subTest(schema=schema):
                status, result, _, request = self.call('{}', schema=schema)
                self.assertEqual(status, 2)
                self.assertEqual(result['error']['code'], 'invalid_response_schema')
                self.assertNotIn('example.invalid', json.dumps(result))
                request.assert_not_called()

    def test_schema_dialects_and_false_schema(self):
        for dialect in ('http://json-schema.org/draft-07/schema#',
                        'https://json-schema.org/draft/2019-09/schema',
                        'https://json-schema.org/draft/2020-12/schema'):
            with self.subTest(dialect=dialect):
                status, result, _, _ = self.call(json.dumps(JUDGE), schema={**JUDGE_SCHEMA, '$schema': dialect})
                self.assertEqual(status, 0)
                self.assertEqual(result['data'], JUDGE)
        status, result, _, request = self.call('{}', schema=False)
        self.assertEqual(status, 1)
        self.assertEqual(result['error']['code'], 'response_schema_mismatch')
        request.assert_called_once()

    def test_structured_text_output_is_json_and_default_output_is_unchanged(self):
        for options, text, expected in ((['--response-json'], '```json\n{"ok":true}\n```', '{"ok": true}\n'),
                                        ([], 'ordinary reply', 'ordinary reply\n')):
            with self.subTest(options=options):
                out = io.StringIO()
                reply = SimpleNamespace(response=text, model='hydrogen', thinking='medium',
                                        resume_token='c' * 32, diagnostics={})
                with patch('gemini_doorbell._engine.ask', return_value=reply), redirect_stdout(out):
                    self.assertEqual(main(['--no-config', *options, 'Synthetic request.']), 0)
                self.assertEqual(out.getvalue(), expected)


if __name__ == '__main__':
    unittest.main()
