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
| `--diagnostics` | Include redacted progress in JSON output, or on stderr for text output |
| `--resume TOKEN` | Wait for an earlier request using its opaque local token, without sending another prompt |
| `--response-json` | Require strict JSON; JSON envelopes also include parsed `data` |
| `--response-schema FILE` | Require JSON validated against a local JSON Schema; implies `--response-json` |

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

`model` and `thinking` come from the completed assistant message's native model label, rather than the current picker or the requested expectation. A recognized Hydrogen middle-tier reply returns `hydrogen` and `medium`. Unrecognized labels return `unknown`; explicit expectation checks fail instead of substituting the expected value. This identifies the model reported by the client, not a backend build identifier.

Errors have a stable code and a short message, with a nonzero exit status. Without `--diagnostics`, successful JSON retains exactly the three fields above.

## Validated structured output

`--json` formats the CLI envelope and keeps the original text behavior. Opt into reply validation for a translation or Judge pipeline:

```sh
gemini-doorbell --no-config --json --response-schema judge-schema.json --timeout 120 < prompt.txt
gemini-doorbell --no-config --json --response-json --timeout 120 < prompt.txt
```

Schema mode validates the schema before sending, adds JSON/schema instructions to the prompt, and validates the completed reply locally. A successful structured envelope includes the original `response`, actual `model` / `thinking`, and parsed `data`. Consume **`data`** in the pipeline; it has already passed syntax and, when requested, schema checks:

```json
{
  "response": "{\"decision\":\"keep\",\"target_chunk_ids\":[\"s1\"],\"guidance\":\"\",\"reason\":\"Translation is correct.\"}",
  "model": "hydrogen",
  "thinking": "medium",
  "data": {"decision":"keep","target_chunk_ids":["s1"],"guidance":"","reason":"Translation is correct."}
}
```

Without `--json`, structured mode prints only the normalized JSON value. Ordinary text and `--json` calls retain their existing output and do not invoke the schema validator.

JSON parsing accepts whitespace or one whole `json`/unlabelled Markdown fence. It rejects surrounding prose, trailing commas, duplicate object keys and nonfinite numbers. It does not repair malformed JSON or silently extract one object from a larger reply. Invalid JSON returns `invalid_response_json`; valid JSON failing the schema returns `response_schema_mismatch`. Neither error returns `data` or response content. `--diagnostics` can report validity flags, a character offset, or the failed schema keyword without disclosing values or property paths.

Schema validation uses the npm dependency Ajv. An undeclared draft uses Draft 7; declared Draft 7, 2019-09 and 2020-12 are supported. This includes `required`, `additionalProperties`, `enum`, arrays, `anyOf` and `null`. Formats are treated as annotations. Unknown keywords, invalid schemas and unresolved references fail before submission; remote references are never fetched. A schema file may contain up to 128 KiB, and the complete augmented prompt remains subject to the encoded URI transport limit.

This is local enforcement: a successful exit guarantees validated data, while a model reply with invalid content produces a nonzero exit. **No automatic correction request or retry is sent.** Format failures and timeouts after handoff include `error.resume_token`. Resume with the same structured options and an equivalent schema:

```sh
gemini-doorbell --no-config --json --response-schema judge-schema.json --resume "$token" --timeout 120
```

Recovery only reads and revalidates the original reply. A completed malformed reply will still fail; changing it requires a deliberate new request. Missing or changed original response options return `response_contract_mismatch`. Receipts store only the response mode and schema fingerprint, without schema text or conversation content. Raw replies from an older/plain request may also be checked by explicitly adding structured options to `--resume`.

### Native constraints and a bounded retry policy

The supported native URL interface has no verified schema-constrained decoding control. Gemini API structured-output options belong to the API interface. In native acceptance on client 1.153.4.1690, adding `response_mime_type` / `response_json_schema` or the camel-case alternatives to a synthetic native URL did not prevent a plain `NOT_JSON` reply. Binary protocol names alone do not establish a usable native option. Doorbell therefore promises local validation, rather than guaranteed valid first-generation output.

