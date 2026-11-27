# Firmander

**Local-first business toolkit for small companies.**

Firmander is an early-stage, modular Python CLI for managing independent company profiles and business data as human-readable YAML files. No cloud account, background daemon or database server is needed.

> **Status: v0.1.0a38 alpha.** Company profiles and customers work as before. The invoice core now creates, checks, edits and locally finalizes simple SK/EUR invoices with a PDF rendering and immutable YAML, with Decimal-based calculation and configurable numbering. **This is not yet a compliant electronic invoice engine**: UBL/Peppol XML, legal tax-regime verification, delivery, corrections and accounting exports are not implemented yet. Do not treat the generated PDF as proof of Peppol validation.

## PDF invoice preview (v0.1.0a38)

The VAT recap uses compact, right-aligned columns (about 106 mm for normal sums) with approximately half the former empty column spacing. Wider monetary figures expand the relevant column automatically; the item table stays unchanged. The amount to pay uses a subtle 0.45 pt border around only the amount and a normal-case “Celkom k úhrade” label.


`firmander invoice preview` creates a disposable A4 PDF. The layout uses an
item table with numeric headings aligned with numeric values, the issuer/recipient details, country-localized dates and names, bank-transfer payment details, and an emphasized
**Celkom k úhrade** label and a light 0.45 pt border around only the payable amount, about one VAT-row high, following the familiar Slovak invoice style.

The **issuer snapshot** controls how VAT is displayed:

- `company.tax.vat_payer: true`: show a VAT breakdown by rate, with columns
  *Sadzba DPH / Základ dane / Výška DPH / Vrátane DPH*. The payment box shows
  the gross total.
- `company.tax.vat_payer: false`: show item prices and **Cena celkom**, omit
  VAT rates and VAT breakdown entirely, and state *Dodávateľ nie je platiteľom
  DPH.* The payment box shows the payable amount without adding VAT.

`firmander invoice preview` opens the generated PDF in the system-default PDF viewer
on an interactive Linux desktop (using `xdg-open`, respecting MIME settings).
Use `firmander invoice preview --no-open` to only write the PDF or
`firmander invoice preview --open` to explicitly request the default viewer.
Scripts, piped commands and headless sessions do not open an app by default;
missing `xdg-open` yields a warning, not an error that discards the PDF.

The PDF keeps ISO dates in stored YAML and presents date labels in the company country's format. For Slovak bank transfers, a valid derived or explicit variable symbol is shown; otherwise the invoice number is used as a payment reference.

An entrepreneur's legal form does **not** itself decide VAT status: a sole
trader may also register for VAT. A recorded 0% rate is not used to infer
non-VAT status. This initial renderer still does **not** validate tax-regime
classification or ensure all legally required information is present.

## Invoice core — first implementation (v0.1.0a11)

The first Firmander invoice **can continue numbering from your old system**,
without importing historical invoices. Open `company.yaml` via:

```bash
firmander --company moja-sro company edit
```

Configure `invoicing.numbering` **before creating the first draft**, or let the first interactive `invoice new` offer you the same wizard:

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

The configuration lives in the selected company's `<data-dir>/company.yaml`,
inside `invoicing.numbering`. Do **not** edit `numbering/issued.yaml`:
that is the generated allocation high-water mark. `invoice numbering set`
validates the changed configuration against previously issued invoices and
active drafts; it refuses changes that would conflict. The interactive `numbering setup` and `numbering edit`
can renumber an active **provisional draft** only after showing the old/new number
and receiving explicit confirmation. After an invoice has
been issued in a year, its numbering series is locked. `--data-dir PATH` is
an override for **one command**, not a persistent configuration setting;
use `company select` to persist a default and `firmander info` to inspect it.
When no company is selected, `firmander info` still shows the registry path
and known company IDs without guessing which company's invoices to count.

