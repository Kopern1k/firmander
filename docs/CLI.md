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

**Not available:** `peppol sync`, `accounting export`, `stats vat`. `invoice preview` generates a marked draft PDF and `invoice issue` creates a local PDF plus immutable YAML, but neither performs legal/UBL validation or Peppol delivery. See roadmap in README.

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
firmander invoice numbering [--year 2026] [--format json]  # current year if omitted
firmander invoice numbering 2026                        # CLI shorthand
firmander invoice numbering set --year 2026 --number-format '2026/{NNNN}' --first-number 43
firmander invoice numbering setup                       # interactive wizard (format + first number)
firmander invoice numbering edit                        # $EDITOR + confirm renumber of active draft
firmander info [--format json]                           # config paths + counts per year
firmander --data-dir                                    # display selected path + usage, exit 2
firmander --company sro invoice new [--from input.yaml|input.json|-]
firmander --company sro invoice show [--format json]
firmander --company sro invoice check [--format table|json]
firmander --company sro invoice edit [--from input.yaml|input.json|-]
firmander --company sro invoice cancel [--yes]
firmander --company sro invoice issue [--yes] # LOCAL YAML ONLY
firmander --company sro invoice list [--status all|draft|issued] [--format json]
```

The number is provisional while in `draft`, final when `issue` succeeds.
`invoice issue` creates a local record and explicitly DOES NOT create an
UBL/Peppol document or send anything externally.
Configure per-year numbering in `<company-data-dir>/company.yaml` under
`invoicing.numbering`; see `DATA_MODEL.md`. The internal
`numbering/issued.yaml` records issued sequences and must not be edited.
`--data-dir PATH` is a per-command data-root selector, not a way to persist a
new default. `company select` persists the default company.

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
At the unit prompt, `?` shows numbered units; new text codes can be
used once or saved to a company-local list after confirmation.
After each item, `[a]` adds, `[e]` edits, `[d]` deletes, `[f]` finishes.
A review shows each net line amount and invoice totals before draft creation.
Core checks still apply; this does **not** imply statutory VAT validation.

## Customer ID normalisation (v0.1.0a15)

The invoice wizard explains that capital letters become lowercase and whitespace
becomes `_`. Conversion happens before looking up a customer, so `Company`
finds `company.yaml`. Invalid IDs (path separators, unsupported punctuation,
too-short or too-long IDs) are rejected before invoice dates/items are prompted.
`customer add --id` and YAML/JSON `id` use the same canonicalization; all
persisted IDs remain lowercase.

## First-invoice numbering and draft changes (v0.1.0a18)

In an interactive terminal, `invoice new` asks about numbering for the first
invoice in a year without explicit configuration, after the issue date has
been entered and before the items. Selecting the Firmander preset or your own
format and the first sequence number is optional; the currently configured
default can be retained. Piped/scripted inputs and `--from` remain free of
surprise interactive questions.

With an active draft, `invoice numbering setup` or `invoice numbering edit`
shows both the old and proposed provisional number. `n` leaves config and
draft unchanged. `y` authorizes moving the draft YAML filename and rewriting
its provisional number; issuing then requires no further renumber approval.
Previously issued numbers are immutable. A journal in `.firmander/` allows
replay of an approved change after a failed/interrupted write. Scripted
`invoice numbering set` does not renumber existing drafts automatically.

## Draft discovery and new-invoice preflight (v0.1.0a19)

`invoice list` includes the active draft by default (before issued invoices).
Rows contain a stable `status` (`draft` or `issued`) and `provisional` flag.
Filters `--status draft` and `--status issued` work with table and JSON output.

`invoice new` checks for an active draft **before the customer prompt**.
On finding one, it shows the invoice number, customer ID and issue date,
then offers `[s]` show, `[e]` edit, `[i]` issue, `[r]` remove and start new
(with separate explicit confirmation), or `[c]` cancel (default, no change).
When called with `--from`, it aborts immediately with `DRAFT_EXISTS` and
prints the active invoice number instead of displaying prompts.
The one-active-draft-per-company limit remains in effect.


Interaktívny výber zákazníka pri `invoice new` uprednostňuje obchodné meno:
`?` zobrazí číslovaný zoznam mien, vyberať možno číslom, celým menom
alebo stabilným ID. Nejednoznačné rovnaké obchodné mená vyžadujú
výber podľa čísla/ID; existujúce YAML ID sa nikdy nepremenuje.


## Invoice units and manual price calculations (v0.1.0a22)

```bash
firmander unit list
firmander invoice new
firmander service add
```

`Unit (? = list)` supports `?` (numbered choices), an existing unit code, or
new text codes. For unknown text codes the CLI asks before adding them to
`<root>/units.yaml`, with optional one-time use. Numeric input is treated as a
menu index only; an out-of-range index prompts again.

Interactive **unit prices** accept regular quoted decimal values or a bounded
formula, for example `3000*1.006` or `=round(3000*(1+0.5%),2)`. A percentage
is division by 100 of the preceding numeric literal. `3000*0.5%` = 15,
while `3000*(1+0.5%)` = 3015. A confirmation prompt displays the result;
invalid formulas repeat the price question, and computed results are rounded
at most to four decimal places with ROUND_HALF_UP. Persisted invoice drafts and
service templates always contain a simple decimal-string `unit_price`. XML
imports and YAML/JSON inputs never execute formulas.

## Partial command groups show help (v0.1.0a23)

A command **group without a subcommand** is a request for the available
commands, not a usage error. These print Typer's normal help and exit with
status `0` (including when the group is preceded by `--lang sk`):

```bash
firmander
firmander company
firmander customer
firmander config
firmander invoice
firmander service
firmander unit
firmander --lang sk invoice
```

A typo such as `firmander invoice unknown` still exits with status `2` and
suggests `firmander invoice --help`, without a traceback. Similarly, missing
required values for actual leaf commands remain usage errors. This preserves
reliable failure detection in scripts. `firmander invoice numbering` is a
separate group with a useful default action (preview the next number), so it
continues to execute that action rather than showing only a help menu.

## Saved invoice input source (v0.1.0a24)

On local `invoice issue`, Firmander now archives the last edited draft's input
fields in `documents/issued/<year>/<safe-number>.input.yaml`; one integrity manifest
under `sources/<safe-number>/manifest.yaml` covers issued YAML, input and PDF. Only the original `<basename>.yaml` is treated
as an issued invoice for counting, numbering and `invoice list`.

```bash
firmander invoice source FV-2026-0001
firmander invoice source FV-2026-0001 --output next-invoice.yaml
# Edit dates, quantities, rates or prices in next-invoice.yaml
firmander invoice new --from next-invoice.yaml
```

The export option refuses to overwrite an existing file. Existing historical
issued records without a source sidecar can be reconstructed as editable YAML
from their stored fields, with a warning distinguishing reconstruction from an
original preserved input. The issued invoice and its snapshot remain unchanged.
`invoice source` never changes the issued archive. The archived input is immutable; edit only an exported copy. PDF is now generated; UBL XML and Peppol are still absent.

## Interactive price entry and save-as-service (v0.1.0a25)

CLI `--help` text is English in every locale. Questions in the interactive
invoice form are translated separately. In a Linux TTY the unit price field
uses `readline`, so Left/Right and Home/End edit the entered expression rather
than emitting terminal escape sequences.

Once an interactive, manually entered line is complete, Firmander can save
its description, unit, price and VAT rate as a new service template in the
company-specific `services/` directory. The template does not save invoice
quantity and existing templates are never overwritten. The optional prompt
is skipped for previously selected service templates, edits and stdin scripts.

### Draft validation display (`invoice check`)

`invoice check` defaults to a human-friendly summary: draft number and dates,
customer display name, line items, VAT breakdown and total. Its **CHECK OK**
result means only that the implemented local schema, business checks and
Decimal arithmetic succeeded. It does **not** certify tax/legal compliance or
Peppol/UBL validity. `--format json` retains the previous stable nested
`invoice` and `amounts` schema, pretty-printed with two-space indentation.
No invoice is issued or modified by this read-only command.

## Invoice presentation

```bash
firmander invoice check                      # readable, localized draft validation
firmander invoice check --format json        # pretty JSON for scripts
firmander invoice issue                      # confirm and show human-friendly local record
firmander invoice issue --yes --format json  # JSON result without prompt
```

An issue report contains invoice number, issued customer snapshot, dates,
invoice lines, VAT breakdown, totals and paths to the original YAML and
editable input YAML. The issued record is still **canonical YAML**, with a local generated PDF beside the input.
UBL XML and Peppol transmission are not implemented. `--format json` returns the core
result structure; scripts must not parse the localized human report.


### Issued layout and PDF (v0.1.0a31)

```bash
firmander invoice preview                  # drafts/preview.pdf; does not issue
firmander invoice preview --output /tmp/preview.pdf
firmander invoice issue                    # PDF, input YAML, technical source + manifest
```

See [ISSUED_STORAGE.md](ISSUED_STORAGE.md) for year directories and legacy compatibility.

## Invoice discovery (v0.1.0a40)

`invoice list` displays net, VAT and gross amounts. Use `--format json` to
retrieve stable `net_total`, `vat_total`, `total` fields for automation.

```bash
firmander invoice list
firmander invoice show                        # browse invoice numbers by issue year
firmander invoice show --year 2026           # browse a particular year
firmander invoice show 202609                # inspect a known issued invoice
firmander invoice show 202609 --open         # open its PDF without asking
firmander invoice show 202609 --no-open      # text only
firmander invoice show --format json         # list available invoice summaries, no prompting
firmander invoice show --year 2026 --format json
firmander invoice source 202609              # original editable input
```

In an interactive terminal, `invoice show` selects an available year (only
when multiple years exist), lists invoices for that year and lets the user
choose by list index or exact invoice number. A draft can also be selected.
The selection does not change the invoice. A bare `invoice show` from a pipe
or script prints available invoices without prompting. `--format json` with
no number emits the invoice list instead. For an issued invoice, PDF opening
is **opt-in** via a `[y/N]` prompt in an interactive terminal; scripts never
launch a reader unless `--open` is explicitly supplied. The auto-open
behavior of `invoice preview` is independent and unchanged.

Future Peppol and tax-regime UX design: `docs/PEPPOL_ONBOARDING_UX.md`.
