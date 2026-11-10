# AirDrop 端到端验收（Mac ↔ OnePlus 13T）

本文是 OnePlus 13T（CPH2723 / OxygenOS 16.1.0）移植的 AirDrop 验收手册：主机侧 AWDL 发现工具、手机侧证据采集、通过/失败/无法判定的判据，以及 2026-11-10 的基线测量结果。

验收对象是**真实 Apple AirDrop 对端链路**，不是 Wi-Fi 上的普通 mDNS：主机是 macOS，发现走 `awdl0`；手机侧以 `mosey0` / `opairshare_*` 驱动节点、`config-trace`、`OShareAirDrop` 日志为准。

> 文件名说明：本文档使用 `docs/AIRDROP-ACCEPTANCE.md`。仓库 `.gitignore` 忽略 `/docs/*-VERIFICATION.md`，沿用 `docs/COEX-ACCEPTANCE-2026-10-22.md` 的命名风格可保证文档被 git 跟踪。

标注约定：**[实测]** 本次命令真实输出；**[推断]** 由实测推导；**[未验证]** 尚未跑通或没有条件跑。

---

## 1. 环境与前置条件

| 项 | 要求 |
| --- | --- |
| 主机 | macOS（本次 macOS 26.5.2 / arm64），Wi-Fi 开启，`awdl0` 存在且 active，有 link-local IPv6 |
| Python | `python3`（仅标准库即可跑扫描/判定；发送端需要额外 venv） |
| 手机 | adb 可达、KernelSU `su` 可读；采集脚本不需要解锁、不需要屏幕操作 |
| 可选 | OpenDrop venv（仅 Mac -> 手机 发送需要） |

主机自检：

```bash
ifconfig awdl0 | head -5          # 需要 UP / status: active / inet6 fe80::...
python3 tools/verify/airdrop_scan.py --selftest-only
```

**[实测]** 本次基线自检输出：

```text
selftest=ok (registered on awdl0(if=16), browse saw ['opairshare-selftest-...'])
peers=0
verdict=selftest-ok
```

---

## 2. 工具清单（`tools/verify/`）

| 文件 | 作用 |
| --- | --- |
| `airdrop_scan.py` | Mac 侧 AWDL 发现：ctypes 调用系统 DNS-SD API（`DNSServiceBrowse/Resolve/GetAddrInfo`），**显式绑定 `awdl0` ifindex**，输出结构化 JSON；内置 AWDL DNS-SD 自检 |
| `collect_phone_evidence.py` | 手机侧只读证据包：adb 只读 + `su -c` 读，脚本经 stdin 执行、不落盘到手机；输出 `phone.json` + `raw/` 原件 |
| `judge.py` | 判定器：把扫描 JSON + 手机证据 + 扫描窗口前后的 `mosey0` 计数增量合成判定，输出 `verdict.json` / `verdict.md` |
| `run_verification.sh` | 一键编排：计数器快照 → AWDL 扫描 → 手机证据 → 判定（可选发送），产物全部落在 `--out` 目录 |
| `airdrop_send.py` | **实验性** Mac -> 手机 发送：用本工具扫描结果生成 `discover.last.json`，再调用 OpenDrop 的 TLS `/Ask`+`/Upload` |
| `setup_mac_env.sh` | 安装 OpenDrop venv（`tools/verify/.venv`，git-ignored）并做运行检查 |
| `selftest.py` | 判定逻辑自测（synthetic fixtures，不需要设备）：pass / fail / undetermined / harness-error 五类断言 |

`.venv/`、`.opendrop-home/`、`runs/` 已由 `tools/verify/.gitignore` 忽略，不会被提交。

---

## 3. 一键验收

