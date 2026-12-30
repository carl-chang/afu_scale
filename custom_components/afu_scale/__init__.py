"""AFU 体脂秤集成入口"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_AGE,
    CONF_CHARGING_CONFIRM,
    CONF_FAT_CALIBRATION,
    CONF_HEIGHT_CM,
    CONF_IDLE_RECONNECT_DELAY,
    CONF_RECONNECT_DELAY,
    CONF_SEX,
    CHARGING_CONFIRM_SECONDS,
    DEFAULT_FAT_CALIBRATION,
    DEFAULT_IDLE_RECONNECT_DELAY,
    DEFAULT_RECONNECT_DELAY,
    DOMAIN,
)
from .coordinator import AfuScaleCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    address = entry.data[CONF_ADDRESS].upper()
    options = entry.options

    coordinator = AfuScaleCoordinator(
        hass,
        address,
        entry.data[CONF_HEIGHT_CM],
        entry.data[CONF_SEX],
        entry.data[CONF_AGE],
        reconnect_delay=options.get(CONF_RECONNECT_DELAY, DEFAULT_RECONNECT_DELAY),
        idle_reconnect_delay=options.get(
            CONF_IDLE_RECONNECT_DELAY, DEFAULT_IDLE_RECONNECT_DELAY
        ),
        fat_calibration=options.get(CONF_FAT_CALIBRATION, DEFAULT_FAT_CALIBRATION),
        charging_confirm=options.get(CONF_CHARGING_CONFIRM, CHARGING_CONFIRM_SECONDS),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start()

    # 选项变更（连接参数）时重载集成
    entry.async_on_unload(entry.add_update_listener(update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = hass.data[DOMAIN].pop(entry.entry_id)
    await coordinator.stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """选项更新监听：重载集成使新连接参数生效。"""
    await hass.config_entries.async_reload(entry.entry_id)
