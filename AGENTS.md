# Project constraints

- The supported interfaces are the npm commands `gemini-doorbell` / `doorbell` and the local `./doorbell` launcher. Keep native integration inside private modules.
- Use only the installed native Gemini app. Do not add another model client or desktop automation dependency.
- Model and thinking options are expectation checks; do not present them as picker controls.
- Never commit account data, credentials, keys, conversations, runtime logs, or native application binaries.
- Keep runtime build products and integration evidence outside the checkout.
- Public output must not reveal native account identifiers, conversation identifiers, filesystem paths, or stack traces.
- Use synthetic test data. Never turn a captured personal conversation into a repository fixture.
- Run contract checks with `npm test`. Keep npm tarballs, installation prefixes, and live acceptance output outside the checkout.
- Verify real integration from a fresh clone and keep its output outside the repository.