```bash
firmander info                                         # XDG paths, selected company, invoice counts
firmander info --format json                           # stable data for scripts
firmander --data-dir                                   # show current directory + missing PATH usage (exit 2)
firmander invoice numbering                            # next number; interactive offer to change
firmander invoice numbering setup                      # easy wizard: year, format, starting number, confirm
firmander invoice numbering 2026                       # shorthand for --year 2026
firmander invoice numbering set --year 2026 --number-format '2026/{NNNN}' --first-number 43  # scripts
firmander invoice numbering set --year 2027 --number-format 'FV-{YYYY}-{NNNN}' --first-number 1  # scripts
firmander invoice numbering edit                       # advanced manual edit in $EDITOR
firmander --company moja-sro invoice numbering --year 2026
firmander --company moja-sro invoice new --from examples/invoice.yaml
firmander --company moja-sro invoice check                 # readable local validation and totals
firmander --company moja-sro invoice check --format json   # pretty JSON for scripts
firmander --company moja-sro invoice preview               # drafts/preview.pdf (not issued)
firmander --company moja-sro invoice show
firmander --company moja-sro invoice edit             # uses $EDITOR
firmander --company moja-sro invoice edit --from examples/invoice.yaml
firmander --company moja-sro invoice cancel           # release provisional number
firmander --company moja-sro invoice issue             # confirmation, creates local PDF + YAML
firmander --company moja-sro invoice issue --yes --format json # structured result for scripts
firmander --company moja-sro invoice list             # draft + issued (draft first)
firmander --company moja-sro invoice list --status draft   # only active draft
firmander --company moja-sro invoice list --status issued  # only issued
```

### Checking and issuing invoices (v0.1.0a31)

`firmander invoice check` presents the active draft in a readable, localized
report (customer, dates, items, VAT breakdown and totals). This is **only** a
local input/arithmetic check, not legal/VAT-regime or Peppol validation.

`firmander invoice issue` similarly shows a readable issued-record summary,
including the issued PDF and saved YAML paths, with a clear notice that **no
UBL XML or Peppol delivery** occurred. Both commands accept `--format json` for a pretty
printed, machine-readable representation (`invoice issue --yes --format json`
for non-interactive use). Invalid formats fail **before** any issuance side
effects. Human reports read the immutable issued customer snapshot, not a
possibly modified live customer profile.

### Existing invoice draft: prevent lost data (v0.1.0a20)

There is currently **at most one active draft per company**. `invoice list`
now shows it **first**, with `status=draft` and `provisional=True`, followed
by issued invoices with `status=issued`. Use `--status draft|issued|all` to
filter; `--format json` preserves machine-readable statuses.

Before `invoice new` asks for a customer or any line items, it checks whether
an active draft already exists. If so, the menu offers `[s]` show,
`[e]` edit (using `$EDITOR`), `[i]` issue (with the usual explicit YAML-only
confirmation), `[r]` discard and start a new invoice (with a second
confirmation), or `[c]` keep the draft and exit (default). Rejecting the
confirmation leaves the draft untouched. With `--from` the command is
non-interactive, fails immediately with `DRAFT_EXISTS` and identifies the
existing draft and useful commands. There is no silent replacement.


**Editing a custom number format in a terminal (v0.1.0a20):** the existing
format is now preloaded *inside the editable terminal line*. Use **Left/Right**,
**Home/End**, **Backspace/Delete** to change just part of the format; **Enter**
accepts the visible text. This relies on Python's standard `readline` on Linux.
For short fields such as year, quantity or price we intentionally keep the
normal `[default]` behavior so typing a new value immediately replaces it.
With piped input or in tests, the old `[...]` default behavior is retained.

### Interactive invoice numbering (v0.1.0a18)

**Normal users do not need to memorize option flags**. Run `firmander invoice
numbering setup` in a terminal, select a year, then choose (1) the current
format, (2) Firmander `FV-{YYYY}-{NNNN}` or (3) a custom pattern. Enter the
first sequence number to be issued by Firmander in that year, decide whether
to reset each year, preview the next invoice number and confirm. Nothing is
written on cancellation. In an interactive terminal, a bare `firmander invoice
numbering` first prints the next number and then offers the same wizard.

When redirected or used in scripts, `firmander invoice numbering` is
read-only and `--format json` produces parseable JSON without interactive
questions. Existing `numbering set --year ...` flags remain supported for
shell automation. Year-specific changes and draft/issued number safeguards
are shared with the original `numbering set` implementation.

