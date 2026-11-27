# Future Peppol setup and VAT-mode UX (design only)

**Status:** proposal as of 2026-11-28. No Peppol provider integration, UBL export,
registration, VAT classification or reporting is performed by this version.

## Two separate setups

- `firmander init`: local business identity (including SK DIČ and optional VAT ID).
  Does **not** register the business in Peppol or with a digital postman.
- Future `firmander peppol setup`: choose an access-point / digital postman,
  configure sandbox/production API, check the firm's registered electronic
  delivery address, and test connection. Only an appropriately authorized
  user can select the receiving postman on the Slovak Financial Administration
  portal; Firmander cannot claim to have done that merely by writing YAML.

For Slovak subjects, official guidance identifies the participant ID as
`0245:<DIČ>`. Peppol electronic address identifiers are *scheme + value*,
not merely a VAT ID or IČO. Verify actual registration and receiving route
with the provider/directory. A customer without a reachable receiver is not
silently assigned a made-up endpoint.

API credentials must not go into public/exported company YAML, issue records,
PDFs or `--json` output; use a separate restricted secret store.

## VAT: user-facing categories, not codes

For ordinary domestic SK VAT invoices, the user sees a VAT rate and a
friendly regime description. Internal Peppol category codes are derived by
**validated rules**, not shown as mandatory fields in ordinary CLI flows.

| User-facing description (SK) | Potential EN 16931/Peppol code | Notes |
| --- | --- | --- |
| Bežné tuzemské zdaniteľné plnenie | `S` | Rate applicable by supply date and legal rules. |
| Prenesenie daňovej povinnosti | `AE` | Requires evidence that reverse charge applies. |
| Oslobodené od DPH | `E` | Requires the correct exemption basis. |
| Nulová sadzba DPH | `Z` | Not a substitute for `E` or `AE`. |
| Plnenie mimo rozsahu DPH | `O` | Not automatically appropriate for non-payers. |

These are **examples, not complete decision rules**. The current calculation
engine knows only VAT *rates*, not legal tax regimes. It must **not** create
Peppol XML for an unclassified invoice. `vat_payer: false` alone cannot
unambiguously select `O` or `E`; these require jurisdiction-aware legal rules.

Possible wizard, only once a validated tax module exists:

```text
Daňový režim [Bežné tuzemské plnenie]:
Sadzba DPH [23 %]:
```

Advanced or exceptional cases should present named choices and request
missing legal facts, e.g. jurisdiction, exemption reason, buyer VAT ID.
Customer/issuer addresses, supply date and legal form do not by themselves
prove the correct treatment. A user may always inspect the exact category and
exemption reason in `invoice check --peppol` once that feature exists.

PDF remains human-readable: show legal explanations when needed, but not raw
Peppol technical codes, ProfileID or endpoint scheme IDs by default.

## Provider workflow proposed

1. Validate `company.yaml` DIČ and authorizations, with no external side effects.
2. Choose the provider, sandbox first; test authentication and status.
3. Confirm receiver registration selected at the official portal/provider.
4. Sync partner endpoint and capabilities, preserving source/scheme.
5. Validate UBL XML with applicable XSD + official Schematron before *any* send.
6. Require explicit send confirmation and archive provider receipt/status.

Normative references (validate versions when implementing):
- https://docs.peppol.eu/poacc/billing/3.0/2026-Q4/rules/ubl-peppol/
- https://docs.peppol.eu/poacc/billing/3.0/2026-Q4/syntax/ubl-invoice/tree/
- https://www.financnasprava.sk/sk/podnikatelia/dane/dan-z-pridanej-hodnoty/e-faktura
