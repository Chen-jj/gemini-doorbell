# Gemini Doorbell

A small, unofficial CLI for the installed Gemini macOS app.

## Quick start

Install the npm package on macOS:

```sh
npm install -g gemini-doorbell
gemini-doorbell --check
gemini-doorbell '你好'
gemini-doorbell --json '你好'
```

`doorbell` is also available as a shorter command. To run from a clone without installing the package:

```sh
./doorbell --check
./doorbell '你好'
./doorbell --json '你好'
printf '你好' | ./doorbell
```

No Python package installation or npm install hook is required. Node.js 18+ launches the existing native integration. On the first request, the local helper is built automatically into the user cache outside the checkout.

## Requirements

- A compatible native Gemini app on macOS, signed in with your own account.
- Python 3.9+ and Apple Command Line Tools or Xcode.
- Local Gemini data access permitted by macOS.
- Your preferred model and thinking level selected in Gemini. By default, doorbell follows the client's selection; expectation checks are opt-in.

`--check` checks local prerequisites; it does not send a model request or verify remote account eligibility.

## Configuration

```sh
./doorbell --timeout 180 --json '你好'
./doorbell --app /Applications/Gemini.app '你好'
./doorbell --config config.example.json '你好'
./doorbell --expect-model neon --expect-thinking medium '你好'
./doorbell --input prompt.txt --json
./doorbell --no-config '你好'
```

The default configuration file is `~/.config/gemini-doorbell/config.json`. Command-line options override file values. See [config.example.json](config.example.json).

| Option | Meaning |
| --- | --- |
| `--app` | Native Gemini application path |
| `--timeout` | Invocation deadline in seconds |
| `--format text\|json`, `--json` | Output format |
| `--config` | Configuration file |
| `--no-config` | Ignore the default configuration file |
| `--input` | Read a UTF-8 prompt text file, without uploading it as an attachment |
| `--version` | Show package version |
| `--expect-model` | Verify `neon`, `hydrogen`, `carbon`, or `any` |
| `--expect-thinking` | Verify `low`, `medium`, `high`, `deep`, or `any` |

The expectation options validate client settings and the completed reply. They do not change the model picker. Select the model and thinking level in Gemini before running an explicit expectation check. For a specific thinking expectation, disable automatic model selection. With no expectation options, doorbell follows your client's current selection. Model availability remains subject to your Gemini account.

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

The supported interfaces are `gemini-doorbell`, `doorbell`, and the local `./doorbell` launcher; modules beginning with `_` are private implementation details.

## Development

```sh
npm test
```

## License

The project's own source is [MIT licensed](LICENSE). Gemini remains a third-party application; its own license and applicable [Google terms](https://policies.google.com/terms) apply to client use.