Judge explanations are particularly sensitive to copied English quotes and backslashes. Plain JSON synthetic Judge replies lost the required escaping; stronger escaping instructions alone did not fix the samples. A `json` code-block response preserved the escaping and passed validation. Structured generation now requests one JSON code block with explicit escaping rules and a correctly serialized example for quotes, line breaks and a path such as `A\\B`. The CLI removes the outer fence and strictly validates the value. JSON text output remains normalized, while envelope consumers should use `data`; `response` retains the native text and may contain the fence. This formatting measure is not constrained decoding. Unescaped quotes can be ambiguous, so Doorbell does not silently guess how to repair them.

Use a caller-owned job lock, store its attempt count and current opaque token, and accept at most one validated result. Apply this policy with `--diagnostics`:

| Result | Action |
| --- | --- |
| Success with validated `data` | Check business rules such as subtitle IDs, then finish the job once |
| Timeout or uncertain dispatch | Query the same token with `--resume`; do not submit a new prompt while completion is unknown |
| `invalid_response_json` and `assistant_state: complete` | Fail the job, or explicitly authorize **one** fresh corrective request using the original input/schema and stronger escaping instructions |
| Corrective request times out | Resume that corrective request's token, never the earlier request or another fresh submission |
| Corrective request also fails | Stop and retain the attempt records for manual handling |
| Schema/business mismatch, unavailable records, or other errors | Stop; avoid treating these as permission for a format retry |

The one corrective request consumes another model request and may produce a different judgment. The caller must keep the original input, use the same schema, and impose an overall deadline. Doorbell does not retain prompt text for reconstructing a retry and does not implement an automatic retry loop. If valid JSON on every first request is a hard requirement, the current native interface does not meet it.

## Pipeline diagnostics and timeout recovery

```sh
printf '%s' 'Translate into Chinese: The door is open. Reply with only the translation.' \
  | gemini-doorbell --no-config --json --diagnostics --timeout 90
```

Diagnostics contain only progress flags, a client version and elapsed seconds. They exclude prompts, replies, native account/conversation identifiers, paths and stack traces. The reply itself remains in `response` on success.

| Diagnostic | Meaning |
| --- | --- |
| `submission: not_attempted` | No prompt handoff was attempted |
| `submission: unknown` | Prompt handoff was attempted, but dispatch could not be confirmed |
| `submission: dispatched` | macOS accepted the handoff; this alone does not prove server acceptance |
| `user_message_matched` | The exact prompt was found in a new native user record |
| `assistant_reply_found` | An assistant message followed that user message in the same conversation |
| `assistant_state` | `not_observed`, `generating`, `unknown`, `aborted`, or `complete` |

When a dispatched request times out, JSON includes `error.resume_token`. Save that opaque token and query the original request:

```sh
gemini-doorbell --no-config --json --diagnostics --resume "$token" --timeout 180
```

`--resume` reads local records and waits for completion; it never opens a new conversation or submits a prompt. It accepts no prompt argument or `--input`. Repeated recovery queries are safe. The original user record is pinned once matched, so a later identical prompt cannot replace it. The model/thinking expectation options apply to the recovered reply, without checking the current picker.

The CLI never automatically resends a timed-out request. If recovery also times out, retain the token and query again or inspect Gemini. An unmatched request with uncertain dispatch does not prove that generation never happened. Receipts require the same macOS user, Gemini account and runtime cache; clearing the cache removes recovery tokens. Requests made with version 0.1.0 have no receipt and require checking Gemini manually.

Receipts stay outside the checkout with private file permissions. They contain fingerprints and numeric record cursors, without prompt/reply text, credentials, or native conversation identifiers. Text-mode errors also print a resume token when one is available.

## Prompt length and structured replies

stdin and `--input` both carry UTF-8 prompt text through the native URL handoff. Spaces use `%20`; literal `+`, `%`, `&`, quotes, newlines and Unicode are percent-encoded to preserve the exact prompt. No truncation is applied.

