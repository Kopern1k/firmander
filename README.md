# Firmander

**Local-first business toolkit for small companies.**

Firmander is an early-stage, modular Python CLI for managing independent company profiles and business data as human-readable YAML files. No cloud account, background daemon or database server is needed.

> **Status: v0.1.0a11 alpha.** Company profiles and customers work as before. The invoice core now creates, checks, edits and locally finalizes simple SK/EUR invoice records in YAML, with Decimal-based calculation and configurable numbering. **These local records are not complete electronic/tax invoices**: PDF, UBL/Peppol XML, legal tax-regime verification, delivery, corrections and accounting exports are not implemented yet. Do not send the resulting YAML to customers as a finished eFaktúra.

## Invoice core — first implementation (v0.1.0a11)

The first Firmander invoice **can continue numbering from your old system**,
without importing historical invoices. Open `company.yaml` via:

```bash
firmander --company moja-sro company edit
```

Configure `invoicing.numbering` **before creating the first draft**:

```yaml
invoicing:
  currency: EUR
  language: sk
  due_days: 14
  numbering:
    format: "FV-{YYYY}-{NNNN}"
    reset: yearly
    years:
      "2026":
        format: "2026/{NNNN}"
        first_number: 43     # The LAST external invoice was 2026/0042
      "2027":
        format: "FV-{YYYY}-{NNNN}"
        first_number: 1
```

This yields `2026/0043`, then `2026/0044`; in January 2027 the first
number is `FV-2027-0001`. **The year is taken from `issue_date`, not the
computer clock.** For one strictly continuous numeric counter across years,
set `reset: never` instead: e.g. `2026/0043` followed by `FV-2027-0044`.
The numeric sequence is an integer, **not inferred from filename sorting**.
Only one active draft is allowed per company. Cancelled drafts release the
provisional number; finalized records never release it. The format and starting
number for a year are locked after its first local issue. Existing external
invoice numbers are NOT discoverable automatically: enter the correct
`first_number` to avoid duplicates with your old system.

Number tokens: `{N}`, `{NN}`, `{NNN}`, ... `{NNNNNNNNN}` (minimum padded
width, no truncation). Optional `{YYYY}` and `{YY}` insert the issue year.
`/` is permitted in the **display number** and mapped to `_` in filenames.

```bash
firmander --company moja-sro invoice numbering --year 2026
firmander --company moja-sro invoice new --from examples/invoice.yaml
firmander --company moja-sro invoice check --format json
firmander --company moja-sro invoice show
firmander --company moja-sro invoice edit             # uses $EDITOR
firmander --company moja-sro invoice edit --from examples/invoice.yaml
firmander --company moja-sro invoice cancel           # release provisional number
firmander --company moja-sro invoice issue             # prompts for confirmation
firmander --company moja-sro invoice list
```

Without `--from`, `invoice new` prompts for dates, customer ID and line items.
For `--from`, use YAML, JSON or `--from - --input-format json` for stdin.
The customer must already exist: `customer add --from customer.yaml`.

Amounts are calculated with `Decimal`, line net values rounded to cents with
`ROUND_HALF_UP`, and VAT grouped and rounded per supplied VAT rate. **VAT
rates are supplied by the caller and are not legally verified**, and the
initial module supports only SK domestic customer/issuer, EUR, simple
nonnegative items, and no discounts/credit notes or advance payments. For
VAT payers, fill in an actual validated VAT ID; for non-VAT payers use
`vat_rate: "0"`. The `issue` command saves only a local immutable-style
YAML snapshot with `*.sha256` integrity sidecar. **No PDF, UBL, SAPI, Peppol,
archival compliance or customer delivery is performed.** Treat issued records
as experimental until statutory checks and compliant export are implemented.


## Installation (Linux)

Requires Python **3.11+**.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
firmander --help
```

Or use `pipx install .` from the project directory.

## Quick start

Create an s.r.o. using a **custom path**:

```bash
firmander init --company moja-sro --data-dir /data/business/sro \
    --name 'Example s.r.o.' --ico 12345679 --vat-id SK1234567990 \
    --vat-payer --iban SK6807200002891987426353 --bic EXAMSKBX --non-interactive