```bash
# 完整一轮：AWDL 自检 + 30s 扫描 + 手机证据 + 判定
tools/verify/run_verification.sh --duration 30

# 指定输出目录 / 手机序列号 / 期望 AirDrop 名称
tools/verify/run_verification.sh --duration 30 --out /tmp/run1 \
    --serial ba614ca1 --expect CPH2723

# 只做主机 AWDL 自检（很快，用于判断“主机工具是否可用”）
tools/verify/run_verification.sh --preflight-only

# 只看主机扫描，不连手机
tools/verify/run_verification.sh --skip-phone

# 发现通过后，尝试 Mac -> 手机 发送
tools/verify/setup_mac_env.sh
tools/verify/run_verification.sh --send /tmp/hello.txt
```

输出目录结构：

```text
<out>/
  transcript.log              # 本次全部命令输出
  scan.json                   # Awdl 扫描结构化结果（peers/自检/主机信息）
  phone/counters-before.json  # 扫描前 mosey0 计数
  phone/counters-after.json   # 扫描后 mosey0 计数
  phone/phone.json            # 手机结构化证据
  phone/raw/                  # logcat / 驱动节点 / startup-trace / config-trace 等原件
  phone-evidence.tar.gz       # 上述证据包的单文件打包
  verdict.json                # 判定结果（检查项、缺条件、下一步）
  verdict.md                  # 判定摘要（人读）
  send.json                   # 仅 --send 时生成
```

退出码：`0` pass、`1` fail、`2` undetermined、`3` harness error（环境/工具不可用）。

分步运行：

```bash
python3 tools/verify/airdrop_scan.py --duration 30 --json /tmp/scan.json
python3 tools/verify/collect_phone_evidence.py --out /tmp/phone
python3 tools/verify/judge.py --scan /tmp/scan.json --phone /tmp/phone/phone.json \
    --out /tmp/verdict.json --markdown /tmp/verdict.md
python3 tools/verify/selftest.py        # 判定逻辑回归
```

---

## 4. 为什么可以相信这是 AWDL 上的 AirDrop 发现

普通 Wi-Fi 上的 `_airdrop._tcp` mDNS 不等于 AirDrop。本工具用三层证据约束：

1. **接口绑定**：所有 DNS-SD browse/resolve/address 调用都显式传 `awdl0` 的 interface index（本次 `if=16`）。`en0` 上的 mDNS 结果不会被计入。
2. **AWDL DNS-SD 自检（每次扫描前）**：在 `awdl0` 上注册一个一次性 `_opairshare-selftest._tcp` 服务再自己 browse 回来；同时从 `en0` browse 同一服务应不可见。
   **[实测]** `seen_on_awdl=True, seen_on_other=False` → 主机 mDNSResponder 的 AWDL 通路可用，且结果按接口隔离。自检失败时判定直接给 `harness-error`，不会把“主机工具坏了”误判成“手机没广播”。
3. **真实 AirDrop 记录形态 + 身份判定**：`_airdrop._tcp` 的 SRV 目标通常是 UUID 形式的 `.local` 主机名、随机 TLS 端口、`TXT` 可能为空。扫描 JSON 会保留 `instance / host / port / addresses / txt / ifindex / modes / neighbor_mac / eui64_mac / self_advertisement` 和事件时间戳 `first_seen/last_seen/event_count`（DNS-SD 层“帧日志”）。工具还会解析 SRV 的 AAAA（macOS 的 `sockaddr_in6` 带 `sin6_len`，解析需要按 BSD 布局处理），从 link-local 地址的 EUI-64 反推 MAC，用于：
   - **排除本机环回广告**：MAC 与主机 `awdl0` MAC 相同 ⇒ `self_advertisement=true`，判定器直接排除（本机 mDNSResponder 会把 sharingd 自己的注册环回给本进程，这不是空口对端）。
   - **确认手机身份**：MAC 与手机 `mosey0` 的 MAC（从 `/sys/class/net/mosey0/address` 采集）相同 ⇒ 高置信度 `pass`，不需要名字匹配。

   **[实测]** 12:33:37 首次看到一条 `_airdrop._tcp` 记录（`id=2922216c3b38`、UUID host、`port=16930`、`TXT={}`），12:41 起本机 sharingd 的同形记录（`id=5557569ec6b1`、`host=86d22ad2-...local.`、`port=16930`、`MAC=22:bc:a8:2c:3f:9d`）在 `awdl0` 环回持续可见；两者都被识别为本机广告（`self_advertisement=true`）而不是手机。

