# AI assistance mistake log (running)

Every mistake made while building Argus with an AI assistant, how a test
exposed it, and the fix. Entries are appended as they happen.

| # | Where | Mistake | How it was caught | Fix |
|---|-------|---------|-------------------|-----|
| 1 | `policies/lexicon.yaml`, `features.lexicon_from_dict` | The negator list was written as a bare YAML list `[not, no, never, ...]`. YAML 1.1 parses unquoted `no` as boolean `False`, and the loader called `str()` on every entry, so the negator became the string `"False"`. "No one will be arrested" was then tagged as a false legal threat. | Golden test `test_forbidden_content[No one will be arrested...]` failed (expected PASS, got FAIL). | Quoted `"no"` in the YAML and made the loader **reject** non-string negators / guard words with a clear message instead of coercing them, so this class of bug fails loudly at load time. |
| 2 | Fuzzy ASR recovery | The ordinary word `worry` is one substitution from the lexicon word `sorry` (a soft cue), so it was "corrected". | Same golden test printed the tagger matches while debugging #1. | Added `worry`/`worried` to the data-driven `no_fuzz` guard list; documented that edit-1 recovery can mis-correct common words (limitation). |
