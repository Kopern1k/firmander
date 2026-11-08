# CLI v0.1 — supported commands

Global options (before the subcommand):

```text
firmander [--company ID | --data-dir PATH] [--lang auto|en|sk] COMMAND
```

Company selection order: explicit `--company`/`--data-dir` (or `FIRMANDER_DATA_DIR`),
saved `default_company`, then the **sole registered company** when exactly one exists.
The one-company fallback does **not** persist `default_company`. With two or
more registered companies and no saved default, the command fails with
`COMPANY_REQUIRED` and points to `firmander company select`. No interactive
prompt appears unexpectedly in automation.

```text
firmander init --company ID [--data-dir PATH] [--name NAME] [--vat-payer|--no-vat-payer] [--iban IBAN --bic BIC] [--new] [--non-interactive]
firmander company add --company ID [--data-dir PATH] [--name NAME] [--non-interactive]
firmander company list [--format json]
firmander company attach --company ID --data-dir PATH
firmander company remove ID [--yes] [--replace-archive]  # move data root to <root>.del
firmander company restore --company ID [--data-dir PATH]  # restore <root>.del
firmander company select [ID] [--simple]  # arrow-key menu, or numbered fallback
firmander company use ID                # older noninteractive spelling
firmander company clear-default
firmander --company ID company show [--format json]
firmander --company ID company edit
firmander --company ID company validate
firmander --company ID company status [--format json]
firmander --company ID company pause --from YYYY-MM-DD [--until YYYY-MM-DD]
firmander --company ID company resume --on YYYY-MM-DD
firmander --company ID customer add [--name NAME] [--id ID] [--non-interactive]
firmander --company ID customer list [--format json]
firmander --company ID customer show ID [--format json]
firmander --company ID customer edit ID
firmander config show [--format json]
```

`company select` chooses and stores a default in the XDG config. On an interactive
Linux TTY with a usable `TERM`, use ↑/↓ and Enter; Esc or `q` cancel without
changing the default. `*` indicates the previously saved default and `>` marks
the highlighted row. `--simple` offers a numbered menu without curses. On
non-TTY input the numbered menu is used; for scripts prefer `company select ID`
or the older `company use ID`. `company list` shows `*` next to the effective
company (saved default or sole registered company). JSON output retains its
previous `default` field, which signifies **only a persisted** selection.

Option `--data-dir PATH` resolves a company without registry registration, and is an alternative to `--company`. `FIRMANDER_DATA_DIR` may be used if neither explicit CLI option is provided; it overrides a saved default. It is not used when `--company` is passed. `--version` prints the version.

Error exit status: `2` invalid usage/selection, `3` invalid data, `4` conflict, `5` filesystem/YAML read error, `130` user interruption of an interactive prompt. Missing required CLI options and malformed CLI arguments produce a concise error (no Python traceback) and exit status `2`. For example, `firmander init` requires `--company ID`; use `firmander init --help` to see its options.

`--format json` produces a stable schema of ASCII-English field names and values. Machine consumers should not parse localized human-readable output.

**Not available:** `invoice new`, `invoice issue`, `invoice preview`, `peppol sync`, `accounting export`, `stats vat`. See roadmap in README.

If init identifies an active company, interactive mode asks: edit, archive/remove (renames the whole directory to `.del`), or cancel. If init finds a `.del` archive for that alias/path, it asks: attach/restore, create new, or cancel. `--non-interactive` rejects the ambiguity with `COMPANY_ARCHIVED`; use `--new` to create a fresh company while retaining the old `.del`, or `company restore` to recover it. When a previous `.del` exists, removing the fresh company cannot overwrite it without a separate explicit confirmation; scripted replacement requires BOTH `--yes --replace-archive`. This permanently deletes the old `.del` archive. `archived_companies` in global config retains original custom paths; the active `companies` list excludes archived entities. This is not an independent backup.

## Company onboarding and field validation

Country is **always the first question** for interactive `init` (default `SK`).
Enter `?` to list common country codes and select, for example, `DE`. The `init`
command intentionally has **no `--country` flag**. The command language is
selected independently from the company country:

```bash
firmander --lang sk init --company moja_sro
firmander --lang en init --company firma_de
# At the first prompt, enter DE (or ? to list common countries).
firmander --lang sk company list
```

`--lang auto` uses the system's `LC_ALL`, `LC_MESSAGES` or `LANG` locale,
falling back to English when no message catalog is available.  To check
translations irrespective of the machine's locale, always pass `--lang sk`.

