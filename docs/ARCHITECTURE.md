# Firmander architecture — v0.1.0a14 alpha

## Invariants

- **Local-first**: no HTTP server, service, cloud account or database required.
- **Multi-company**: each company has an independent data directory, immutable internal alias and numbering namespaces.
- **Deterministic scope**: explicit `--company`/`--data-dir` wins; otherwise an explicitly saved default is used; if none exists and exactly one company is registered, it is selected automatically. Never choose a random or most-recently-used profile.
- **No hidden financial state**: YAML is human-readable. Writes are atomic and surrounded by advisory `flock` for read–modify–write operations.
- **Normalized boundaries**: CLI is a client of domain operations; future GUI/AI importers should call the same core interfaces, not manipulate folders independently.
- **Originals preserved**: once invoices are introduced, final XML and incoming originals must be archived unchanged.

## Current modules

```text
CLI (Typer) --> CompanyRegistry --> company data root
                      |                  |
  translations         |                  +--> company.yaml
                      |                  +--> lifecycle.yaml
                      |                  +--> customers/<slug>.yaml
                      |                  +--> services/<slug>.yaml (optional catalog)
                      |                  +--> drafts/<number>.draft.yaml
                      |                  +--> documents/issued/<year>/ (PDF + input YAML + sources/manifest)
                      |
                 XDG config.yaml
```

`core/serialization.py` parses both YAML and JSON into dicts, rejects duplicate
keys, rejects non-objects and supports stdin; it performs no filesystem writes.
`core/models.py` defines strict Pydantic v2 company/customer models. Both
interactive CLI and `--from` imports are validated with these shared models;
unknown fields are rejected instead of silently ignored.
`core/services/company.py` and `core/services/customer.py` validate, dispatch
and persist creation operations without knowing about CLI/JSON/YAML input.
`core/storage.py` provides `read_yaml`, `write_yaml` and Linux advisory file locks. `core/config.py` resolves company roots. `core/company.py` manages company metadata and lifecycle. `core/customers.py` manages customer records. `cli/main.py` maps these operations to user commands.

## Future modules (interfaces, not implemented)

```text
InvoiceEngine --> DocumentRepository (filesystem first, SQLite optional later)
      |--> TaxRules (jurisdiction + effective dates)
      |--> Renderers (HTML/PDF)
      |--> Exporters (UBL/Peppol BIS)

ReceivedImporter (XML/PDF/e-mail) --> DocumentRepository
DeliveryAdapter (SAPI-SK: sandbox, production) --> Issued XML
AccountingExporter (BIS bundle, POHODA export) --> Existing originals
Statistics --> Validated documents + Historical monthly aggregate
Compliance --> Statistics + jurisdictional rules
OpenClaw --> Ingestion CLI only, no permission to issue/send
```

## Persistence guarantees

- One active process can edit under a company lock; concurrent mutating operations serialize on the same local filesystem.
- YAML files are first written to a temporary file in the same directory, `fsync`ed and atomically renamed; their containing directory is also `fsync`ed.
- YAML parsing uses `SafeLoader` with duplicate-key detection and no arbitrary Python objects.
- `company remove` renames the company root to sibling `<root>.del` and records its archived path in the global registry. Restore reverses the rename. Existing `.del` archives are never replaced without separate confirmation; replacement is intentionally destructive. Directory renames are followed by parent-directory `fsync` on POSIX filesystems.
- No claim of ACID transactions across several files yet. `init` can leave an unregistered directory if the process crashes after writing the company but before updating the global registry. Recovery tooling must address this before invoice issue is implemented.
- Network filesystems may not offer local-disk-equivalent durability/locking. No multi-host support is claimed.
- Checksum files and backups are planned before issuing immutable documents; neither SHA-256 nor Git replaces independent off-site backups.

## Security model

Company data is placed under mode-0700 directories, generated YAML files mode 0600. This is best-effort for POSIX systems; root, backups and inherited permissions are separate concerns. A future OpenClaw import module must be confined to ingestion rights and untrusted e-mail attachments. Do not store credentials in version-controlled YAML.


## Invoice core (v0.1.0a11)

`core/invoice_models.py` defines strict invoice models and decimal arithmetic;
`core/numbering.py` maps a year/sequence to a display number and reconciles
issued records; `core/invoices.py` owns draft/issue lifecycle under the
per-company filesystem lock. `cli/main.py` is a thin presentation adapter.
Issued YAML includes source snapshots and a year-scoped integrity manifest. No separate
server, database or network request is involved. The alpha invoice path is
not yet a Peppol/legal export implementation.

## Invoice wizard and catalog (v0.1.0a14)

`core/services_catalog.py` validates and stores reusable company-local service
items. Catalog entries have no references into draft/issued records; the wizard
copies fields from the selected template, then allows editing.
`cli/main.py` shares the same customer-entry prompts between `customer add`
and `invoice new`, preventing late `FILE_NOT_FOUND` errors during invoice entry.
Supply-date default is previous month-end relative to selected issue date,
with user override. The wizard renders an interim view from the same
`core/invoice_models.calculate()` function used for `invoice check`.
Invoice drafts are saved only at successful completion, while a newly created
customer is persisted immediately as its own document.

## Multi-file numbering update recovery (v0.1.0a18)

`core/numbering.py` owns locking, preview and approved draft renumbering.
A small durable journal written before changing `company.yaml` or the draft
supports idempotent roll-forward after a crash (including the intermediate
state when old and new draft filenames temporarily coexist). Normal CLI
entrypoints recover the journal before reading the selected company;
core functions holding the lock also complete pending changes on entry.
No issued document or `numbering/issued.yaml` state is modified by a draft
renumber transaction. Issuing an invoice never silently approves renumbering.


See [ISSUED_STORAGE.md](ISSUED_STORAGE.md) for the active year-based layout and backwards-compatible legacy reads.
