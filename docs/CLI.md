# CLI v0.1 — supported commands

Global options (before the subcommand):

```text
firmander [--company ID | --data-dir PATH] [--lang auto|en|sk] COMMAND
```

No implicit selection if default_company is `null`.

```text
firmander init --company ID [--data-dir PATH] [--name NAME] [--vat-payer|--no-vat-payer] [--iban IBAN --bic BIC] [--non-interactive]
firmander company add --company ID [--data-dir PATH] [--name NAME] [--non-interactive]
firmander company list [--format json]
firmander company attach --company ID --data-dir PATH
firmander company remove ID [--yes]  # unregister only, preserve files
firmander company use ID
firmander company clear-default
firmander --company ID company show [--format json]
firmander --company ID company edit
firmander --company ID company validate
firmander --company ID company status [--format json]
firmander --company ID company pause --from YYYY-MM-DD [--until YYYY-MM-DD]
firmander --company ID company resume --on YYYY-MM-DD
firmander --company ID customer add --name NAME [--id ID] [--non-interactive]
firmander --company ID customer list [--format json]
firmander --company ID customer show ID [--format json]
firmander --company ID customer edit ID
firmander config show [--format json]
```

Option `--data-dir PATH` resolves a company without registry registration, and is an alternative to `--company`. `FIRMANDER_DATA_DIR` may be used if neither explicit CLI option is provided; it overrides a saved default. It is not used when `--company` is passed. `--version` prints the version.

Error exit status: `2` invalid usage/selection, `3` invalid data, `4` conflict, `5` filesystem/YAML read error. Missing required CLI options and malformed CLI arguments produce a concise error (no Python traceback) and exit status `2`. For example, `firmander init` requires `--company ID`; use `firmander init --help` to see its options.

`--format json` produces a stable schema of ASCII-English field names and values. Machine consumers should not parse localized human-readable output.

**Not available:** `invoice new`, `invoice issue`, `invoice preview`, `peppol sync`, `accounting export`, `stats vat`. See roadmap in README.

If init identifies an existing company, interactive mode asks: edit, unregister (data kept), or cancel. `--non-interactive` rejects duplicates.
