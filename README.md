# AFU 体脂秤集成 (AFU Body Scale)

将 **沃莱科技 / 蚂蚁阿福体脂秤（AFU-WL-TZ-A1）** 接入 Home Assistant 的自定义集成。

通过你已有的 ESP32 蓝牙代理（或 HA 自带蓝牙）**主动连接**体脂秤，订阅 GATT 通知并解析 `0xAC` 报文，实时上报体重及全套 BIA 身体指标（体脂率 / 水分 / 肌肉 / 蛋白质 / 骨量 / BMI）。

## 特性

- 经蓝牙代理主动连接体脂秤，订阅 `0xFFB2` 通知，解析 `0xAC` 报文（体重帧 `D5` / 阻抗帧 `D6`）
- **自动启用 BIA 体脂测量**：连接后写入用户档案命令，并在每次新称重时自动重发，确保每次都测阻抗
- 本地 BIA 计算（移植官方算法）：BMI、体脂率、水分率、肌肉量、蛋白质率、骨量
- **体脂校准偏移**可配置，对着秤的显示值校准一次即可与设备对齐
- "测量中" / "充电中" 二进制传感器（充电采用帧流时长模型，避免误判）
- 连接策略针对 ESPHome 蓝牙代理优化：保持长连接、不主动断开、广播密度唤醒、断连自动重连
- 集成自带品牌图标（`brand/`，需 HA 2026.3+）
- 中文实体命名，`afu` 前缀避免与其他体脂秤冲突
- 支持 UI 配置（config flow）与选项流（options flow），无需手改 yaml
- 附带开箱即用的 Lovelace 仪表盘示例（`dashboards/afu_scale_dashboard.yaml`）

## 前置条件

- **Home Assistant 2026.3 及以上**（集成图标需 2026.3+；需启用 Bluetooth 集成）
- **可连接的蓝牙控制器**之一：
  - ESPHome **蓝牙代理**（`bluetooth_proxy: active: true`），或
  - HA 自带 / USB 蓝牙适配器
- 体脂秤（广播名 `AFU-WL-TZ-A1`）

> 注意：本秤**不广播测量数据**，必须主动建立 GATT 连接才能读到数据。因此 `connectable=True` 的控制器是必需的，仅靠广播监听的被动方案（如 passive BLE）无法工作。

## 安装

### 方式一：手动复制

1. 将 `custom_components/afu_scale/` 整个文件夹复制到 HA 的 `config/custom_components/afu_scale/` 下
2. **完全重启 HA**（不是"重新加载"）

### 方式二：HACS / Marketplace 自定义仓库

- HACS → 自定义存储库 → 填入仓库地址 `https://github.com/carl-chang/afu_scale` → 类型选 *Integration* → 下载 → 重启 HA
- Marketplace → 右上角从链接添加，地址写 `https://github.com/carl-chang/afu_scale`

## 配置

设置 → 设备与服务 → 添加集成 → 搜索 **AFU Body Scale** → 填入：

| 字段 | 说明 |
|---|---|
| MAC 地址 | 体脂秤的 BLE 地址（如 `D0:5C:00:29:DC:8C`） |
| 身高 (cm) | 用于 BIA 计算 |
| 性别 | male=男 / female=女 |
| 年龄 | 用于 BIA 计算 |

> 找不到 MAC？用手机 App（如 nRF Connect）或 `bleak` 扫描广播名 `AFU-WL-TZ-A1` 即可。

### 选项（添加后可改）

设备与服务 → AFU 体脂秤 → **配置**，修改后集成自动重载：

| 选项 | 默认 | 范围 | 说明 |
|---|---|---|---|
| 重连间隔 `reconnect_delay` | 10 | 5–60 | 充电中断连后的重连间隔（秒） |
| 待机兜底重连 `idle_reconnect_delay` | 600 | 60–3600 | 待机无广播时的兜底重连间隔（秒），正常由密集广播即时唤醒 |
| 体脂校准偏移 `fat_calibration` | 0 | −15~15 | 对着秤显示体脂校准（设备比集成低 1.3 则填 −1.3） |
| 充电确认时长 `charging_confirm_seconds` | 30 | 15–120 | 体重=0 帧流持续此时长才判充电；调小更快显示充电，但小于约 18 秒可能误判 |

## 实体

| 实体 | 单位 | 说明 |
|---|---|---|
| `sensor.afu_ti_zhi_cheng_ti_zhong` | kg | 体重（实时，测量中持续更新） |
| `sensor.afu_ti_zhi_cheng_dian_zu_kang` | Ω | 电阻抗（BIA 实测） |
| `sensor.afu_ti_zhi_cheng_cheng_zhong_wen_ding` | - | 读数锁定（1=已稳定） |
| `sensor.afu_ti_zhi_cheng_bmi` | - | BMI |
| `sensor.afu_ti_zhi_cheng_ti_zhi_lv` | % | 体脂率 |
| `sensor.afu_ti_zhi_cheng_shui_fen_lv` | % | 水分率 |
| `sensor.afu_ti_zhi_cheng_ji_rou_liang` | kg | 肌肉量 |
| `sensor.afu_ti_zhi_cheng_dan_bai_zhi_lv` | % | 蛋白质率 |
| `sensor.afu_ti_zhi_cheng_gu_liang` | kg | 骨量 |
| `sensor.afu_ti_zhi_cheng_zui_jin_ce_liang_shi_jian` | - | 最近测量时间（诊断） |
| `sensor.afu_ti_zhi_cheng_yuan_shi_bao_wen` | - | 原始报文（诊断） |
| `binary_sensor.afu_ti_zhi_cheng_ce_liang_zhong` | - | 测量中（收到数据开，15s 无数据关） |
| `binary_sensor.afu_ti_zhi_cheng_chong_dian_zhong` | - | 充电中（帧流时长模型判定） |