**First invoice onboarding:** when `invoice new` runs in a terminal and no
issued invoice, active draft or explicit year settings exist for the selected
issue year, it displays the proposed invoice number and offers the setup wizard
**after the issue date but before supply/due dates and line items**. The year
is derived from the chosen issue date. You can keep the current format/start
at 1, or continue an old system's series (e.g. first Firmander number 43).
The chosen year's default is remembered even when you decline to customize,
so cancelling the draft does not repeatedly reopen onboarding. `--from` and
piped inputs do not ask questions and preserve the existing default/explicit
numbering; for automation, configure the series ahead of time.

**Editing numbering with a draft:** `invoice numbering setup` and `invoice
numbering edit` show the change from old to new provisional invoice number
and require a separate **No-by-default** confirmation before committing.
They move the draft file and update the number in the draft. Issued documents
are never renumbered, and `invoice issue` never silently accepts a mismatch;
run numbering setup/edit first. Scripted `numbering set` keeps refusing
changes to active drafts. A small private journal makes an interrupted
numbering/draft update recoverable at the start of the next CLI command.
Do not manually delete journal files in `.firmander/`.

Without `--from`, `invoice new` first asks for a customer ID. If there are
no customers, it tells you; if the entered customer is unknown it immediately
asks whether to create that customer **before** collecting invoice details.
The customer entry uses the existing country-aware validation workflow.
If you cancel the invoice after completing customer registration, the customer
remains saved, but no invoice draft is created.

The default supply date is the **last calendar day of the month preceding the
chosen issue date**, e.g. issue `2026-11-08` → supply `2026-10-31` and issue
`2027-01-03` → supply `2026-12-31`. It is a convenience value, **not** a
legal determination of the taxable supply date; correct it if needed.

### Interactive line items and service catalog (v0.1.0a14)

Reusable templates are **company-local YAML** files in `<root>/services/`.
They are optional; the `services/` directory is created automatically for new
companies, and lazily for older company profiles.

```bash
firmander service add                        # asks ID, description, unit, price, VAT
firmander service add --from examples/service.yaml
firmander service list
firmander service show firmware-development
firmander service edit firmware-development  # $EDITOR; validates changes
firmander invoice new
```

Service sorting is **configurable per company** and defaults to insertion order
(`created`). The alternative `name` sorts alphabetically by service description:

```bash
firmander service sort                    # interactive choice, persisted
firmander service sort --by name          # non-interactive configuration
firmander service sort --by created
firmander service list --sort name        # temporary override, not persisted
```

Selection via `?` during invoice entry uses the saved preference. The setting
lives in `<root>/company.yaml` under `services: {sort: created}`. Each individual
service YAML carries immutable `created_at` and `created_seq` metadata; no
separate order index is needed after migration. Deleting a service YAML simply
removes it from the catalog. Changing its description or price does not alter
its creation order, while alphabetical order updates automatically.

On first catalog access, existing a28 `service-order.yaml` is migrated into the
service YAML metadata and the obsolete index is removed. Older entries without
an index are ordered by file modification time **once during migration**;
this is only an approximation of historical creation order. **Back up the data
directory before upgrading**, because this one-time migration writes service
YAML files. The UTC `created_at` for migrated records is estimated from the
pre-migration file modification time; `created_seq` preserves their order.

During invoice entry, type `?` at **Description / service ID** to see the
catalog, then enter a service ID or list number (or any new description).
The chosen template fills **unit, unit price and VAT rate**, but each field
can be changed. Type `?` at the **Unit** prompt to see a numbered list
(including `h`, `hr`, `pcs`, `ks`, `day`, `kg`, `m`, `m2`, `km`), or enter
a custom unit code and optionally save it for future use. The order is
**description → unit → quantity → price → VAT**.

After each item a review displays each line's net amount and the overall
net, VAT and gross totals, based on the invoice's actual rate-grouped
`Decimal` calculations. Choose `[a]` add another item, `[e]` edit an item,
`[d]` delete an item or `[f]` finish and save one draft. Nothing is
persisted as an invoice draft until the wizard completes successfully.
Services provide defaults only: their values are **copied** into the invoice
and later catalog changes cannot rewrite an existing draft or issued record.
For a company marked non-VAT-payer, the wizard rejects positive VAT rates
immediately. For a VAT payer without a template, entering a VAT rate is
required rather than silently defaulting to `0`.

