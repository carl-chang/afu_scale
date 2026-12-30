"""AFU 体脂秤 BLE 连接协调器。

负责：
  - 通过 HA 蓝牙集成（含 ESP32 蓝牙代理）获取可连接设备
  - 主动连接体脂秤，订阅 0xFFB2 通知
  - 解析 0xAC 报文（体重/稳定/阻抗），并计算 BIA 指标
  - 连接断开后自动重连

"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothScanningMode
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import (
    CHARGING_OFF_AFTER,
    CHARGING_CONFIRM_SECONDS,
    CHARGING_GAP_RESET,
    CONNECT_ATTEMPTS,
    CONNECT_TIMEOUT,
    DEFAULT_IDLE_RECONNECT_DELAY,
    DEFAULT_RECONNECT_DELAY,
    DEFAULT_FAT_CALIBRATION,
    DOMAIN,
    NOTIFY_CHAR_UUID,
    OPCODE_HISTORY,
    OPCODE_IMPEDANCE,
    OPCODE_SETTINGS,
    OPCODE_WEIGHT,
    PACKET_MAGIC,
    PROFILE_OPCODE,
    SERVICE_UUID,
    WRITE_CHAR_UUID,
)
from .bia import body_composition, body_fat_percent

if TYPE_CHECKING:
    from .sensor import AfuSensor

_LOGGER = logging.getLogger(__name__)


def parse_packet(data: bytes):
    """解析 0xAC 报文（帧类型在字节 [18]，实测验证）。

    - 体重帧 [18]=0xD5（或 <20 字节的短实时帧）：
        [3] 体重高位（偏置 0x68，有效范围 0x68..0x6E），[3:5] 体重 /1000 kg；
        稳定标志 = [2] 的 bit7（0x80 锁定 / 0x00 摆动）。[6] 恒为 0x02，不能当稳定位。
    - 阻抗帧 [18]=0xD6：
        [2] = ADC 通道数；第 i 通道 = [4+i*2 : 6+i*2] 大端 16 位 Ω；
        取首个落在 100..1500Ω 的通道为有效阻抗；体重嵌在 [9:13] 低 18 位 /1000。
    - [18]=0xD8 历史 / 0xDF 设置：忽略。
    返回 (weight_kg, is_stable, impedance, battery, charging)；
    weight_kg 为 None 表示本包无有效体重（含体重=0 的空闲/离秤帧）；
    battery 恒为 None（报文无电量数据）；charging 恒 False（由帧流时长模型判定）。
    """
    if len(data) < 7 or data[0] != PACKET_MAGIC:
        return None

    opcode = data[18] if len(data) >= 20 else None

    if opcode == OPCODE_IMPEDANCE:
        count = data[2]
        impedance = 0
        if count > 0 and 4 + count * 2 <= len(data):
            valid = []
            for i in range(count):
                adc = (data[4 + i * 2] << 8) | data[5 + i * 2]
                if 100 <= adc <= 1500:
                    valid.append(adc)
            # 实测本机设备用第二通道（与设备显示体脂吻合到 ±0.1pp）；
            # 仅一个有效通道时退回该通道。
            if len(valid) >= 2:
                impedance = valid[1]
            elif valid:
                impedance = valid[0]
        weight_kg = None
        if len(data) >= 13:
            encoded = (data[9] << 24) | (data[10] << 16) | (data[11] << 8) | data[12]
            kg = (encoded & 0x3FFFF) / 1000.0
            if 1.0 <= kg <= 350.0:
                weight_kg = kg
        return weight_kg, True, impedance, None, False

    if len(data) >= 20 and opcode not in (OPCODE_WEIGHT,):
        # 历史/设置/未知帧：忽略（不打断充电计时由调用方处理）
        if opcode in (OPCODE_HISTORY, OPCODE_SETTINGS):
            return None

    # 体重帧（D5 或短实时帧）
    high = data[3]
    if not (0x68 <= high <= 0x6E):
        return None
    raw_w = ((high - 0x68) << 16) | (data[4] << 8) | data[5]
    weight_kg = raw_w / 1000.0
    if weight_kg > 350.0:
        return None
    is_stable = bool(data[2] & 0x80)
    if weight_kg <= 0.0:
        # 体重=0：空闲心跳 / 离秤帧，交给帧流模型计充电
        return None, False, 0, None, False
    return weight_kg, is_stable, 0, None, False


def build_profile_command(
    epoch_seconds: int, utc_offset_quarter_hours: int,
    height_cm: int, age: int, sex: int,
) -> bytes:
    """构造 20 字节用户档案命令 AC 27 ... D0（订阅后写入 FFB1 以启用 BIA）。

    sex: 1=男 2=女（AFU 约定）。utc_offset_quarter_hours: UTC+8 = 32。
    校验和 = 字节 [2..18] 之和的低 8 位。
    """
    ts = epoch_seconds & 0xFFFFFFFF
    body = bytes([
        PACKET_MAGIC, 0x27,
        (ts >> 24) & 0xFF, (ts >> 16) & 0xFF, (ts >> 8) & 0xFF, ts & 0xFF,
        utc_offset_quarter_hours & 0xFF,
        0x00, 0x01,
        max(0, min(255, height_cm)) & 0xFF,
        0x00, 0x00,
        max(0, min(255, age)) & 0xFF,
        max(1, min(2, sex)) & 0xFF,
        0x00, 0x00, 0x03, 0x00,
        PROFILE_OPCODE,
    ])
    checksum = sum(body[2:19]) & 0xFF
    return body + bytes([checksum])


class AfuScaleCoordinator:
    """管理与体脂秤的 BLE 连接并分发测量数据。"""

    def __init__(self, hass: HomeAssistant, address: str, height_cm: float,
                 sex: str, age: int,
                 reconnect_delay: int = DEFAULT_RECONNECT_DELAY,
                 idle_reconnect_delay: int = DEFAULT_IDLE_RECONNECT_DELAY,
                 fat_calibration: float = DEFAULT_FAT_CALIBRATION,
                 charging_confirm: int = CHARGING_CONFIRM_SECONDS) -> None:
        self.hass = hass
        self.address = address
        self.height_cm = height_cm
        self.male = sex == "male"
        self.age = age
        # 可配置的连接参数（集成选项）
        self._reconnect_delay = reconnect_delay
        self._idle_reconnect_delay = idle_reconnect_delay
        self._fat_calibration = fat_calibration   # 体脂校准偏移（百分点）
        self._charging_confirm = charging_confirm  # 充电确认时长（秒）

        self._client: BleakClient | None = None
        self._connect_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._shutdown = False
        self.entities: dict[str, AfuSensor] = {}

        # 测量中状态：收到有效数据包置 True，无数据超时后置 False
        self.measuring = False
        # 充电状态（时长模型）：电池供电被唤醒后发约 15-18 秒体重=0 空闲帧即休眠；
        # 外接电源持续发体重=0 心跳帧不休眠。两者帧内容相同，靠持续时长区分。
        self.charging = False
        self._last_packet: float = 0.0           # 最后收到任何报文的时间
        self._zero_stream_start: float | None = None  # 当前连续体重=0 帧流起点
        self._last_impedance_logged: int = 0     # 上次提示过的阻抗（去重）
        self._last_d6_logged: str = ""           # 上次记录过的 D6 原始帧（去重）
        # BIA 武装：档案命令只武装下一次测量，每次新称重需重发
        self._person_on: bool = False            # 当前是否有人站在秤上
        self._profile_lock = asyncio.Lock()      # 串行化档案命令写入
        self._last_profile_at: float = 0.0       # 上次发送档案命令的时间
        self._off_handle: asyncio.TimerHandle | None = None
        self._last_data_at: float = 0.0
        self._idle_handle: asyncio.TimerHandle | None = None
        # 广播唤醒机制：待机时被动监听秤的广播（不唤醒秤），有动静立即连接
        self._wake_event = asyncio.Event()
        self._pending_wake = False
        self._adv_times: list[float] = []  # 广播时间戳（滑动窗口，用于密度判断）
        self._cancel_adv_callback = None
        self._needs_probe = True  # 首次启动/断连后先探测一次
        self._device_missing = False  # 代理是否尚未发现秤
        self.measuring_entity = None
        self.charging_entity = None
        self.raw_data_entity = None

    def _set_measuring(self, value: bool) -> None:
        if self.measuring == value:
            return
        self.measuring = value
        if self.measuring_entity is not None:
            self.measuring_entity.async_update_state(value)

    def _set_charging(self, value: bool) -> None:
        if self.charging == value:
            return
        self.charging = value
        _LOGGER.info(
            "AFU Scale: 充电状态变更 -> %s",
            "充电中" if value else "未充电",
        )
        if self.charging_entity is not None:
            self.charging_entity.async_update_state(value)

    @callback
    def register_entity(self, key: str, entity: AfuSensor) -> None:
        self.entities[key] = entity

    def start(self) -> None:
        self._shutdown = False
        # 注册广播监听：待机时只"听"不连（扫描不唤醒秤，零功耗），
        # 秤有动静（称重/插电）会开始广播，立即触发连接，取代盲等退避。
        # 用 ACTIVE 模式：ESPHome 蓝牙代理只转发主动扫描结果，
        # PASSIVE 模式在代理场景下收不到广播。
        try:
            self._cancel_adv_callback = bluetooth.async_register_callback(
                self.hass,
                self._on_advertisement,
                {"address": self.address, "connectable": True},
                BluetoothScanningMode.ACTIVE,
            )
            _LOGGER.info("AFU Scale: 已注册广播监听 (%s)", self.address)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("AFU Scale: 广播监听注册失败，回退到定时重连: %s", exc)
            self._cancel_adv_callback = None
        self._task = asyncio.create_task(self._run())

    @callback
    def _on_advertisement(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        """收到秤的广播：密度达到"活跃"阈值时唤醒连接。

        实测广播速率（_record_only.py 数据）：
          - 插电 / 称重：4-5 条/秒（密集）
          - 待机：        0.5 条/秒（稀疏，约 2 秒 1 条）
        待机时的稀疏广播不应触发连接（否则反复连断），
        只有密集广播（真正的事件）才唤醒。
        """
        if self._shutdown:
            return
        if self._client is not None and self._client.is_connected:
            return  # 已连接，无需处理

        now = time.monotonic()
        # 滑动窗口：只保留最近 3 秒内的广播
        self._adv_times = [t for t in self._adv_times if now - t <= 3.0]
        self._adv_times.append(now)

        # 3 秒内 >= 6 条广播 = 密集（事件），否则视为待机稀疏广播
        if len(self._adv_times) < 6:
            return
        if self._wake_event.is_set() or self._pending_wake:
            return  # 已在唤醒等待中
        _LOGGER.info("AFU Scale: 检测到密集广播（%d 条/3秒），唤醒连接",
                     len(self._adv_times))
        self._pending_wake = True
        self._wake_event.set()

    async def stop(self) -> None:
        self._shutdown = True
        if self._cancel_adv_callback is not None:
            self._cancel_adv_callback()
            self._cancel_adv_callback = None
        self._wake_event.set()
        if self._off_handle is not None:
            self._off_handle.cancel()
            self._off_handle = None
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._client:
            try:
                await self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    async def _run(self) -> None:
        while not self._shutdown:
            try:
                await self._connect_and_listen()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("AFU Scale 连接异常: %s", exc)
            if self._shutdown:
                break

            # 设备丢失（代理未发现）：短周期重试，直到代理重新扫描到秤
            if self._device_missing:
                await asyncio.sleep(self._reconnect_delay)
                continue

            # 断连后：先快速重连一次确认秤状态（避免 BLE 抖动导致误判），
            # 确认未充电后才进入省电等待。
            if self._needs_probe:
                self._needs_probe = False
                _LOGGER.debug("AFU Scale: 断连后快速探测重连")
                await asyncio.sleep(self._reconnect_delay)
                continue

            if self.charging:
                # 充电中：快速重连，保持心跳帧流（插电不耗电池）
                await asyncio.sleep(self._reconnect_delay)
                continue

            # 未充电待机：等待"秤广播"唤醒（零功耗监听，不唤醒秤）。
            # 秤被唤醒（称重/插电）会重新广播 -> 立即连接；
            # 若广播未被捕获，超时后兜底重连一次。
            self._wake_event.clear()
            if self._pending_wake:
                # clear 与 wait 之间到达的广播，不丢失
                self._pending_wake = False
                self._wake_event.set()
            try:
                await asyncio.wait_for(
                    self._wake_event.wait(), timeout=self._idle_reconnect_delay
                )
                _LOGGER.info("AFU Scale: 广播唤醒，立即连接")
            except asyncio.TimeoutError:
                _LOGGER.debug(
                    "AFU Scale: %d 秒无广播，兜底重连", self._idle_reconnect_delay
                )

    async def _connect_and_listen(self) -> None:
        async with self._connect_lock:
            device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            if device is None:
                # 代理尚未重新发现秤（主动断开后 ESPHome 会删除设备记录），
                # 不能静默放弃：标记"设备丢失"，由 _run 短周期重试，
                # 直到代理重新扫描到秤的广播并恢复 connectable 记录。
                _LOGGER.debug("AFU Scale: 设备未在蓝牙集成中出现，稍后重试")
                self._device_missing = True
                return
            self._device_missing = False
            try:
                client = await establish_connection(
                    BleakClient,
                    device,
                    self.address,
                    timeout=CONNECT_TIMEOUT,
                    max_attempts=CONNECT_ATTEMPTS,
                )
            except BleakError as exc:
                _LOGGER.warning("AFU Scale: 连接失败 %s: %s", self.address, exc)
                return
            self._client = client
            _LOGGER.info("AFU Scale: 已连接 %s", self.address)

        try:
            await self._subscribe(client)
            # 保持连接。不再主动断开：实测主动断开会让 ESPHome 代理
            # 删除设备记录（"Deleting unpaired device"），导致之后
            # 拿不到 connectable 记录而永久失联。
            while client.is_connected and not self._shutdown:
                await asyncio.sleep(2)
        finally:
            self._client = None
            self._set_measuring(False)
            # 断连后需要探测重连确认状态
            self._needs_probe = True
            # 断连时帧流自然停止，由 _check_stream_stopped 超时置未充电，
            # 这里不做直接重置（避免 BLE 抖动误报）。
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    async def _subscribe(self, client: BleakClient) -> None:
        await client.start_notify(NOTIFY_CHAR_UUID, self._on_notify)
        # 订阅后先写一次用户档案命令（AC 27 ... D0）启用 BIA。
        # 实测：档案命令只"武装"下一次测量，每次新称重都需重发（见 _on_notify）。
        await self._write_profile(client, "连接初始化")

    def _build_profile_cmd(self) -> bytes:
        try:
            offset_qh = round(time.localtime().tm_gmtoff / 900)
        except AttributeError:
            offset_qh = 32  # 兜底 UTC+8
        return build_profile_command(
            epoch_seconds=int(time.time()),
            utc_offset_quarter_hours=offset_qh,
            height_cm=int(round(self.height_cm)),
            age=int(self.age),
            sex=1 if self.male else 2,
        )

    async def _write_profile(self, client: BleakClient, reason: str) -> None:
        """向 FFB1 写入用户档案命令，武装下一次 BIA 测量。"""
        cmd = self._build_profile_cmd()
        async with self._profile_lock:
            try:
                await client.write_gatt_char(WRITE_CHAR_UUID, cmd, response=False)
                self._last_profile_at = time.monotonic()
                _LOGGER.info("AFU Scale: 已发送用户档案命令（%s，启用 BIA）: %s",
                             reason, cmd.hex(" "))
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("AFU Scale: 用户档案命令发送失败（%s）: %s", reason, exc)

    def _schedule_rearm(self) -> None:
        """新称重开始时重发档案命令（在事件循环里异步写，不阻塞通知回调）。"""
        client = self._client
        if client is None or not client.is_connected:
            return
        # 距上次发送太近（<3 秒）则跳过，避免抖动重复写
        if time.monotonic() - self._last_profile_at < 3:
            return
        self.hass.async_create_task(self._write_profile(client, "新称重"))

    def _on_notify(self, _characteristic, data: bytes) -> None:
        """bleak 通知回调（在事件循环中调用）。"""
        data = bytes(data)
        if self.raw_data_entity is not None:
            self.raw_data_entity.async_update_state(data.hex(" "))
        parsed = parse_packet(data)
        if parsed is None:
            # 无法解析的报文也视为"有帧"（计入停帧判定，不计心跳）
            self._packet_arrived(heartbeat=False)
            return
        weight_kg, is_stable, impedance, battery, charging = parsed

        # D6 阻抗帧诊断：dump 原始报文 + 各 ADC 通道，核对取值通道是否与秤一致。
        # 同一帧内容重复推送，仅在内容变化时记录一次（避免刷屏）。
        if len(data) >= 20 and data[18] == OPCODE_IMPEDANCE:
            hexstr = data.hex(" ")
            if hexstr != self._last_d6_logged:
                self._last_d6_logged = hexstr
                count = data[2]
                channels = []
                if count > 0 and 4 + count * 2 <= len(data):
                    channels = [(data[4 + i * 2] << 8) | data[5 + i * 2] for i in range(count)]
                _LOGGER.info(
                    "AFU D6 原始: %s | 通道数=%d 各通道Ω=%s 选用=%dΩ 嵌重=%s",
                    hexstr, count, channels, impedance,
                    f"{weight_kg:.2f}kg" if weight_kg is not None else "无",
                )

        # 帧流计时：心跳帧（体重=0）计入充电判定，称重帧（体重>0）打断计数
        self._packet_arrived(heartbeat=(weight_kg is None))

        # 充电状态只由帧流时长模型判定（见 _packet_arrived），
        # 绝不从完成帧的单个 bit 判定——那个 bit 是阻抗数值的一部分。

        if weight_kg is None:
            # 体重=0（空闲/离秤）：标记无人，下次有人上秤时重发档案命令武装 BIA
            self._person_on = False
            return

        # 有人上秤：档案命令只武装一次测量，每次新称重开始都要重发，
        # 否则第二次起秤只报体重、不测阻抗（屏幕无 "..." 等待符号）。
        if not self._person_on:
            self._person_on = True
            self._schedule_rearm()

        _LOGGER.debug(
            "AFU Scale: %.2fkg stable=%s impedance=%dΩ charging=%s",
            weight_kg, is_stable, impedance, charging,
        )
        self._set_measuring(True)
        self._last_data_at = time.monotonic()
        if self._idle_handle is not None:
            self._idle_handle.cancel()
        self._idle_handle = self.hass.loop.call_later(15, self._idle_timeout)

        values = self._compute_bia(weight_kg, impedance)
        values["weight"] = weight_kg
        values["stable"] = 1.0 if is_stable else 0.0
        if impedance:
            # 只在测得有效阻抗时更新阻抗实体；阻抗变化时提示一次（避免每帧刷屏）
            values["impedance"] = impedance
            if impedance != self._last_impedance_logged:
                self._last_impedance_logged = impedance
                _LOGGER.info("AFU Scale: 测得阻抗 %dΩ，体重 %.2fkg", impedance, weight_kg)
        values["timestamp"] = dt_util.utcnow()
        for key, entity in self.entities.items():
            if key in values:
                entity.async_update_state(values[key])

    def _idle_timeout(self) -> None:
        """连续 15 秒无新数据时，把"测量中"置 False。"""
        self._idle_handle = None
        if time.monotonic() - self._last_data_at >= 15:
            self._set_measuring(False)

    # ------------------------------------------------------------------ #
    # 充电判定（时长模型）
    # ------------------------------------------------------------------ #

    def _packet_arrived(self, heartbeat: bool) -> None:
        """任何报文到达时调用。

        电池供电被唤醒后发约 15-18 秒体重=0 空闲帧即休眠；外接电源持续发
        体重=0 心跳帧不休眠。两种帧内容完全相同，只能靠持续时长区分：
          - 体重=0 帧流持续 >= CHARGING_CONFIRM_SECONDS 秒 -> 充电中
          - 出现体重>0 帧或帧流中断（间隔 > CHARGING_GAP_RESET 秒）-> 重新计时
          - 停帧 CHARGING_OFF_AFTER 秒 -> 未充电
        """
        now = time.monotonic()
        if heartbeat:
            if self._zero_stream_start is None or now - self._last_packet > CHARGING_GAP_RESET:
                # 帧流中断或刚开始，重新计时
                self._zero_stream_start = now
            if not self.charging and now - self._zero_stream_start >= self._charging_confirm:
                self._set_charging(True)
        else:
            # 称重帧（体重>0）：打断体重=0 帧流计时（充电状态本身不在此重置）
            self._zero_stream_start = None
        self._last_packet = now

        # 重新调度"停帧检测"
        if self._off_handle is not None:
            self._off_handle.cancel()
        self._off_handle = self.hass.loop.call_later(
            CHARGING_OFF_AFTER, self._check_stream_stopped
        )

    def _check_stream_stopped(self) -> None:
        """帧流停止超时：判定未充电。"""
        self._off_handle = None
        if time.monotonic() - self._last_packet >= CHARGING_OFF_AFTER:
            if self.charging:
                self._set_charging(False)
            self._zero_stream_start = None

    def _compute_bia(self, weight_kg: float, impedance: float) -> dict[str, float]:
        """BIA 身体指标计算（移植 openScale AfuB1Lib，已对照官方 App 真值验证）。

        有有效阻抗时用官方算法推导体脂及身体成分；无阻抗时回退 Deurenberg
        无阻抗公式 + 简单估算（仅供参考）。
        """
        if self.height_cm <= 0:
            return {}
        height_m = self.height_cm / 100.0
        bmi = weight_kg / (height_m * height_m)
        sex_flag = 1 if self.male else 0  # 公式约定 1=男 0=女

        fat = None
        if impedance and impedance > 0:
            fat = body_fat_percent(weight_kg, self.height_cm, self.age, sex_flag, impedance)
            if fat is not None:
                # 套用本机校准偏移（对着设备显示值校准），再钳制/取整
                fat = max(5.0, min(80.0, round(fat + self._fat_calibration, 1)))

        if fat is not None:
            values = {"bmi": bmi, "body_fat": fat}
            comp = body_composition(sex_flag, self.age, self.height_cm, weight_kg, fat)
            if comp is not None:
                values["water"] = comp["water"]
                values["protein"] = comp["protein"]
                values["bone"] = comp["bone"]
                # 肌肉量（kg）= 骨骼肌率 × 体重
                values["muscle"] = comp["skeletal_muscle_pct"] / 100.0 * weight_kg
            else:
                values.update(self._simple_composition(weight_kg, fat))
            return values

        # 无阻抗回退：Deurenberg 体脂 + 简单估算
        sex_offset = -10.8 if self.male else 0.0
        fat = max(5.0, min(55.0, 1.20 * bmi + 0.23 * self.age + sex_offset - 5.4))
        values = {"bmi": bmi, "body_fat": fat}
        values.update(self._simple_composition(weight_kg, fat))
        return values

    def _simple_composition(self, weight_kg: float, fat: float) -> dict[str, float]:
        """无官方成分结果时的简单估算（仅供参考）。"""
        water = max(35.0, min(75.0, 69.7 - fat * 0.55))
        bone = max(1.5, min(5.5, weight_kg * (0.047 if self.male else 0.040)))
        protein = max(10.0, min(24.0, 16.0 + (water - 50.0) * 0.12))
        muscle = max(0.0, weight_kg * (1.0 - fat / 100.0) - bone)
        return {"water": water, "muscle": muscle, "protein": protein, "bone": bone}
