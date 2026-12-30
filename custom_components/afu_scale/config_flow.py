"""AFU 体脂秤集成配置流"""

from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback

from .const import (
    CONF_AGE,
    CONF_CHARGING_CONFIRM,
    CONF_FAT_CALIBRATION,
    CONF_HEIGHT_CM,
    CONF_IDLE_RECONNECT_DELAY,
    CONF_RECONNECT_DELAY,
    CONF_SEX,
    CHARGING_CONFIRM_SECONDS,
    DEFAULT_AGE,
    DEFAULT_FAT_CALIBRATION,
    DEFAULT_HEIGHT_CM,
    DEFAULT_IDLE_RECONNECT_DELAY,
    DEFAULT_RECONNECT_DELAY,
    DEFAULT_SEX,
    DOMAIN,
)

DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_ADDRESS): str,
        vol.Optional(CONF_HEIGHT_CM, default=DEFAULT_HEIGHT_CM): vol.All(
            vol.Coerce(float), vol.Range(min=50, max=250)
        ),
        # dict 作为 In 选项：显示中文，存储值仍为 male/female
        vol.Optional(CONF_SEX, default=DEFAULT_SEX): vol.In({"male": "男", "female": "女"}),
        vol.Optional(CONF_AGE, default=DEFAULT_AGE): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=120)
        ),
    }
)


class AfuScaleConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """AFU 体脂秤配置流"""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            address = str(user_input[CONF_ADDRESS]).strip().upper()
            if not self._valid_mac(address):
                errors[CONF_ADDRESS] = "invalid_mac"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"AFU 体脂秤 {address}",
                    data=user_input,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=DATA_SCHEMA,
            errors=errors,
        )

    @staticmethod
    def _valid_mac(address: str) -> bool:
        parts = address.split(":")
        return len(address) == 17 and len(parts) == 6 and all(
            len(p) == 2 for p in parts
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        return AfuScaleOptionsFlow(config_entry)


class AfuScaleOptionsFlow(config_entries.OptionsFlow):
    """AFU 体脂秤选项：连接参数（可改，也可用默认值）"""

    def __init__(self, config_entry) -> None:
        """初始化选项流。"""
        super().__init__()
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        """管理选项。"""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self._config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_RECONNECT_DELAY,
                    default=options.get(CONF_RECONNECT_DELAY, DEFAULT_RECONNECT_DELAY),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=60)),
                vol.Required(
                    CONF_IDLE_RECONNECT_DELAY,
                    default=options.get(CONF_IDLE_RECONNECT_DELAY,
                                        DEFAULT_IDLE_RECONNECT_DELAY),
                ): vol.All(vol.Coerce(int), vol.Range(min=60, max=3600)),
                vol.Required(
                    CONF_FAT_CALIBRATION,
                    default=options.get(CONF_FAT_CALIBRATION, DEFAULT_FAT_CALIBRATION),
                ): vol.All(vol.Coerce(float), vol.Range(min=-15, max=15)),
                vol.Required(
                    CONF_CHARGING_CONFIRM,
                    default=options.get(CONF_CHARGING_CONFIRM, CHARGING_CONFIRM_SECONDS),
                ): vol.All(vol.Coerce(int), vol.Range(min=15, max=120)),
            }),
        )