**为什么不用 `dns-sd` 命令行**：`dns-sd` 输出在非 tty 下是全缓冲，脚本拿不到实时事件（本机实测重定向/管道后始终空输出）。因此工具直接调用同一套 `DNSService*` API。

`MAC` 说明：AirDrop 的 mDNS 记录里没有 MAC。扫描结果里的 `neighbor_mac` 来自主机 `ndp` 邻居表（可选补充证据）；服务发现本身只保证 service instance / SRV host / port / IPv6。

---

## 5. 判定标准

### 5.1 总原则

- **只有看到 `_airdrop._tcp` 且能关联到手机**才判 `pass`。
- 手机没建立 AWDL 会话（没有 vdev / 没有 `mosey0` / 广告未发出）时，判 `undetermined`（不是移植失败，而是“还没到能测的条件”）。
- 主机 AWDL/DNS-SD 自检失败时判 `harness-error`，并明确写缺什么。
- 手机自称广播、但扫描窗口内没有任何广告且 `mosey0` 发送增量为 0 时，判 `fail`（这是可复现的“没发出去”）。

### 5.2 决策矩阵

| 主机自检 | 扫描到 `_airdrop._tcp`（awdl0，排除本机环回） | 手机 AWDL 会话 | `mosey0` tx 增量 | 判定 | 典型原因 |
| --- | --- | --- | --- | --- | --- |
| 失败 | — | — | — | `harness-error` | 主机 awdl0/DNS-SD 不可用，先修主机 |
| 通过 | 有，peer MAC == 手机 `mosey0` MAC，或名称/模型匹配 | 任意 | 任意 | `pass`（high） | 真实发现成功 |
| 通过 | 有且只有 1 个 | active | > 1024 B | `pass`（medium） | 无法比名，但手机确实在发数据帧 |
| 通过 | 有但无法关联 | active | — | `undetermined` | 需要 `--expect`/名称，或列表里有多台 Apple 设备 |
| 通过 | 只在非 awdl0 接口看到 | — | — | `undetermined` | 不是 AWDL 证据 |
| 通过 | 只有本机环回广告（`self_advertisement`） | 任意 | 任意 | 不算发现；见下两行 | 本机 sharingd 的自注册会环回，已排除 |
| 通过 | 无（排除本机后） | active（vdev≠255 / 有 mosey0） | 约 0 | `fail` | 手机宣称广播但数据面没发 `_airdrop._tcp` |
| 通过 | 无（排除本机后） | inactive（vdev=255 / 无 mosey0） | 0 | `undetermined` | 手机还没建立 AWDL 会话 |
| 通过 | 无 | 无手机证据 | — | `undetermined` | 无法区分“手机没广播”和“工具问题” |

扫描时 `awdl0` 与 `any+awdl` 两种 browse 并发执行（共 `--duration` 秒），同一 peer 用 `modes` 字段标注来源；只有 `awdl0` 来源的 peer 才算数。

`pass` 的两种置信度：

- **high**：扫描到的 peer 的 instance/SRV host/TXT 包含手机 AirDrop 名称候选（默认 `ro.vendor.oplus.market.enname` → `ro.product.model`，本机为 `CPH2723`；或 `settings get global opairshare_airdrop_name_hex` 解码值）。
- **medium**：只看到 1 个 awdl0 peer、手机侧 AWDL 会话 active、且扫描窗口内 `mosey0` 确有发送（`tx` 增量 > 0）。缺少任一条件都不会判 pass。

### 5.3 手机侧判据（与 Lead 约定）

`phone.json` 结构化输出以下字段（全部只读采集）：

