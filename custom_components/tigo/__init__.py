from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.const import CONF_IP_ADDRESS

from .const import (
    DOMAIN,
    SCAN_INTERVAL,                 # compat
    OPT_SCAN_INTERVAL,
    SCAN_INTERVAL_DEFAULT_SEC,
    SOURCE_CLOUD,
    SOURCE_ESP,
    CONF_LOCAL_PASSWORD,
    DEFAULT_LOCAL_PASSWORD,
    _LOGGER,
)
from .migration import async_migrate_entry  # noqa: F401  (usato da HA)
from .tigo_api import fetch_tigo_data_from_ip, fetch_tigo_data_from_ws

PLATFORMS = ["sensor", "binary_sensor"]


def _with_retries(fn: Callable[[], dict], label: str, attempts: int = 5, base_sleep: int = 15) -> dict:
    last_err = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except Exception as e:
            last_err = e
            wait = min(base_sleep * i, 60)
            _LOGGER.debug("[%s] tentativo %d/%d fallito: %s → ritento tra %ss", label, i, attempts, e, wait)
            if i < attempts:
                import time as _t
                _t.sleep(wait)
    _LOGGER.debug("[%s] ancora non raggiungibile dopo %d tentativi: %s", label, attempts, last_err)
    raise last_err


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ip_address = (
        entry.options.get(CONF_IP_ADDRESS)
        or entry.data.get(CONF_IP_ADDRESS)
        or entry.data.get("host")
        or entry.title
    )
    source = entry.options.get("source") or entry.data.get("source") or "CCA"
    local_password = (
        entry.options.get(CONF_LOCAL_PASSWORD)
        or entry.data.get(CONF_LOCAL_PASSWORD)
        or DEFAULT_LOCAL_PASSWORD
    )

    if source == SOURCE_CLOUD:
        from .cloud import async_setup_cloud_entry

        await async_setup_cloud_entry(hass, entry)
        entry.async_on_unload(entry.add_update_listener(_async_reload))
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        return True

    if source == SOURCE_ESP:
        _LOGGER.debug("Using WebSocket source for Tigo at %s", ip_address)
        def _sync_fetch() -> dict:
            return fetch_tigo_data_from_ws(f"ws://{ip_address}/ws")
        label = f"ESP32_WS {ip_address}"
    else:
        _LOGGER.debug("Using CCA IP source for Tigo at %s", ip_address)
        def _sync_fetch() -> dict:
            return fetch_tigo_data_from_ip(ip_address, local_password)
        label = f"CCA {ip_address}"

    async def _async_update_method() -> dict:
        try:
            return await hass.async_add_executor_job(_with_retries, _sync_fetch, label)
        except Exception as e:
            # UpdateFailed → HA logga una riga sola (niente traceback "Unexpected error")
            # e segnala "recovered" al primo poll riuscito.
            raise UpdateFailed(f"[{label}] {e}") from e

    default_scan = SCAN_INTERVAL_DEFAULT_SEC

    # --- leggi lo scan interval dalle opzioni ---
    scan_seconds = int(
        entry.options.get(
            OPT_SCAN_INTERVAL,
            entry.data.get(OPT_SCAN_INTERVAL, default_scan),
        )
    )
    update_interval = timedelta(seconds=scan_seconds) if scan_seconds > 0 else SCAN_INTERVAL

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=f"Tigo Panel Data ({ip_address})",
        update_method=_async_update_method,
        update_interval=update_interval,
    )
    coordinator.data_source = source

    # --- nuovo: listener delle opzioni per applicare subito il nuovo intervallo ---
    async def _options_updated(hass: HomeAssistant, updated_entry: ConfigEntry) -> None:
        store = hass.data.get(DOMAIN, {}).get(updated_entry.entry_id, {})
        new_ip = (
            updated_entry.options.get(CONF_IP_ADDRESS)
            or updated_entry.data.get(CONF_IP_ADDRESS)
        )
        new_source = (
            updated_entry.options.get("source")
            or updated_entry.data.get("source")
            or "CCA"
        )
        new_pw = (
            updated_entry.options.get(CONF_LOCAL_PASSWORD)
            or updated_entry.data.get(CONF_LOCAL_PASSWORD)
            or DEFAULT_LOCAL_PASSWORD
        )
        if store and (
            new_ip != store.get("ip")
            or new_source != store.get("source")
            or new_pw != store.get("password")
        ):
            await hass.config_entries.async_reload(updated_entry.entry_id)
            return
        new_scan = int(
            updated_entry.options.get(
                OPT_SCAN_INTERVAL,
                updated_entry.data.get(OPT_SCAN_INTERVAL, default_scan),
            )
        )
        coordinator.update_interval = timedelta(seconds=new_scan)
        _LOGGER.info("⏱️ Tigo scan interval aggiornato a %ss", new_scan)
        # opzionale: triggera un refresh immediato
        await coordinator.async_request_refresh()

    entry.async_on_unload(entry.add_update_listener(_options_updated))

    # Primo bootstrap con retry progressivo (come tua versione)
    max_first_attempts = 6
    first_delay = 10
    success = False
    for i in range(1, max_first_attempts + 1):
        await coordinator.async_refresh()
        if coordinator.last_update_success:
            success = True
            _LOGGER.info("✅ Tigo primo refresh riuscito (tentativo %d/%d)", i, max_first_attempts)
            break
        wait = min(first_delay * i, 60)
        _LOGGER.warning(
            "Tigo non raggiungibile al primo avvio (tentativo %d/%d). "
            "Probabile standby notturno. Riprovo tra %ss…",
            i, max_first_attempts, wait
        )
        await asyncio.sleep(wait)

    if not success:
        _LOGGER.warning(
            "⚠️ Proseguo il setup di Tigo anche senza dati iniziali. "
            "I sensori verranno creati e si aggiorneranno automaticamente appena il CCA/ESP si sveglia."
        )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "coordinator": coordinator,
        "ip": ip_address,
        "source": source,
        "password": local_password,
    }
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