# Another company, with completely separate data:
firmander init --company zivnost --data-dir /mnt/documents/zivnost \
    --name 'Example SZČO' --legal-form sole_proprietor --non-interactive

firmander company list
firmander --company moja-sro company show
firmander --company moja-sro company validate
firmander --company moja-sro customer add --id yttro --name 'YTTRO GmbH' \
    --country DE --non-interactive
firmander --company moja-sro customer list --format json
```

### YAML / JSON input (recommended)

Complex records are read from an editable YAML file or from JSON. The import
format never changes what is stored on disk: each company's files remain YAML.

```bash
# The --company alias must match company.id from the file (or supplies a missing id).
firmander init --company example-sro --data-dir /data/business/sro \
    --from examples/company.yaml --non-interactive

# Add a customer in the selected company:
firmander --company example-sro customer add --from examples/customer.yaml

# JSON from a file or stdin (useful for scripts and an OpenClaw import adapter):
firmander --company example-sro customer add --from examples/customer.json
cat examples/company.json | firmander init --company example-sro --from - --input-format json
```

For example, a company source document can contain:

```yaml
schema_version: 1
company:
  id: moja-sro
  name: Example s.r.o.
  country: SK
  legal_form: sro
  identifiers:
    company_id: '12345679'
    tax_id: '1234567990'
    vat_id: SK1234567990
  tax:
    vat_payer: true
  address:
    street: Hlavná 15
    city: Trnava
    postal_code: '91701'
    country: SK
  bank_accounts:
    - id: primary
      currency: EUR
      iban: SK6807200002891987426353
      bic: EXAMSKBX