For `--from`, use YAML, JSON or `--from - --input-format json` for stdin.
Noninteractive invoice input still requires an existing customer; templates
are not referenced in the stored invoice model. Scripted users can create
customers via `customer add --from customer.yaml`.

Amounts are calculated with `Decimal`, line net values rounded to cents with
`ROUND_HALF_UP`, and VAT grouped and rounded per supplied VAT rate. **VAT
rates are supplied by the caller and are not legally verified**, and the
initial module supports only SK domestic customer/issuer, EUR, simple
nonnegative items, and no discounts/credit notes or advance payments. For
VAT payers, fill in an actual validated VAT ID; for non-VAT payers use
`vat_rate: "0"`. The `issue` command saves an immutable-style canonical YAML snapshot, a generated
local PDF and one integrity manifest for all archived files. **No UBL, SAPI,
Peppol, verified archival compliance or customer delivery is performed.** Treat
issued records as experimental until statutory checks and compliant export are
implemented.


## CLI compatibility (v0.1.0a12)

When using Typer 0.26+, Firmander does not require the external `click`
package. Its CLI exceptions come from Typer's own compatibility backend.
Earlier Typer versions, which depend on external Click, continue to use Click
through Typer's supported exception classes. Pressing Ctrl+C / Ctrl+D while
answering prompts exits without a Python traceback (code 130). Invalid CLI
arguments result in a brief error (code 2).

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
automatic override or silent overwrite of company data.

With **exactly one registered company**, Firmander uses it automatically, so
`firmander invoice list` works without `--company`. This choice is not stored.
With **multiple companies**, explicitly choose a saved default using the
terminal menu (arrow keys, Enter) or a direct command:

```bash
firmander company list
firmander company select             # interactive menu, * marks saved default
firmander company select --simple    # numbered fallback
firmander company select moja-sro    # useful in scripts
firmander invoice list               # uses saved default
firmander --company ina-sro invoice list  # temporary override
firmander company clear-default
```

The older `firmander company use moja-sro` remains supported. With multiple
companies and no default, Firmander refuses to guess and suggests `company select`.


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
3. Templates and quotations; PDF preview and local PDF issue are implemented.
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
`true` and control whether these details are shown in the generated PDF.
The PDF is a local rendering; it is not UBL/Peppol verified.

### Cancelling interactive prompts

Press `Ctrl+C` while answering a question to cancel without a Python traceback
(`Operation cancelled.`, exit status `130`). `Ctrl+D` at a prompt is handled
as cancellation as well. When `init` reports an existing but unregistered
`company.yaml`, choose **attach**, **edit**, or **cancel**; cancelling leaves
all company data untouched.

### Customer ID input (v0.1.0a16)

At `invoice new` and `customer add`, customer IDs typed with uppercase letters
or spaces are normalized **before** the rest of the form is asked:
`Company` → `company`; `Company SK` → `company_sk`.
The CLI shows the normalized ID and checks for an existing customer immediately.
Identifiers still must start with an ASCII letter, be 2–64 characters and
contain only lowercase ASCII letters, digits, `_` and `-` after normalization.
Other punctuation is **not** silently removed. YAML/JSON invoice inputs and
customer records use the same normalization. File paths and customer IDs are
canonical; the display name (`name`) keeps its original spelling.

If your terminal still asks `Description:` instead of `Description / service ID`,
check `firmander --version` and `python -c "import firmander.cli.main; print(firmander.cli.main.__file__)"`.
You may be launching an old source tree or environment.

### Výber zákazníka pri fakturácii

Pri interaktívnom `firmander invoice new` zadaj `?` pre zoznam.
Zobrazí sa primárne **obchodné meno**, napríklad `1. Company s.r.o.`.
Zákazníka možno vybrať číslom, presným obchodným menom alebo interným ID.
Interné ID (`company_sro`) zostáva v YAML a skriptoch stabilné a
nepoužíva sa ako obchodné meno na faktúre. Pri duplicitných menách
sa v ponuke doplní ID na rozlíšenie. Pre zmenu zobrazovaného mena
uprav zákazníkov záznam cez `firmander customer edit ID`.