| 字段 | 来源 | 意义 |
| --- | --- | --- |
| `awdl.target_state_raw` | `/sys/module/qca_cld3_peach_v2/parameters/opairshare_awdl_target_state` | `armed=1` 表示 AWDL 目标会话已武装 |
| `awdl.channel_state_raw` | `.../opairshare_channel_state` | `accepting/vdev/freq`，`vdev=255` 表示没有 AWDL vdev |
| `awdl.rx_mac_filter_raw` | `.../opairshare_awdl_rx_mac_filter` | `armed/active` 表明接收过滤已生效 |
| `awdl.mosey0` | `/sys/class/net/mosey0/{ifindex,statistics/*}` | AWDL 数据接口是否存在、收发字节 |
| `native_start.trace_lines` | `/data/adb/opairshare/config-trace.log` | `resolved_mosey_start_5` = 包装器已装；**`field5_true` = 原生 `mosey_start` 真被调用** |
| `startup.stages / last_stage` | `startup-trace.log` | `RECEIVE_HOST_READY` / `RECEIVE_GATE_OPEN` 等 |
| `logcat.startup_stages / last_startup_stage` | `logcat` 过滤 `OShareAirDrop` | 桥接侧最后阶段（注意环形缓冲可能已滚动） |
| `supervisor.*` | `supervisor.log`（只取最近一次 `SUPERVISOR_START` 之后） | 当前会话的 `PROVIDER_READY` / `COEX_BLOCKED` / 后台接收宿主状态 |
| `counters-before/after.json` | `mosey0` 计数快照 | 扫描窗口内手机到底发没发数据帧 |

> 说明：`field5_true` 是 native 包装器真正执行过的判据。只有 `resolved_mosey_start_5` 而没有 `field5_true` 时，说明 mosey 的发现/接收请求没有调用原生 `mosey_start`，AWDL 无从启动。

---

## 6. 基线测量（2026-11-10，真实设备）

调试期间手机服务栈被并行反复 start/stop，因此基线按时间记录了两个真实快照；完整脱敏摘要见 `tools/verify/baseline/2026-11-10-baseline.json`：

- 设备：CPH2723 / Android 16 / `CPH2723_16.0.9.401(EX01)` / 内核 6.6.118 / boot `32488d75-...`
- 主机：macOS 26.5.2 arm64，`awdl0` UP（ifindex=16），Wi-Fi On，AirDrop 模式 `Contacts Only`（只影响“别人找我”，不影响我找别人）

### 快照 A（12:37–12:38，手机 AWDL 会话活动）：**FAIL**

命令：`tools/verify/run_verification.sh --duration 30`

| 检查项 | 结果 | 实测值 |
| --- | --- | --- |
| 主机 AWDL 自检 | pass | register+browse 在 `awdl0`(if=16) 成功，`en0` 不可见 |
| 扫描 | — | 30s（`awdl` + `any+awdl` 并发）0 个 `_airdrop._tcp` peer |
| 手机 AWDL 会话 | pass | `armed=1 fault=0 vdev=3 peers=0`；`channel_state ... accepting=1 vdev=3 freq=5745`；`rx_mac_filter used=1 armed=1 active=1` |
| `mosey0` | pass | 存在，ifindex=65，扫描后 `tx_bytes=936` / `rx_bytes=371204` |
| native 启动 | pass | `config-trace`：`adapter_loaded`、`resolved_mosey_start_5`、`app_requested_channel`、`fixed_channel_149_original_protocol`、**`field5_true`**、`original_start_success` |
| 接收宿主 | pass | `startup-trace` 最后阶段 `RECEIVE_GATE_OPEN` |
| 数据面计数增量 | warn | 扫描窗口（约 39s）`mosey0 rx +55352 B / tx +0 B`（`rx_pkts +101 / tx_pkts +0`） |
| Wi-Fi 共存 | warn | STA 5180MHz，coex `same149` 期望 5745MHz |

判定：**FAIL** —— 手机侧 AWDL 会话与原生 `mosey_start` 都已建立，但扫描窗口内 Mac 没有收到手机的 `_airdrop._tcp` 广播，且手机 `mosey0` 发送增量为 0。