> 实体 ID 由名称拼音自动生成，实际 ID 以 HA 中为准（开发者工具 → 状态 搜索 `afu`）。
> 报文不含电量数据，故**不提供电量实体**。

## 仪表盘

仓库附带示例仪表盘 [`dashboards/afu_scale_dashboard.yaml`](./dashboards/afu_scale_dashboard.yaml)（Mushroom 卡片 + 内置 `statistics-graph` 趋势图，所有数值带 `is_number()` 保护，实体未知时显示 "—"）。

**用法**

仪表盘 → 右上角铅笔→ 右下角 添加卡片→ 按卡片 → 手动

把本文件内容整体粘贴进去保存。

> 依赖：Mushroom 卡片（经 Marketplace / HACS 安装）；`statistics-graph` 为 HA 内置卡片，无需额外安装。

## 动态展示

站上秤测量时，体重卡片脉冲发光动画展示：

![afu](./static/afu.gif)

## 工作原理

本集成使用 HA 的 `bluetooth` 集成（`bluetooth.async_ble_device_from_address`）获取可连接设备，通过 `bleak` + `bleak-retry-connector` 建立 GATT 连接，订阅服务 `0xFFB0` 下的特征 `0xFFB2`（notify），解析以 `0xAC` 开头的报文。

### 启用 BIA（关键）

订阅后必须向 `0xFFB1` 写入 **用户档案命令 `AC 27 … D0`**（携带身高 / 年龄 / 性别 / 时间），秤才会进入体脂测量、发出 `D6` 阻抗帧；否则只报体重。该命令只“武装”下一次测量，因此集成在**每次新称重开始时自动重发**。

### 报文格式（`0xAC`，帧类型在字节 [18]）

| 帧类型 `[18]` | 含义 | 关键字节 |
|---|---|---|
| `0xD5` | 体重帧 | `[3:5]` 体重（`(b3-0x68)*65536 + b4*256 + b5`，0.001kg）；稳定标志 = `[2]` 的 bit7 |
| `0xD6` | 阻抗帧 | `[2]` 通道数；第 i 通道 = `[4+i*2 : 6+i*2]` 大端 Ω；体重嵌于 `[9:13]` 低 18 位 |
| `0xD8` / `0xDF` | 历史 / 设置 | 忽略 |

> 注意：`[6]` 恒为 `0x02`，**不能**当作稳定标志；稳定标志看 `[2]` 的 bit7。阻抗取 `D6` 帧的 ADC 通道（本机实测取第二通道与设备显示最吻合）。

### 连接策略

保持长连接、**不主动断开**（主动断开会让 ESPHome 代理删除设备记录导致失联）；秤自然休眠时连接由秤端终止。待机时被动监听广播，**3 秒内 ≥6 条密集广播**（称重 / 插电）即触发连接；断连后快速探测重连，代理未发现秤时短周期重试。

### 充电判定

电池供电被唤醒后发约 15–18 秒体重=0 空闲帧即休眠；外接电源持续发体重=0 心跳帧不休眠。两者帧内容相同，靠**持续时长**区分：体重=0 帧流连续满 `charging_confirm_seconds`（默认 30）判充电，停帧 10 秒判未充电。

## 目录结构

```
afu_scale/
├── custom_components/afu_scale/
│   ├── __init__.py         # 集成入口
│   ├── config_flow.py      # UI 配置 + 选项流
│   ├── const.py            # 常量
│   ├── coordinator.py      # BLE 连接 / 报文解析 / 档案命令 / 充电模型
│   ├── bia.py              # 官方 BIA 身体成分算法
│   ├── binary_sensor.py    # 测量中 / 充电中
│   ├── sensor.py           # 数据传感器实体
│   ├── manifest.json
│   ├── brand/              # 集成图标 / logo（HA 2026.3+）
│   └── strings.json / translations/
├── dashboards/
│   └── afu_scale_dashboard.yaml   # 示例仪表盘
├── hacs.json
└── README.md
```

## 已知限制

- BIA 指标需电池电压充足才能测出（硬件特性）：连续拔电测量数次后阻抗可能测不到，屏幕只显示体重，集成自动回退无阻抗公式（精度下降）；插电充 1–2 分钟后恢复。
- 体脂公式与设备存在因人而异的固定偏差，可用「体脂校准偏移」对着设备显示值校准；多人场景建议每人各校准一次。
- 女性体脂公式缺少实测样本（按男性公式近似）。
- 充电状态有约 30 秒确认延迟（防误判，可在选项调小）；未充电状态在停帧约 10 秒后回落。
- 报文不含电量数据，无法提供电量实体。

## 调试

- 日志关键字：`AFU Scale`；把集成日志级别设为 `debug` 可查看每帧报文与 D6 通道详情：
  ```yaml
  # 设置-工具-动作
  service: logger.set_level
  data:
    custom_components.afu_scale: info
  ```
- 连接问题先确认：秤与代理距离、手机 App 是否占用连接、代理 `active: true`。

## 开源协议

MIT License
