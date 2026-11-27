# Firmander → Peppol BIS Billing 3.0: data gaps

Status: **design only**, 2026-11-27. The current Firmander `invoice issue`
creates local YAML/PDF, **not** compliant UBL and **not** a sent eInvoice.

Normative sources (check version applicable at validation time):

- https://docs.peppol.eu/poacc/billing/3.0/2026-Q4/rules/ubl-peppol/
- https://docs.peppol.eu/poacc/billing/3.0/2026-Q4/syntax/ubl-invoice/tree/
- https://www.financnasprava.sk/sk/podnikatelia/dane/dan-z-pridanej-hodnoty/e-faktura

## Model mapping and missing information

| EN 16931 term | Firmander status | Proposed source | PDF |
| --- | --- | --- | --- |
| BT-1 invoice number; BT-2 issue date; BT-3 type | number/date available; type only basic invoice | invoice model / exporter type code `380` | number/date |
| BT-5 document currency | EUR only | `currency` | yes |
| BT-9 due date; BT-7 tax point | dates available, semantics need review | `due_date`, `supply_date` | yes |
| BT-10 buyer reference **or** BT-13 purchase-order reference | **MISSING** | optional invoice refs; **require one at Peppol validation** | when meaningful |
| BT-34 seller and BT-49 buyer electronic address + EAS `schemeID` | **MISSING** | party Peppol endpoint (`scheme`, `id`) | usually no |
| Seller and buyer legal identifiers / name / address | available with incomplete-data validation | company/customer snapshots | yes |
| BT-31/BT-32 seller VAT/tax IDs | basic identifiers available | company identifiers | when relevant |
| BG-16 payment, BT-81 method, BT-83 remittance, BT-84 IBAN | mostly available | payment method/VS/bank | yes |
| BT-151 line VAT category; BT-152 rate | **CATEGORY MISSING**, rate available | `vat_category` on each invoice line | category/explanation only if useful |
| BT-120/BT-121 exemption reason | **MISSING** | tax treatment model | only when relevant |
| BT-129 quantity / BT-130 UNECE unit code | quantity yes, standardized unit code **MISSING** | mapping `h`, `pcs`, etc. to code list | human-readable unit |
| BG-20/BG-21 allowances and charges | **MISSING** | future optional amounts | if used |
| BG-3 preceding invoice reference / credit notes | **MISSING** | correction / credit-note document | if used |
| Invoice and line arithmetic / rounding | basic `Decimal` available; full EN 16931 business rules **not validated** | calc + Schematron | totals |
| Payment advance, amount already paid, payable amount | **MISSING** | settlement / prepayment | if used |
| Seller contact (BT-41..43) | phone/mail available; contact person not necessarily | separate company `contact` | optional |
| Person who prepared invoice | **not mandatory Peppol** | company invoicing `issued_by` default, invoice `issued_by` override | **yes: Vystavil** |
| Peppol CustomizationID/ProfileID, invoice type code | **MISSING** | exporter-derived using profile, not handwritten in invoice | no |

Do not invent order refs (`NA` as a substitute for a real reference), recipient
Peppol IDs, VAT classifications, or exemption reasons. EAS schemes must be
validated against the official code list; IČO/IČ DPH alone does not establish
active Peppol registration.

For 2027 Slovakia, separate the legal obligation to **issue** from the ability
and obligation to **receive**; VAT registration and transaction type matter.
Local PDF is a *visualization*, not a substitute for the structured XML.

## Implementation sequence

1. Endpoints + official EAS scheme validation for company/customer.
2. Buyer reference / purchase order reference fields.
3. Effective-dated, jurisdiction-aware VAT category/rules with explicit exceptions.
4. UNECE unit codes and full EN 16931 rounding/tax-total validation.
5. UBL 2.1 serializer, XSD + official BIS Schematron test fixtures.
6. SAPI-SK sandbox, transport acknowledgements, immutable XML and delivery logs.