### Units and calculations in invoice entry (v0.1.0a22)

At the **Unit (? = list)** prompt, type `?` to see a numbered list, then
enter either an item number or a unit code. The standard list includes `h`,
`hr`, `pcs`, `ks`, `day`, `kg`, `m`, `m2`, `km`, `service`. A number outside the
list (for example `160`) is **not** silently accepted as a unit. For a new
textual unit code (`bal`, `mesiac`), Firmander explains that it is unknown and
asks whether to save it in `<company-data-dir>/units.yaml`. Declining still
allows the unit on that invoice line without adding it to the catalog.
`firmander unit list` lists all choices. Units used in the company's saved
service templates also appear in the list.

For **Unit price without VAT**, enter either an ordinary number or a simple
calculation. Both `3000*1.006` and `=3000*1.006` are accepted. Only `+`, `-`,
`*`, `/`, parentheses, postfix numeric percent (`0.5%`) and
`round(expression, decimal_places)` are supported. For example:

```text
=3000*1.006        -> 3018.00 EUR
=3000*0.5%         -> 15.00 EUR          (0.5% of 3000)
=3000*(1+0.5%)     -> 3015.00 EUR        (0.5% markup)
=round(100/3,2)    -> 33.33 EUR
```

The result is **shown for confirmation** before being accepted; a rejected
result prompts for a new price. Arithmetic is evaluated in decimal, with no
Python `eval`, imports, attributes, arbitrary functions or exponentiation.
If the final number has more than four fractional places, Firmander reports
and rounds it to four (ROUND_HALF_UP). The invoice YAML stores **only the
calculated numeric price**, never a formula. YAML/JSON imports must already
contain a numeric price string. This calculator is a convenience for entering
amounts; it does not establish VAT or tax treatment.

Company-specific units are **not automatically valid UBL/Peppol unit codes**;
UBL export will require a separate, verified mapping to a supported unit-code
standard before such an invoice can be transmitted.

### Command discovery (v0.1.0a24)

Enter a command group without a subcommand to see its available operations:
`firmander`, `firmander invoice`, `firmander customer`, `firmander company`,
`firmander service`, `firmander config` or `firmander unit`. The command list
is printed as help with exit status `0`, without an error traceback. A typo
in a command name remains an error and suggests the corresponding `--help`.


### Reuse the input of a locally issued invoice (v0.1.0a31)

Every newly issued invoice retains a separate `<number>.input.yaml`
containing the final saved draft input (customer ID, dates, items, prices, tax
rates and note). A single manifest inside `sources/` tracks its checksum. To prepare another invoice without editing the
issued record:

```bash
firmander invoice source FV-2026-0001 --output next-invoice.yaml
# Edit next-invoice.yaml: especially dates and amounts
firmander invoice new --from next-invoice.yaml
```

Older issued YAML invoices still allow `invoice source NUMBER`, but the command
will say the input was reconstructed from the issued record rather than
previously archived. Do not edit files inside `documents/issued/`.

## Terminal editing and service reuse (v0.1.0a26)

Command help (`firmander --help`, `firmander invoice --help`, etc.) uses
**English descriptions consistently**, irrespective of the selected `--lang`.
Interactive questions and error messages still use `--lang sk` or `--lang en`.
This keeps help and shell command references stable across locales.

The **unit-price input line** now uses Python's `readline`-enabled terminal
input on Linux, even when it has no default value. Arrow keys, Home/End,
Backspace and Delete work for editing expressions such as `3000*1.05`.
The initial value is drawn only once: a redundant early `readline.redisplay()`
call previously caused the prompt and price to be printed twice on some terminals.
Redirected input / noninteractive scripts still use the existing prompt
behavior; `invoice new --from` remains deterministic.

After entering **description → unit → quantity → price → VAT** for a new,
manually entered line, an interactive terminal asks:

```text
Save this item as a reusable service? [y/N]:
Service ID: software-development
```

The suggested ID is derived from the description and is editable. Confirming
saves the description, unit, unit price and VAT rate into the current
company's `services/<id>.yaml`; **quantity is not saved** because it changes
from invoice to invoice. The catalog never replaces an existing ID silently.
If the suggested ID exists, choose a different one or skip saving. Skipping
or failing to save a service does **not** discard the invoice line.
This extra prompt is not shown when editing a line, selecting an existing
service, importing an invoice from YAML/JSON, or piping input into the CLI.


