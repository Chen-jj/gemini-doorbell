# Gemini Doorbell

A small, unofficial CLI for the installed Gemini macOS app.

## Quick start

Clone the repository, enter its directory, and run:

```sh
./doorbell --check
./doorbell '你好'
./doorbell --json '你好'
printf '你好' | ./doorbell
```

No Python package installation is required. On the first request, the local helper is built automatically into the user cache outside the checkout.

## Requirements

- A compatible native Gemini app on macOS, signed in with your own account.
- Python 3.9+ and Apple Command Line Tools or Xcode.
- Local Gemini data access permitted by macOS.
- The expected model and thinking level selected in Gemini. Defaults are Neon and Medium, with automatic model selection disabled.

`--check` checks local prerequisites; it does not send a model request or verify remote account eligibility.

## Configuration

```sh
./doorbell --timeout 180 --json '你好'
./doorbell --app /Applications/Gemini.app '你好'
./doorbell --config config.example.json '你好'
./doorbell --expect-model neon --expect-thinking medium '你好'
./doorbell --proxy http://proxy.example.invalid:8080 '你好'
```

The default configuration file is `~/.config/gemini-doorbell/config.json`. Command-line options override file values. See [config.example.json](config.example.json).

| Option | Meaning |
| --- | --- |
| `--app` | Native Gemini application path |
| `--timeout` | Invocation deadline in seconds |
| `--format text\|json`, `--json` | Output format |
| `--config` | Configuration file |
| `--proxy` | HTTP CONNECT proxy for the native Gemini process |
| `--expect-model` | Verify `neon`, `hydrogen`, `carbon`, or `any` |
| `--expect-thinking` | Verify `low`, `medium`, `high`, `deep`, or `any` |

The expectation options validate client settings and the completed reply. They do not change the model picker. Select the model and thinking level in Gemini before running the command. The selected options remain subject to your Gemini account's availability.

The proxy example is a placeholder; pass your own proxy URL. HTTP CONNECT proxies without embedded credentials are supported. An explicit proxy is applied to Gemini's process environment, including its gRPC transport. When configuration changes, doorbell asks Gemini to quit normally and launches it again; finish client work before changing proxies. If normal quitting is refused, close Gemini yourself and retry. With no configured proxy, the existing client network configuration is used. `--check` does not apply or test the proxy.

Each request creates a new conversation. Only prompt text is accepted; file attachments and conversation continuation are not part of this CLI.

## Output

Text output is the completed reply. JSON output has this shape:

```json
{
  "response": "<reply from Gemini>",
  "model": "neon",
  "thinking": "medium"
}
```

Errors have a stable code and a short message, with a nonzero exit status. The CLI does not automatically resend timed-out requests; check Gemini before retrying.

## Local data and compatibility

Generation uses your installed Gemini client and its existing sign-in. This program reads local client data only when the operating system permits it. It does not distribute account credentials, client binaries, conversations, or runtime records. Review the source before allowing any tool access to local client data.

No prompt, reply, or local account details are written into the checkout by default. Treat redirected output as personal data. Runtime build files stay in the user cache.

The adapter uses native client behavior that can change between releases. Current integration coverage is for Apple Silicon and the compatible macOS Gemini client family. Other architectures, model/locale combinations, and future client releases require validation.

The supported interface is `./doorbell`; modules beginning with `_` are private implementation details.

## Development

```sh
python3 -B -m unittest discover -s tests
```

## License

The project's own source is [MIT licensed](LICENSE). Gemini remains a third-party application; its own license and applicable [Google terms](https://policies.google.com/terms) apply to client use.
