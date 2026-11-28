"""Registrierung der mitgelieferten Lovelace-Karte (electrolux-ocp-card).

Beim Setup der Integration wird die Karten-JS als statischer Pfad ausgeliefert
und als Frontend-Modul eingehängt. Dadurch ist `type: custom:electrolux-ocp-card`
ohne manuelles Hinzufügen einer Lovelace-Ressource verfügbar — installieren =
Daten + Grafik.
"""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import (
    CARD_FILENAME,
    CARD_URL_PATH,
    CARD_VERSION,
    COFFEE_FILENAME,
    COFFEE_URL_PATH,
    DOMAIN,
    GUIDES_FILENAME,
    GUIDES_URL_PATH,
)

_FRONTEND_DIR = Path(__file__).parent / "frontend"

_LOGGER = logging.getLogger(__name__)

# Prozessweiter Guard: Static-Path und Extra-JS-URL nur EINMAL registrieren,
# auch wenn mehrere Config-Entries (mehrere Konten) eingerichtet werden.
_REGISTERED_KEY = f"{DOMAIN}_frontend_registered"


async def async_register_card(hass: HomeAssistant) -> None:
    """Registriere die Karten-Module einmalig für die gesamte HA-Instanz.

    Reihenfolge: zuerst die Zusatzmodule (Guides, Kaffee-Karte), zuletzt die
    Hauptkarte, damit ``<electrolux-guides>`` bereits definiert ist, wenn die
    Karte lädt. Fehlt ein Zusatzmodul, läuft der Rest weiter (rollback-sicher).
    Fehlt die Hauptkarte, wird nichts registriert.
    """
    if hass.data.get(_REGISTERED_KEY):
        return

    card_path = _FRONTEND_DIR / CARD_FILENAME
    # Dateisystem-Zugriff im Executor, um den Event-Loop nicht zu blockieren.
    if not await hass.async_add_executor_job(card_path.is_file):
        _LOGGER.warning("Karten-Datei nicht gefunden, überspringe: %s", card_path)
        return

    # Import bewusst lokal, um die http-Komponente nur bei Bedarf zu laden.
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    modules = (
        (_FRONTEND_DIR / GUIDES_FILENAME, GUIDES_URL_PATH, False),
        (_FRONTEND_DIR / COFFEE_FILENAME, COFFEE_URL_PATH, False),
        (card_path, CARD_URL_PATH, True),
    )
    for path, url_path, required in modules:
        if not required and not await hass.async_add_executor_job(path.is_file):
            _LOGGER.warning("Zusatzmodul nicht gefunden, übersprungen: %s", path)
            continue
        # Nur diese festen, mitgelieferten Dateien werden ausgeliefert (kein
        # Verzeichnis, keine Nutzereingabe im Pfad).
        await hass.http.async_register_static_paths(
            [StaticPathConfig(url_path, str(path), True)]
        )
        # Cache-Busting über den Versions-Query, damit Browser Neues laden.
        add_extra_js_url(hass, f"{url_path}?v={CARD_VERSION}")

    hass.data[_REGISTERED_KEY] = True
    _LOGGER.debug("Electrolux-OCP-Karten registriert (%s)", CARD_URL_PATH)
    # Die Registrierung ist prozessweit und idempotent und wird bewusst NICHT
    # beim Unload eines einzelnen Entries zurückgenommen (es gibt dafür keine
    # stabile öffentliche API; andere Entries würden sonst brechen).