### Cancel only the current invoice item (interactive mode)

During `firmander invoice new`, pressing **Ctrl+C while answering an item
field** (description, unit, quantity, price, VAT rate or template prompt)
discards that unfinished item, without aborting the whole invoice wizard.
For the very first item, choose **r** to retry or **c** to cancel the invoice
setup. With existing items, you return to the items menu and can choose **a**
to retry, **e** to edit, or **f** to finish. An interrupted item edit leaves
the original line unchanged. Ctrl+C outside the item editor still cancels
the overall command. The price prompt supports arrow editing without
duplicating the prompt label.


## Year-based issued invoices + PDF (v0.1.0a31)

New invoices are immediately stored in `documents/issued/<issue-year>/`, with
one `<safe-number>.pdf` and one `<safe-number>.input.yaml` visible per invoice.
Canonical issued snapshots and one integrity manifest are under
`documents/issued/<year>/sources/<safe-number>/`. There are **no symlinks**,
annual move operations or extra `.sha256` files for newly issued invoices.

```bash
firmander invoice preview                 # drafts/preview.pdf, unissued watermark
firmander invoice preview --output /tmp/invoice-preview.pdf
firmander invoice issue                   # stores PDF, input and canonical source
```

Existing invoices from v0.1.0a30 or earlier **remain in their original
folders**, and are still readable; no silent migration occurs. PDF generation
requires ReportLab and an installed Unicode TTF font. See
[docs/ISSUED_STORAGE.md](docs/ISSUED_STORAGE.md) for layout, hashes,
interrupted-write recovery and future UBL/Peppol files.


### Country-aware dates and payment information (v0.1.0a33)

The source YAML and issued canonical record continue to store **ISO 8601** dates
(`2026-11-27`) and **ISO country codes** (`SK`). The Slovak PDF template prints
Slovak dates as `27.11.2026` and uses readable Slovak country names such as
`Slovenská republika`. PDF formatting is selected using the **issuer's country**,
not the host operating system locale. Unsupported countries fall back to ISO dates.

Invoices default to `payment_method: bank_transfer`; the PDF displays
**Forma úhrady: Bankový prevod**. When the issuer is in Slovakia and a valid
numeric reference can be derived from the invoice number, the PDF displays
**Variabilný symbol**. For example `FA-2026-0043` becomes `20260043`. The
Slovak VS must be 1–10 digits: if the invoice number has more than 10 digits
or has no digits, Firmander does **not truncate** it and prints its full text
as the payment reference instead. The user can explicitly set a VS in the input:

```yaml
payment_method: bank_transfer  # or cash
variable_symbol: '00001234'   # optional; preserve leading zeros
```

For cash invoices, payment symbols and bank details are not printed. The
full invoice number is always shown at the top of the PDF. The optional payment
fields are part of the archived editable input and immutable issued record.
The CLI's default interactive invoice form does not yet ask for payment fields;
use `invoice edit` or a YAML/JSON import if customization is required.

Note: local PDFs remain *not* legally/Peppol certified. The country formatting
helpers do not add support for invoice taxation in other jurisdictions.

### Person who prepared the invoice (`Vystavil`)

Optional default in `<company-data-dir>/company.yaml`:

```yaml
invoicing:
  issued_by: "Ing. Example User"
```

Override this per invoice in the input YAML (or via `firmander invoice edit`):

```yaml
issued_by: "Another Person"
```

The author is included in the draft preview and the issued PDF, and stored
in the issued invoice's immutable source/snapshot. Older documents without
this field remain valid. It is **not** a qualified signature, nor a required
Peppol business term. See `docs/PEPPOL_DATA_GAPS.md` for missing Peppol data.

### Invoice browsing (a40)

`firmander invoice show` lets you choose an invoice by year and number in an interactive terminal. Use `--year YYYY` to filter, `--open` to open the PDF explicitly, or `--no-open` to suppress the PDF prompt. The default `show` only asks whether to open the stored PDF, rather than opening it automatically. `--format json` is non-interactive.