For interactive onboarding, an invalid entry prints a concise error immediately
and repeats the *same question*. No existing company is written until all fields
validate. The `--from` YAML/JSON and `--non-interactive` paths use the same core
validators and fail without writing on an invalid value. Empty optional IDs and
bank details are permitted; completeness is separately reported by
`firmander --company ID company validate`.

Validation available offline for **SK**: IČO (8 digits and weighted check digit),
DIČ (10 digits, format only), IČ DPH (`SK` + 10 digits, format only),
PSČ (5 digits), IBAN (ISO MOD 97 and country length), BIC/SWIFT (8/11 characters).
For other countries the company identifiers have no country-specific validators
yet; IBAN/BIC can still be validated. Passing checks cannot prove the business
exists, owns the bank account, or is currently registered for VAT. VIES and SK
registry lookups are separate future online validation features.

To initialize a company without prompts and without relying on the `SK` legacy
default, put the desired country in the input file:

```bash
firmander init --company firma_de --from company-de.yaml --non-interactive
```

The interactive country list displays common examples, not a guarantee that
country-specific identifier checks exist. Currently SK identifiers have special
checks; general IBAN/BIC validators work across countries.

## Customer creation and country-specific checks

`firmander --company sro customer add` asks for **customer country first**,
independently of the issuing company. Use `?` for common ISO country codes.
Interactive prompts validate IČO, DIČ, IČ DPH and PSČ immediately and retry
the incorrect field; `--from` YAML/JSON and `customer edit` validate through the
same Pydantic model. The optional customer `identifiers.tax_id` field is stored
when provided interactively or by YAML/JSON.

Existing scripted flags remain supported with `--non-interactive`. Country
`--country` is accepted there only, not for interactive creation. There is no
new `--dic` CLI flag: prefer `--from` for structured import. Checks for SK
identifiers are currently offline format/check-digit checks, *not* business
registration or VIES checks. For other countries, national identifier rules
are not yet implemented; basic country and postal code validation applies.


## Contact and registry questions (v0.1.0a8)

Interactive `init` asks for optional phone and email, then portable business
registration fields (register name, court/authority, section/type, file/entry
number). Country-specific labels are provided for SK, CZ, DE and AT. The
`customer add` wizard also asks for optional phone and email. Phones require an
international `+` prefix, and invalid values are re-prompted immediately.

For scripted workflows, set `company.contact`, `company.registration` or
`contact` under a customer in a `--from` YAML/JSON file. Existing CLI field
flags are not expanded for every additional data-model property. Imported
contacts receive the same validation and normalized storage as typed contacts.
All existing documents without these optional fields remain valid.

## Interrupting an interactive command

Press **Ctrl+C** at an interactive question to cancel the command. The CLI
prints `Operation cancelled.` (Slovak: `Operácia bola zrušená.`) instead of a
Python/Rich traceback and exits with status `130`. **Ctrl+D** on a prompt also
produces a clean cancellation; Typer normalizes terminal EOF to the same
`Abort` exception. A cancellation before confirmation never archives or
replaces the company data. Existing files are never deleted merely because an
interactive prompt is interrupted.


## Invoice core (v0.1.0a11)

```
firmander --company sro invoice numbering --year 2026 [--format json]
firmander --company sro invoice new [--from input.yaml|input.json|-]
firmander --company sro invoice show [--format json]
firmander --company sro invoice check [--format json]
firmander --company sro invoice edit [--from input.yaml|input.json|-]
firmander --company sro invoice cancel [--yes]
firmander --company sro invoice issue [--yes] # LOCAL YAML ONLY
firmander --company sro invoice list [--format json]
```

The number is provisional while in `draft`, final when `issue` succeeds.
`invoice issue` creates a local record and explicitly DOES NOT create an
UBL/Peppol document or send anything externally.
Configure per-year numbering in `company.yaml`; see `DATA_MODEL.md`.

## Interactive invoicing and reusable services (v0.1.0a14)

```bash
firmander invoice new               # customer checked first; missing ID offers creation
firmander service add               # interactive service template
firmander service add --from template.yaml
firmander service list [--format json]
firmander service show SERVICE_ID [--format json]
firmander service edit SERVICE_ID   # uses $EDITOR
```

Invoice issue date defaults to today. Supply date defaults to the **last day
of the previous calendar month relative to the chosen issue date**; due date
defaults to issue date + company `invoicing.due_days`. Dates are editable.

At the line description prompt, `?` shows the company-local service catalog.
A catalog ID (or list number) selects a description/unit/price/VAT default.
At the unit prompt, `?` shows typical units; other text is accepted.
After each item, `[a]` adds, `[e]` edits, `[d]` deletes, `[f]` finishes.
A review shows each net line amount and invoice totals before draft creation.
Core checks still apply; this does **not** imply statutory VAT validation.