### 快照 B（12:46，手机 AWDL 会话被拆除）：**UNDETERMINED**

同一时段手机侧变为 `armed=0 vdev=255`、`mosey0` 不存在（服务栈被重新 start/stop），判定为 `undetermined`：此时根本没有可测的广播。

**[实测]** 该快照扫描仍能看到 1 条本机 sharingd 的 AirDrop 环回广告（`id=5557569ec6b1`、UUID host、`port=16930`、`MAC=22:bc:a8:2c:3f:9d` 与主机 `awdl0` 相同）。判定器将其标记 `self_advertisement` 并排除，没有误判为 `pass`。

### 关键横向观察

- **Mac -> 手机 方向的数据帧是通的**：12:41 快照里手机 `mosey_daemon` 的 `synthetic_mdns_services` 出现了 `_airdrop._tcp.local` 的 mDNS 响应（mDNS 源 `fe80::20bc:a8ff:fe2c:3f9d` = 本机 `awdl0`），说明手机能收到 Mac 的 AirDrop 广告/mDNS 数据帧。
- **手机 -> Mac 方向没有广播证据**：所有快照中都没有出现以手机 `mosey0` MAC（`6a:c4:73:42:fa:c5`）为来源的 `_airdrop._tcp` 记录；手机侧 `tx` 增量 0～70 B、`mosey_daemon` 的 `max_data_tx_frame_count=0`。
- **[推断]** 当前发现门槛的阻塞点在手机侧“AirDrop 广告没有从空口发出”，而不是 Mac 工具或 AWDL 管理帧同步（手机能看到 Mac 的 peer、`armed=1`、`mosey0` 数据 RX 正常）。

## 7. Mac -> 手机 发送（实验性）

前提：发现判定为 `pass`，且手机接收宿主已开放（`startup-trace` 有 `RECEIVE_GATE_OPEN`）。

```bash
tools/verify/setup_mac_env.sh                  # 一次性：装 OpenDrop venv
python3 tools/verify/airdrop_scan.py --duration 20 --json /tmp/scan.json
python3 tools/verify/airdrop_send.py --scan /tmp/scan.json --file /tmp/hello.txt --out /tmp/send.json
# 或直接：tools/verify/run_verification.sh --send /tmp/hello.txt
```

实现方式：本工具用系统 DNS-SD 的扫描结果生成 `~/.opendrop/discover.last.json`，再调用 `opendrop send -r 0`（OpenDrop 只负责 TLS `/Ask` + `/Upload`），从而绕开 OpenDrop 自带 `zeroconf` 发现在新 macOS 上的不确定性。

结果解析（`send.json.reason`）：

- `receiver accepted and upload completed` → 发送成功；
- `receiver declined the invitation` → 手机侧拒绝/未确认（锁屏时无人确认也算这个方向）；
- 其他 → 记录 `stdout_tail` / `opendrop-send.log`，按阶段（连接、TLS、`/Ask`、`/Upload`）排查。

**[未验证]** 端到端发送在本次基线条件下没有跑通过（发现门槛未过）。**已实测** OpenDrop 0.13.0 在 macOS 26 上可安装、`find` 可启动、venv 检查通过。

---

## 8. 手机 -> Mac 接收（手工步骤，未验证）

1. 主机保持 AirDrop 可被接收（本机当前为 `Contacts Only`，按 Lead 约定第一阶段不改）。
2. 主机运行 `opendrop receive`（用 `tools/verify/.venv`，`HOME` 指向 `tools/verify/.opendrop-home`），或直接使用系统 AirDrop。
3. 手机解锁 → OShare/Quick Share 分享面板选择文件 → 选择 Mac → Mac 侧确认。
4. 验收：Mac 收到文件且 SHA256 与源一致；手机侧 `OShareAirDrop` 出现对应传输事件。

**[未验证]** 该方向依赖手机解锁与 UI 确认；本次未执行。

---

## 9. 已知限制

