# Roadmap

## v0.1 (implemented in this package)

- Python package + executable `firmander`.
- Multi-company registry, path isolation and opt-in default.
- Initial company.yaml and lifecycle.yaml, company show/validate/edit/status/pause/resume.
- Customer create/list/show/edit (company-local YAML), interactive and scripting modes.
- Strict YAML parsing, atomic writes, advisory file locks, EN/SK message catalog foundation.
- pytest and GitHub Actions.

## v0.2 (next)

- Defined invoice/line/party model with Decimal, tax category & money units.
- Human-readable provisional numbering; one active draft per company; queue design.
- Explicit transitions, crash-safe issue journal and recovery tools.
- Tax rules for supported SK cases, validation fixtures, no silent inference of VAT.

## v0.3

- Quotation/template modules, PDF/HTML preview, archived final XML and integrity hashes.
- Peppol BIS Billing 3.0 XSD/Schematron, Slovakia business rules.

## v0.4+

- Provider-neutral SAPI-SK transport (ePošťák and Verteco sandbox tests).
- Incoming documents and local archive; optional AI-assisted ingestion of trusted-mail subset.
- Accounting export bundles (BIS XML, PDF and manifest), without double-counting.
- Monthly historical aggregates with explicit cutover, VAT statistics and warning completeness.
- Broader EU localization and jurisdictional rule modules.

**Development rule:** documentation of a planned feature does not imply regulatory or production readiness.


v0.1.0a11: experimental SK/EUR invoice core and configurable inherited/yearly
number sequences. Still pending: validated tax categories, credit notes,
UBL/EN16931/Peppol conformance, PDF rendering, accounting export and
delivery adapter.
