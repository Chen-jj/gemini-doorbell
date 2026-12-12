"""The only supported public interface."""
import argparse
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import sys
import time


class UsageError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError('Invalid arguments. Run doorbell --help for usage.')


@dataclass(frozen=True)
class Settings:
    app: Path
    timeout: float
    format: str
    expect_model: str
    expect_thinking: str


DEFAULTS = {'app': '/Applications/Gemini.app', 'timeout': 120, 'format': 'text',
            'expect_model': 'any', 'expect_thinking': 'any'}
MODELS = ('neon', 'hydrogen', 'carbon', 'any')
THINKING = ('low', 'medium', 'high', 'deep', 'any')


def _settings(arguments):
    values = dict(DEFAULTS)
    default_file = Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'gemini-doorbell/config.json'
    file = Path(arguments.config).expanduser() if arguments.config else default_file
    if arguments.no_config and arguments.config:
        raise UsageError('--no-config and --config cannot be used together.')
    if not arguments.no_config and (arguments.config or file.exists()):
        try:
            data = json.loads(file.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or set(data) - set(DEFAULTS):
                raise ValueError()
            values.update(data)
        except Exception:
            raise UsageError('Could not load the configuration. Check its JSON and supported keys.')
    for key in DEFAULTS:
        value = getattr(arguments, key, None)
        if value is not None:
            values[key] = value
    if arguments.json:
        values['format'] = 'json'
    try:
        if not isinstance(values['app'], str) or not values['app'].strip():
            raise ValueError()
        timeout = values['timeout']
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 3600:
            raise ValueError()
        if values['format'] not in ('text', 'json') or values['expect_model'] not in MODELS or values['expect_thinking'] not in THINKING:
            raise ValueError()
        return Settings(Path(values['app']).expanduser(), float(timeout), values['format'],
                        values['expect_model'], values['expect_thinking'])
    except (ValueError, TypeError):
        raise UsageError('Invalid configuration value. See config.example.json and doorbell --help.')


def _parser():
    parser = Parser(prog='doorbell', description='Talk to the installed Gemini desktop client.')
    parser.add_argument('prompt', nargs='?', help='Prompt text, or read it from standard input')
    parser.add_argument('--input', help='Read UTF-8 prompt text from a file; this is not an attachment upload')
    parser.add_argument('--app', help='Gemini application path')
    parser.add_argument('--timeout', type=float, help='Deadline in seconds (default: 120)')
    parser.add_argument('--format', choices=('text', 'json'), help='Output format (default: text)')
    parser.add_argument('--json', action='store_true', help='Shortcut for --format json')
    parser.add_argument('--config', help='JSON configuration file')
    parser.add_argument('--no-config', action='store_true', help='Ignore the default configuration file')
    try:
        version = json.loads(Path(__file__).resolve().parents[1].joinpath('package.json').read_text())['version']
    except Exception:
        version = 'development'
    parser.add_argument('--version', action='version', version='gemini-doorbell ' + version)
    parser.add_argument('--expect-model', choices=MODELS, help='Optionally validate the reply model; does not switch the client (default: any)')
    parser.add_argument('--expect-thinking', choices=THINKING, help='Optionally validate the thinking level; does not switch the client (default: any)')
    parser.add_argument('--check', action='store_true', help='Check local prerequisites without sending a prompt')
    parser.add_argument('--diagnostics', action='store_true', help='Include redacted request progress; no prompt or native identifiers')
    parser.add_argument('--resume', metavar='TOKEN', help='Read a previous request using its opaque token; never submits a prompt')
    parser.add_argument('--response-json', action='store_true', help='Require a strict JSON reply; --json also includes parsed data')
    parser.add_argument('--response-schema', metavar='FILE', help='Require a JSON reply validated against a local JSON Schema file')
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    settings = None
    arguments = None
    diagnostics = None
    resume_token = None
    options = argv[:argv.index('--')] if '--' in argv else argv
    json_output = ('--json' in options or '--format=json' in options
                   or any(options[index:index + 2] == ['--format', 'json'] for index in range(len(options))))
    try:
        arguments = _parser().parse_args(argv)
        settings = _settings(arguments)
        json_output = settings.format == 'json'
        from ._engine import ClientError, ask, check
        structured = arguments.response_json or arguments.response_schema is not None
        if arguments.check:
            if arguments.prompt is not None or arguments.input is not None or arguments.resume is not None or structured:
                raise UsageError('--check does not accept prompt input.')
            result = check(settings)
            ready = all(result.values())
            if json_output:
                print(json.dumps({'ready': ready, 'checks': result}))
            else:
                for name, passed in result.items():
                    print(name.replace('_', ' ') + ': ' + ('ready' if passed else 'not ready'))
            return 0 if ready else 1
        if arguments.resume is not None:
            if arguments.prompt is not None or arguments.input is not None:
                raise UsageError('--resume does not accept a prompt or --input.')
            prompt = None
        elif arguments.input is not None:
            if arguments.prompt is not None:
                raise UsageError('Use a prompt argument or --input, not both.')
            try:
                prompt = Path(arguments.input).expanduser().read_text(encoding='utf-8').removesuffix('\n')
            except Exception:
                raise UsageError('Could not read the input file as UTF-8 prompt text.')
        elif arguments.prompt is None:
            if sys.stdin.isatty():
                raise UsageError('Provide a prompt argument or pipe a prompt through standard input.')
            prompt = sys.stdin.read().removesuffix('\n')
        else:
            prompt = arguments.prompt
        if prompt is not None and not prompt.strip():
            raise UsageError('A nonempty prompt is required.')
        data = None
        if structured:
            from ._structured import ResponseContract
            deadline = time.monotonic() + settings.timeout

            def remaining():
                value = deadline - time.monotonic()
                if value <= 0:
                    raise ClientError('timeout', 'Structured response processing timed out; resume an existing request before resubmitting.')
                return value

            contract = ResponseContract.prepare(arguments.response_schema, timeout=min(10, remaining()))
            request_prompt = None if arguments.resume is not None else contract.prompt(prompt)
            reply = ask(request_prompt, replace(settings, timeout=remaining()), resume_token=arguments.resume,
                        response_contract=contract.metadata())
            try:
                data = contract.validate(reply.response, timeout=min(10, remaining()))
            except ClientError as error:
                error.resume_token = getattr(reply, 'resume_token', None)
                error.diagnostics = {**(reply.diagnostics or {}), **getattr(error, 'validation_details', {})}
                raise
            if arguments.diagnostics:
                reply_diagnostics = {**(reply.diagnostics or {}), 'response_json_valid': True}
                if contract.has_schema:
                    reply_diagnostics['response_schema_valid'] = True
        else:
            reply = ask(prompt, settings, resume_token=arguments.resume)
        if json_output:
            output = {'response': reply.response, 'model': reply.model, 'thinking': reply.thinking}
            if structured:
                output['data'] = data
            if arguments.diagnostics:
                output['diagnostics'] = reply_diagnostics if structured else reply.diagnostics
            print(json.dumps(output, ensure_ascii=False))
        else:
            print(json.dumps(data, ensure_ascii=False, allow_nan=False) if structured else reply.response)
            if arguments.diagnostics:
                print(json.dumps({'diagnostics': reply_diagnostics if structured else reply.diagnostics}), file=sys.stderr)
        return 0
    except UsageError as error:
        code, message, status = 'invalid_configuration', str(error), 2
    except Exception as error:
        from ._engine import ClientError
        if isinstance(error, ClientError):
            code, message = error.code, str(error)
            diagnostics, resume_token = error.diagnostics, error.resume_token
        else:
            code, message = 'local_client_error', 'The local Gemini request failed. Check the client and local prerequisites.'
        status = 2 if code == 'invalid_response_schema' else 1
    if json_output:
        output = {'error': {'code': code, 'message': message}}
        if resume_token:
            output['error']['resume_token'] = resume_token
        if arguments is not None and arguments.diagnostics and diagnostics is not None:
            output['diagnostics'] = diagnostics
        print(json.dumps(output))
    else:
        print('doorbell: ' + message, file=sys.stderr)
        if resume_token:
            print('Resume token: ' + resume_token, file=sys.stderr)
        if arguments is not None and arguments.diagnostics and diagnostics is not None:
            print(json.dumps({'diagnostics': diagnostics}), file=sys.stderr)
    return status
