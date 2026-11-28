"""Die Electrolux / AEG OCP Developer-API Integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import TOKEN_STORE_KEY, TOKEN_STORE_VERSION
from .coordinator import ElectroluxConfigEntry, ElectroluxDataUpdateCoordinator
from .frontend import async_register_card

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SWITCH,
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ElectroluxConfigEntry
) -> bool:
    """Richte einen Config-Entry ein."""
    # Mitgelieferte Lovelace-Karte einmalig registrieren (installieren = Grafik).
    await async_register_card(hass)

    coordinator = ElectroluxDataUpdateCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: ElectroluxConfigEntry
) -> bool:
    """Entlade einen Config-Entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(
    hass: HomeAssistant, entry: ElectroluxConfigEntry
) -> None:
    """Lade die Integration nur neu, wenn sich die OPTIONEN geändert haben.

    Home Assistant ruft Update-Listener bei JEDER Änderung des Eintrags auf —
    auch bei ``data``. Der Token-Manager schreibt aber bei jeder Rotation die
    neuen Tokens nach ``entry.data``. Ohne diesen Vergleich löste jede
    Token-Erneuerung ein komplettes Neuladen der Integration aus (Entitäten
    kurz weg, laufender Poll abgebrochen).
    """
    coordinator = entry.runtime_data
    if dict(entry.options) == coordinator.options_snapshot:
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(
    hass: HomeAssistant, entry: ElectroluxConfigEntry
) -> None:
    """Räume beim Entfernen des Eintrags die Token-Kopie im Sofort-Store auf.

    Ohne das blieben Access-/Refresh-Token und API Key nach dem Löschen der
    Integration unverschlüsselt in ``.storage`` liegen.
    """
    await Store(
        hass, TOKEN_STORE_VERSION, f"{TOKEN_STORE_KEY}_{entry.entry_id}"
    ).async_remove()