- **mDNS 没有设备名/MAC**：`_airdrop._tcp` 只给 service instance、SRV host、端口和 TXT；人类可读设备名需要 TLS `/Discover`（由 `airdrop_send.py`/OpenDrop 路径负责）。MAC 只能从 `ndp` 邻居表补充。
- **自检证明的是主机 AWDL DNS-SD 通路，不是空口接收**：真机空口发现仍需“手机实际广播”作为对端；工具用“手机 `mosey0` tx 增量”把这两件事分开。
- **手机状态是动态的**：移植调试期间服务栈会被反复 start/stop；每次判定都带时间戳与快照，不能跨时间引用。
- **logcat 环形缓冲**：`OShareAirDrop` 行可能被滚掉；结构化判据以 `startup-trace.log` / `config-trace.log` / sysfs 节点为准。
- **本机广告会环回**：macOS 的 `mDNSResponder` 会把本机 sharingd 的 `_airdrop._tcp` 注册环回给本进程的 browse。扫描/判定已经用 `eui64_mac == 主机 awdl0 MAC` 标记并排除（`self_advertisement`），但**没有本机广告时也不能反推“工具坏了”**——以自检为准。
- **主机 UI 自动化被系统权限阻止**：AppleScript 打开 Finder AirDrop 窗口报 `-10004`（权限违例），无法用脚本稳定触发本机 AirDrop 面板；`/Discover`（设备名）也未在观察到记录时验证过。
- **发送/接收方向未端到端验证**（见上两节）。

---

## 10. 排障速查

| 现象 | 先看 |
| --- | --- |
| `harness-error`，`awdl0 present=False/up=False` | `ifconfig awdl0`；Wi-Fi 是否开启 |
| `harness-error`，自检失败 | mDNSResponder 是否正常（`pgrep -x mDNSResponder`）；换 `--selftest-only` 重跑 |
| 扫描 0 peer，手机 `native_start.field5_true=False` | mosey 没调用原生 `mosey_start`（见 `config-trace`） |
| 扫描 0 peer，手机 `awdl.vdev=255` / 无 `mosey0` | AWDL 会话未建立；看 `startup-trace` 与 `supervisor.log` 当前会话段 |
| 扫描 0 peer，手机 active 但 `mosey0` tx 增量≈0 | 广播没发出（Java 事件 ≠ 空口数据帧）；看 `mosey_daemon` 的 `data_tx_frame_count`/`synthetic_mdns_services` |
| 手机 `wifi_coex` warn | STA 需在 5745MHz（`same149`）；当前 5180MHz 时 AWDL 与 STA 不同信道 |
| 扫描有 peer 但判定 `undetermined` | 用 `--expect <手机名>`；多台 Apple 设备时按 instance/host/TXT 人工比对 |

---

## 11. 变更与边界

- 新增/修改仅限 `tools/verify/**` 与本文档；不涉及 `oshare/`、`module/`、`native/`、`kernel/`、`build/`。
- 设备操作仅 `adb` 只读与 `su -c` 读；不重启手机、不改设备文件、不安装 APK。采集脚本经 stdin 执行，不向手机写文件。
- 不自动修改主机 AirDrop 可见性设置（保持 `Contacts Only`）。

---

## 12. 最终验收记录（2026-11-10，OnePlus 13T）

同一套工具在正式模块包上完成最终验收：

- 发现：`tools/verify/run_verification.sh --duration 25 --expect CPH2723` →
  `pass`，扫到手机 `Android_XF9UP9A9.local.`（`_airdrop._tcp`，txt `flags=489`，非本机广告）。
- 接收（iPhone → 手机）：iPhone AirDrop 列表出现 `CPH2723`，发送照片后手机弹 OShare 确认，接受并保存成功。
- 发送（手机 → iPhone）：STA 5180MHz（AWDL 5745MHz 跨信道）时 iPhone 接受后传输超时；
  路由器 5G 改到信道 149（STA=AWDL=5745）后同一操作成功。
- 结论：跨信道共存只达到可发现，传输建议同信道（信道 149）；详见 `docs/ONEPLUS13T-PORT.md`。
