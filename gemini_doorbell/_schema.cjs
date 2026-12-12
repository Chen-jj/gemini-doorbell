// Private, local-only JSON Schema validation. Never print schema/data/error paths.
'use strict';
const fs = require('node:fs');
function validate(input) {
  let Validator;
  try {
    const dialect = input.schema && typeof input.schema === 'object' ? input.schema.$schema : undefined;
    const dialects = {
      'http://json-schema.org/draft-07/schema#': 'ajv',
      'https://json-schema.org/draft-07/schema': 'ajv',
      'https://json-schema.org/draft/2019-09/schema': 'ajv/dist/2019',
      'https://json-schema.org/draft/2020-12/schema': 'ajv/dist/2020',
    };
    if (dialect !== undefined && !Object.hasOwn(dialects, dialect)) {
      return { ok: false, code: 'invalid_response_schema' };
    }
    Validator = require(dialect === undefined ? 'ajv' : dialects[dialect]);
  } catch {
    return { ok: false, code: 'schema_validator_unavailable' };
  }
  let checker;
  try {
    const validator = new Validator({
      strict: true, strictTypes: false, strictRequired: false, strictTuples: false,
      allowUnionTypes: true, validateFormats: false, ownProperties: true,
    });
    // Synchronous compilation never fetches remote references.
    checker = validator.compile(input.schema);
  } catch {
    return { ok: false, code: 'invalid_response_schema' };
  }
  if (input.operation === 'compile') return { ok: true };
  if (input.operation !== 'validate') return { ok: false, code: 'schema_validator_error' };
  if (checker(input.data)) return { ok: true };
  const keyword = checker.errors?.[0]?.keyword;
  return { ok: false, code: 'response_schema_mismatch',
    keyword: typeof keyword === 'string' && /^[a-zA-Z]+$/.test(keyword) ? keyword : 'schema' };
}
try {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  process.stdout.write(JSON.stringify(validate(input)) + '\n');
} catch {
  process.stdout.write(JSON.stringify({ ok: false, code: 'schema_validator_error' }) + '\n');
}
