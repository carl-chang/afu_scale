"""AFU 体脂秤集成常量"""

DOMAIN = "afu_scale"

CONF_HEIGHT_CM = "height_cm"
CONF_SEX = "sex"
CONF_AGE = "age"

DEFAULT_HEIGHT_CM = 175
DEFAULT_SEX = "male"
DEFAULT_AGE = 29

# GATT 服务 / 特征
SERVICE_UUID = "0000ffb0-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID = "0000ffb2-0000-1000-8000-00805f9b34fb"
WRITE_CHAR_UUID = "0000ffb1-0000-1000-8000-00805f9b34fb"

# 报文魔数 / 帧类型（帧类型在字节 [18]，不是 [2]）
PACKET_MAGIC = 0xAC
OPCODE_WEIGHT = 0xD5      # 体重帧
OPCODE_IMPEDANCE = 0xD6   # 阻抗帧（BIA 测量结果）
OPCODE_HISTORY = 0xD8     # 历史记录（忽略）
OPCODE_SETTINGS = 0xDF    # 设置（忽略）
PROFILE_OPCODE = 0xD0     # 用户档案命令（phone -> scale）

# 用户档案命令（AC 27 ... D0）：订阅 FFB2 后必须写入 FFB1，
# 否则秤只报体重、永不发 D6 阻抗帧（即不进入 BIA 测量，屏幕无 "..." 等待符号）。
# 结构见 coordinator.build_profile_command。sex: 1=男 2=女。

# 连接参数（默认值，可在集成选项中修改）
CONF_RECONNECT_DELAY = "reconnect_delay"
CONF_IDLE_RECONNECT_DELAY = "idle_reconnect_delay"

DEFAULT_RECONNECT_DELAY = 10        # 充电中的快速重连（保持心跳帧流）
DEFAULT_IDLE_RECONNECT_DELAY = 600  # 待机无密集广播时的兜底重连（正常由密集广播即时唤醒）

# 待机会话空闲多久后主动断开（固定值，无需用户配置）
IDLE_HOLD_TIME = 45

CONNECT_TIMEOUT = 30
CONNECT_ATTEMPTS = 3

# 充电判定（时长模型，实测）：
#   电池供电时秤被唤醒后会发约 15-18 秒体重=0 的空闲帧，然后休眠停帧；
#   外接电源（充电）时秤持续发体重=0 心跳帧，永不休眠。
#   两种帧内容完全相同，无法靠单帧区分，只能靠"持续时长"：
#   体重=0 帧流持续超过电池空闲窗口（>30 秒）才判定为充电。
CHARGING_CONFIRM_SECONDS = 30   # 体重=0 帧流持续 30 秒 -> 充电中（避开电池空闲误判）
CHARGING_OFF_AFTER = 10         # 停帧 10 秒 -> 未充电
CHARGING_GAP_RESET = 5          # 帧间隔超过 5 秒视为帧流中断，重新计时

# 充电确认时长可在选项中调整（电池空闲帧约 15-18 秒，设太小会误判充电）
CONF_CHARGING_CONFIRM = "charging_confirm_seconds"

# 体脂校准偏移（百分点）：官方公式与本机设备存在因人而异的固定偏差，
# 对着设备显示值校准一次即可（如设备比公式低 1.3，则填 -1.3）。多人时每用户各 calibrate。
CONF_FAT_CALIBRATION = "fat_calibration"
DEFAULT_FAT_CALIBRATION = 0.0
