"""Human presentation of invoice dates and country names.

Persistent documents retain ISO 8601 dates and ISO 3166-1 alpha-2 country codes.
The current invoice PDF renderer is Slovak-language; country names are therefore
Slovak even when the company is registered elsewhere. Date layout follows the
issuer's country, not the OS locale or the customer's country.
"""
from __future__ import annotations

from datetime import date

_COUNTRY_NAMES_SK: dict[str, str] = {
    'SK': 'Slovenská republika',
    'CZ': 'Česká republika',
    'AT': 'Rakúsko',
    'DE': 'Nemecko',
    'PL': 'Poľsko',
    'HU': 'Maďarsko',
    'FR': 'Francúzsko',
    'IT': 'Taliansko',
    'ES': 'Španielsko',
    'NL': 'Holandsko',
    'BE': 'Belgicko',
    'LU': 'Luxembursko',
    'IE': 'Írsko',
    'PT': 'Portugalsko',
    'SI': 'Slovinsko',
    'HR': 'Chorvátsko',
    'RO': 'Rumunsko',
    'BG': 'Bulharsko',
    'DK': 'Dánsko',
    'SE': 'Švédsko',
    'FI': 'Fínsko',
    'EE': 'Estónsko',
    'LV': 'Lotyšsko',
    'LT': 'Litva',
    'GR': 'Grécko',
    'CY': 'Cyprus',
    'MT': 'Malta',
    'US': 'Spojené štáty americké',
    'GB': 'Spojené kráľovstvo',
    'CH': 'Švajčiarsko',
}

# Jurisdictions whose common business-document convention uses dd.mm.yyyy.
_DOTTED_DATES = {
    'SK', 'CZ', 'AT', 'DE', 'PL', 'HU', 'SI', 'HR', 'RO', 'BG',
    'EE', 'LV', 'LT', 'FI', 'CH',
}


def country_name(code: str) -> str:
    """Country name for current Slovak invoice template; unknown codes unchanged."""
    return _COUNTRY_NAMES_SK.get(code, code)


def invoice_date(iso_date: str, issuer_country: str) -> str:
    """Country-aware *display* of validated ISO date, with safe ISO fallback."""
    value = date.fromisoformat(iso_date)
    if issuer_country in _DOTTED_DATES:
        return value.strftime('%d.%m.%Y')
    if issuer_country == 'US':
        return value.strftime('%m/%d/%Y')
    if issuer_country in {'FR', 'IT', 'ES', 'PT', 'GB', 'IE'}:
        return value.strftime('%d/%m/%Y')
    return value.isoformat()