```

The above example uses **synthetic test** identifiers and bank details.
IBAN check digits and Slovak IČO check digits are validated offline, but
actual business registration and bank-account ownership are not verified. For complete examples including invoice defaults see `examples/`.

Files with `.yaml`, `.yml` and `.json` are detected automatically. With stdin
(`--from -`), provide `--input-format json` or `--input-format yaml` when needed.
Both formats pass through the *same* Pydantic v2 company/customer validators.
Unknown fields, duplicate keys, wrong field types (e.g. quoted `"true"` in place
of a VAT boolean), ambiguous IDs and unsafe YAML tags are rejected.

`--from` is not merged with individual detail flags such as `--name`, `--iban`
or `--vat-payer`; choose one input mode. The original detail flags remain for
backward compatibility; interactive `init` still creates YAML. There is no
automatic override, silent overwrite or auto-selection of a company.

The CLI **will not silently select the only company**. To explicitly allow commands without `--company`, set a default:

```bash
firmander company use moja-sro
firmander customer list
firmander company clear-default
```

You can access a copied company data directory without any registry entry:

```bash
firmander --data-dir /backup/moja-sro customer list
```

`--company` and `--data-dir` may not be combined. Alternatively, set `FIRMANDER_DATA_DIR=/path/to/company` for an explicitly selected root without registering it; an explicit CLI selection has precedence. `company add` is an alias for `init`.

### Setup details and editing

Without `--non-interactive`, `firmander init` asks for name, IČO, DIČ, IČ DPH, VAT payer status, address, IBAN and optional BIC/SWIFT. All information is stored inside the selected company's `company.yaml` file.

```bash
EDITOR=nano firmander --company moja-sro company edit
firmander --company moja-sro customer edit yttro
```

Editing uses a temporary copy and validates before replacing the original.

If `init` detects an existing active company (same alias, path, or identity),
interactive mode offers **edit**, **archive/remove**, or **cancel**. The remove
operation renames the entire company data directory to its sibling `<name>.del`
and removes the company from the active registry. For example,
`/data/business/sro` becomes `/data/business/sro.del` (documents are preserved).
The application remembers custom roots in `archived_companies` so that reusing
the same alias prompts for **restore (attach)**, **new**, or **cancel**:

```bash
firmander company remove moja-sro                # confirm; sro -> sro.del
firmander init --company moja-sro                 # asks: attach archived / new / cancel
firmander company restore --company moja-sro      # noninteractive explicit restore
firmander init --company moja-sro --new --name 'New Company' --non-interactive
```

Creating a new profile **keeps** the existing `.del` directory. If that new
profile is later removed, overwriting the previous archive requires an additional
explicit confirmation. For scripts, the destructive opt-in is:

```bash
firmander company remove moja-sro --yes --replace-archive
```

**WARNING:** Replacing an old `.del` deletes its contents, including historical
invoices. Back them up independently; `.del` is only a local archive, not a backup.
Without `--replace-archive`, even `--yes` refuses to overwrite the old archive.
Non-interactive `init` on an archived alias returns `COMPANY_ARCHIVED` unless
`--new` is specified. `company attach --company ... --data-dir ...` remains
available for an existing *unregistered live* directory, not a `.del` archive.

### Paused business / živnosť

```bash
firmander --company zivnost company pause --from 2026-09-01 --until 2027-09-01
firmander --company zivnost company status
firmander --company zivnost company resume --on 2027-09-01
```

This is *application metadata*, not verification of legal business status. Planned resumption warnings appear on status checks; no automatic legal-status transition or background scheduler exists.

### Slovak and English

```bash
firmander --lang sk company list
firmander --lang en company list
```

Slovak translation currently covers primary status messages. Most `--help` output and some validation diagnostics are still English. YAML keys and machine-readable JSON fields will remain English.

## Data vs. configuration

The user profile registry is stored under `${XDG_CONFIG_HOME:-~/.config}/firmander/config.yaml`. It references company data roots and optionally identifies a default company. **It must not contain customer documents or provider credentials.**

Each company data root contains its own `company.yaml`, `lifecycle.yaml`, `customers/`, `documents/` and other directories. This root can live outside `$HOME`, including a mounted disk (filesystem lock semantics should be verified on network mounts).

Real company data, supplier documents and API keys **must never be committed to the public code repository**.

## Testing

```bash
python -m pip install -e '.[dev]'
pytest
ruff check src tests
```

GitHub Actions tests supported Python versions. Test fixtures use fictional companies.

## Roadmap

The following are **planned, not present** in v0.1:

1. Invoice drafts with a single active draft per company, provisional human-readable numbering and file-based queue.
2. Deterministic Decimal computations, VAT rules, validation and issue workflow.
3. Templates, quotations and disposable PDF previews.
4. Peppol BIS 3.0/UBL XML export and SAPI-SK sandbox adapter.
5. Received invoices, expense archive, accounting exports and optional OpenClaw e-mail import.
6. Historical monthly aggregates, VAT monitoring, reminders, additional EU jurisdictions.

See `docs/` for architecture and contracts.

## License

Apache-2.0. Third-party dependencies have their own licenses.

### Offline company field validation

On first interactive `init`, Firmander asks for the **country first** (default
`SK`; enter `?` to display common country codes) and validates identifiers, postal code, IBAN and BIC as they are typed.
Invalid entries are requested again without discarding earlier answers.
For Slovak IČO a check digit is verified; DIČ and IČ DPH receive offline format
checks only. This does not validate an actual business registration or VAT status.
Language is controlled by `--lang`, not by the company country:

```bash
firmander --lang sk init --company moja_sro
firmander --lang en init --company firma_de  # choose DE at the first prompt
```

See `docs/CLI.md` for validation scope and test instructions.


### Contact details and company register

Firmander accepts optional contact details (`phone`, `email`) for both a
company and its customers. Phones must be written with `+` and the
international calling code (e.g. `+421 903 123 456`) and are stored in a
compact E.164-like form. The profile of a registered company can also contain
`registration.register_name`, `authority`, `section`, `entry_number` and an
optional list of `representatives`; registration field labels adapt to the
company country in the interactive wizard. This is offline syntax validation,
not online verification of a legal entity or telephone number.

`invoicing.display_contact` and `invoicing.display_registration` default to
`true` and are reserved for the future PDF renderer; no PDF invoices are
produced by this version.

### Cancelling interactive prompts

Press `Ctrl+C` while answering a question to cancel without a Python traceback
(`Operation cancelled.`, exit status `130`). `Ctrl+D` at a prompt is handled
as cancellation as well. When `init` reports an existing but unregistered
`company.yaml`, choose **attach**, **edit**, or **cancel**; cancelling leaves
all company data untouched.