The supported transport limit is **131,072 bytes (128 KiB) for the entire encoded URI**, including the scheme, query keys and action. Larger requests return `prompt_too_large` before opening Gemini or submitting a prompt. This is an explicit Doorbell transport bound, not a model context or output-token limit. Unicode, spaces and JSON punctuation expand during URL encoding, so source-file size is not the encoded size.

By default, Doorbell returns the complete assistant text. Use `--response-schema` to parse and validate model JSON before success, then check business rules such as expected subtitle IDs in `data`. Model context size, output length and first-attempt schema adherence depend on the selected client model/account; reduce subtitle batches if those validations fail.

Native acceptance on 2026-12-12 used Gemini 1.153.4.1690, Hydrogen, a fresh clone and an npm tarball installed into an external temporary prefix. All completed replies reported `hydrogen` / `medium`:

| Synthetic request | Encoded URI bytes | Response UTF-8 bytes | Observed time |
| --- | ---: | ---: | ---: |
| Short translation | 135 | 12 | 6.367 s |
| Schema and two subtitles, including special characters | 955 | 130 | 6.351 s |
| Schema, context padding and 100 subtitles | 46,080 | 4,095 | 9.884 s |
| Schema and two subtitles at the transport bound | 131,072 | 130 | 7.878 s |

The subtitle responses passed strict JSON parsing, required-field checks and exact ID/order validation. A 131,073-byte request was rejected before native submission. A separate 100-subtitle request timed out at 3.004 seconds, then recovery returned its 4,095-byte completed reply in 6.224 seconds; a repeated recovery took 0.154 seconds. These samples verify the transport bound and a 100-subtitle structured reply; they do not establish Gemini's maximum model context or maximum reply length. Timings vary with client and service conditions.

## Local data and compatibility

Generation uses your installed Gemini client and its existing sign-in. This program reads local client data only when the operating system permits it. It does not distribute account credentials, client binaries, conversations, or runtime records. Review the source before allowing any tool access to local client data.

No prompt, reply, or local account details are written into the checkout by default. Treat redirected output as personal data. Runtime build files stay in the user cache.

The adapter uses native client behavior that can change between releases. Integration acceptance targets Apple Silicon, Gemini **1.153.4.1690**, and Hydrogen with a middle-tier thinking label. Other architectures, model/locale combinations, and future client releases require validation.

The supported interfaces are `gemini-doorbell`, `doorbell`, and the local `./doorbell` launcher; modules beginning with `_` are private implementation details.

## Development

For a clone, install development dependencies into an external prefix; npm-installed commands already include their schema dependency. Keep installation products outside the checkout:

```sh
mkdir -p /private/tmp/doorbell-test-deps
cp package.json package-lock.json /private/tmp/doorbell-test-deps/
npm ci --prefix /private/tmp/doorbell-test-deps --ignore-scripts --no-audit --no-fund
NODE_PATH=/private/tmp/doorbell-test-deps/node_modules npm test
```

The same `NODE_PATH` makes `./doorbell --response-schema` available from a clone. `--response-json` alone needs no schema dependency.

Run opt-in real acceptance from a fresh clone, with the selected Gemini model set to Hydrogen and middle-tier thinking. It sends synthetic translation requests through the public commands and checks strict JSON, 100 subtitle IDs, encoded transport lengths, timeout recovery, and repeated recovery:

```sh
npm run test:live -- --output /private/tmp/doorbell-live-acceptance
```

Pass repeated `--command` paths to also test `gemini-doorbell` / `doorbell` installed from an npm tarball into a temporary prefix. Keep the tarball, prefix and acceptance directory outside the checkout. The evidence directory contains live synthetic responses; the console reports only progress and validation summaries. Contract checks in `npm test` use synthetic native records and never call Gemini.

The smaller structured acceptance checks the synthetic Judge schema, `anyOf`/`null`, and a rejected structured reply followed by read-only recovery:

```sh
NODE_PATH=/private/tmp/doorbell-test-deps/node_modules npm run test:structured-live -- --output /private/tmp/doorbell-structured-acceptance
```

## License

The project's own source is [MIT licensed](LICENSE). Gemini remains a third-party application; its own license and applicable [Google terms](https://policies.google.com/terms) apply to client use.
