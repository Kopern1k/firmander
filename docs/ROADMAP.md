# Roadmap

## v0.1 (implemented in this package)

- Python package + executable `firmander`.
- Multi-company registry, path isolation and opt-in default.
- Initial company.yaml and lifecycle.yaml, company show/validate/edit/status/pause/resume.
- Customer create/list/show/edit (company-local YAML), interactive and scripting modes.
- Strict YAML parsing, atomic writes, advisory file locks, EN/SK message catalog foundation.
- pytest and GitHub Actions.

## v0.2 (next)

- **Implemented experimentally:** basic SK/EUR invoice/line model with Decimal,
  configurable provisional numbering, one draft/company, local YAML issue,
  and company-local reusable service templates + interactive wizard.
- **Not yet implemented:** tax category and effective-date jurisdiction rules,
  robust recovery/audit journal, multiple draft queue, standards-compliant XML.
- Extend tests for legal VAT situations and ensure no silent inference of tax category.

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


v0.1.0a14: customer-first invoice wizard, previous month-end supply date
default, editable line summaries, optional `services/` catalog with YAML/JSON
input, interactive service creation and SK translations. No UBL/PDF added.
