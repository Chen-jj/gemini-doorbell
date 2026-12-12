"""Private response parsing and local schema validation; no native/model calls."""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess

from ._engine import ClientError


MAX_SCHEMA_BYTES = 128 * 1024
_UNSET = object()


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _constant(_):
    raise ValueError('Nonfinite JSON number')


def _float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError('Nonfinite JSON number')
    return result


def _parse(text):
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant, parse_float=_float)


def _validator(schema, data=_UNSET, timeout=10):
    payload = {'schema': schema, 'operation': 'compile' if data is _UNSET else 'validate'}
    if data is not _UNSET:
        payload['data'] = data
    try:
        process = subprocess.run(['node', str(Path(__file__).with_name('_schema.cjs'))],
                                 input=json.dumps(payload, ensure_ascii=False, allow_nan=False),
                                 text=True, capture_output=True, timeout=timeout, check=True)
        result = json.loads(process.stdout)
        if not isinstance(result, dict) or not isinstance(result.get('ok'), bool):
            raise ValueError()
    except subprocess.TimeoutExpired:
        raise ClientError('timeout', 'Local schema validation timed out; resume an existing request before resubmitting.') from None
    except (OSError, subprocess.CalledProcessError, ValueError):
        raise ClientError('schema_validator_unavailable', 'Local schema validation is unavailable. Install the npm package dependencies.') from None
    messages = {
        'invalid_response_schema': 'The response schema is invalid, unsupported, or has unresolved references; no request was sent.',
        'schema_validator_unavailable': 'Local schema validation is unavailable. Install the npm package dependencies.',
        'response_schema_mismatch': 'The completed reply does not satisfy the response schema. Resume only rechecks this reply; it does not regenerate it.',
        'schema_validator_error': 'Local schema validation failed.',
    }
    if not result['ok']:
        code = result.get('code')
        if code not in messages:
            code = 'schema_validator_error'
        error = ClientError(code, messages[code])
        keyword = result.get('keyword')
        error.validation_details = {'schema_keyword': keyword} if isinstance(keyword, str) and re.fullmatch(r'[a-zA-Z]{1,64}', keyword) else {}
        raise error


@dataclass(frozen=True)
class ResponseContract:
    schema: object = None
    has_schema: bool = False

    @classmethod
    def prepare(cls, schema_file=None, timeout=10):
        if schema_file is None:
            return cls()
        try:
            file = Path(schema_file).expanduser()
            if file.stat().st_size > MAX_SCHEMA_BYTES:
                raise ValueError()
            schema = _parse(file.read_text(encoding='utf-8'))
            if not isinstance(schema, (dict, bool)):
                raise ValueError()
        except (OSError, ValueError, RecursionError):
            raise ClientError('invalid_response_schema', 'Could not load a supported JSON response schema; no request was sent.') from None
        _validator(schema, timeout=timeout)
        return cls(schema, True)

    def metadata(self):
        if not self.has_schema:
            return {'mode': 'json'}
        canonical = json.dumps(self.schema, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
        return {'mode': 'schema', 'schema_sha256': hashlib.sha256(canonical.encode()).hexdigest()}

    def prompt(self, text):
        instruction = ('\n\nResponse format requirement: Return exactly one valid JSON value. '
                       'Keep the JSON value on one line inside exactly one fenced code block tagged json. '
                       'The response must start with ```json on its own line and end with ``` on its own line. '
                       'Do not include commentary outside that block; keep JSON escape characters inside it. '
                       'Use double-quoted keys and strings. Inside a JSON string, encode every '
                       'embedded double quote as \\" and every literal backslash as \\\\. '
                       'Encode line breaks as \\n. Preserve the source text by escaping it; '
                       'do not paste raw quotation marks, backslashes, or line breaks into strings. '
                       'Use no trailing commas, NaN or Infinity.')
        example = json.dumps({'text': 'He said "open".\nPath: A\\B'}, ensure_ascii=False, separators=(',', ':'))
        instruction += '\nJSON escaping syntax example only; do not copy its keys or content: ' + example
        if self.has_schema:
            instruction += '\nThe JSON value must satisfy this JSON Schema:\n' + json.dumps(self.schema, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        return text + instruction

    def validate(self, text, timeout=10):
        body = text.strip()
        fence = re.fullmatch(r'```(?:json)?[^\S\r\n]*\r?\n([\s\S]*?)\r?\n```', body, re.IGNORECASE)
        if fence:
            body = fence.group(1)
        try:
            data = _parse(body)
        except (ValueError, RecursionError) as cause:
            error = ClientError('invalid_response_json', 'The completed reply is not strict JSON. Resume only rechecks this reply; it does not regenerate it.')
            error.validation_details = {'response_json_valid': False}
            if isinstance(cause, json.JSONDecodeError):
                error.validation_details['json_error_character'] = cause.pos
            raise error from None
        if self.has_schema:
            try:
                _validator(self.schema, data, timeout=timeout)
            except ClientError as error:
                error.validation_details = {'response_json_valid': True, 'response_schema_valid': False,
                                            **getattr(error, 'validation_details', {})}
                raise
        return data
