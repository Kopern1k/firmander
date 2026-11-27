# Issued invoice storage — v0.1.0a31

## User-facing view

Newly issued invoices are stored **immediately under their issue year**.
No year-end migration, index database, symlink, or duplicate copy is needed.

```
<data-dir>/documents/issued/
  2026/
    202609.pdf
    202609.input.yaml
    202610.pdf
    202610.input.yaml
    sources/
      202609/
        issued.yaml
        manifest.yaml
      202610/
        issued.yaml
        manifest.yaml
  2027/
    ...
```

A displayed invoice number containing `/` is preserved **inside** the record,
while the filename maps unsafe characters to `_` (e.g. `2026/0009` becomes
`2026_0009.pdf`). No renumbering occurs.

- `<number>.pdf`: generated, locally issued PDF for visual inspection and sharing.
  It is **not** an official Peppol e-invoice; the data model lacks full legal/EN 16931
  validation and no UBL document is generated yet.
- `<number>.input.yaml`: the last normalized, user-editable input to the invoice;
  immutable **in this archive**. Use `invoice source NUMBER --output copy.yaml`
  to create a modified copy and `invoice new --from copy.yaml` to reuse it.
- `sources/<number>/issued.yaml`: **canonical immutable local invoice record**
  with snapshots of issuer/customer details, calculation results, and numbering.
- `sources/<number>/manifest.yaml`: one SHA-256 digest per canonical YAML,
  input YAML, and PDF; verification is performed when reading issued records.
  This catches accidental modifications but is **not a signature or backup**.

The manifest is stored after the immutable record, input and PDF have been
written. The numbering high-water mark is saved only then. If issue is
interrupted, the still-existing draft permits an **idempotent resume**; no
new invoice number is consumed.

The layout is stable for both a company issuing 2 invoices/year and one issuing
2,000. Listing is provided by the CLI, not inferred from folder ordering.

## Older issued documents

Legacy directories from v0.1.0a30 and earlier remain **where they were**:

```
documents/issued/<number>_<issue-date>/<number>_<issue-date>.yaml
```

Legacy input and SHA-256 sidecars remain valid. Reads, numbering, counts and
`invoice source` support **both** layouts. No files are silently moved or
renamed during an upgrade. A later explicit migration can be written with
backup, rollback and collision checks.

## Preview

`firmander invoice preview` creates/replaces `drafts/preview.pdf`, marked
**NÁHĽAD — NEVYSTAVENÁ FAKTÚRA**. This does not reserve an additional
invoice number and is not a finalized record. `--output PATH` saves elsewhere.

## Future Peppol

When implemented, the original UBL/Peppol XML will go inside
`sources/<number>/`, with immutable send/receive receipts or separate delivery
logs. A delivery state must not mutate the immutable invoice record. Future
versions will extend/version the manifest accordingly.

## Dependency

The PDF renderer requires ReportLab 4 and an installed Unicode TrueType font
(e.g. DejaVu Sans or Noto Sans), and embeds the font in generated PDF data.
Do not commit/redistribute font files as project assets. The installation in
development is `python -m pip install -e '.[dev]'`, which installs ReportLab.
