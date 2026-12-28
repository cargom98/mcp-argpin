# Changelog

## Unreleased

- `inspect --web` opens a local page where you can browse servers and tools, use suggestions, and save pins after you confirm them. Text and JSON inspect stay the same.

## 0.1.0

First usable version.

- `inspect` reads an existing `mcp.json`, connects to local stdio servers, and lists tool arguments. It can suggest names that usually scope a call. It never pins a value.
- Pin files store scope values such as `owner` and `repo`. Secret-looking names and values are refused. Secret injection is out of scope.
- `wrap` rewrites each selected stdio server so the client starts `mcp-argpin serve`. `unwrap` restores the original file from the profile.
- The proxy removes pinned arguments from `tools/list` schemas, including `required`. On `tools/call`, a caller-supplied value for a pinned name is dropped and the pinned value is inserted.
- Undeclared top-level keys are rejected. Nested pins are out of scope.
- Overwrite events are logged without argument values.
