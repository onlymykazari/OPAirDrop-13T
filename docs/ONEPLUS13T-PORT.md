# OnePlus 13T（国际版 OxygenOS 16）移植说明

本分支把上游 OPAirDrop（面向一加 13 / ColorOS 的 v1.0.31）移植到 **一加 13T（CPH2723，OxygenOS
16.1.0 / Android 16，SM8750 sun，内核 6.6.118）**。上游实现、内核载荷与 Mosey APK 适配保持不变；
本次移植集中在系统互传包名、Mosey 的应用身份与 PackageManager 登记、LSPosed 作用域以及开机生命周期。

## 验证结果（2026-11-10，真机）

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| 全自动开机启动（免手动） | 通过 | `startup-trace.log`：`BOOT_START_ATTEMPT → AUTH_NOT_READY → PATCH_AUTH_READY → BOOT_START_READY → COEX_READY → RECEIVE_GATE_OPEN` |
| 驱动 / AWDL 会话 | 通过 | `opairshare_channel_state: accepting=1 vdev=3 freq=5745`；`wonder0/wondertap0/mosey0` UP |
| native 发现启动 | 通过 | `config-trace.log`：`field5_true 58->60`、`original_start_success` |
| Mac 侧 AWDL 发现手机 | 通过 | `tools/verify/run_verification.sh`：扫到 `Android_XF9UP9A9.local.`（`_airdrop._tcp`，txt `flags=489`） |
| iPhone → 手机 接收 | 通过 | iPhone AirDrop 列表出现 `CPH2723`，发送照片后手机弹出 OShare 接收确认，接受并保存成功 |
| 手机 → iPhone 发送 | 通过（STA 5745MHz 同信道） | 相册 → 分享 → 互传 → 选 iPhone → 发送，iPhone 接受并收到文件 |
| 跨信道共存（STA 5180 / AWDL 5745） | 可发现但发送不稳定 | 接收慢；发送在 iPhone 接受后超时失败。改到信道 149（STA=AWDL=5745）后立即正常 |

结论：**AirDrop 双向可用**。使用要求与上游一致——Wi-Fi STA 建议工作在 **5GHz 信道 149（5745MHz）**，
与 AWDL 同信道；跨信道的多信道共存（cross5g）只达到"可被发现"，传输不可靠。

## 移植点与根因

### 1. 系统互传包名（com.coloros.oshare → com.oneplus.oshare）

国际版系统互传为 `com.oneplus.oshare`（`/product/priv-app/OShare/OShare.apk`，v16.10.10），
内部类仍是 `com.oplus.oshare.*`，并保留 `com.coloros.oshare.*` activity-alias 兼容。
桥接侧改动：

- `Entry`、`BridgeMessenger`、`OShareSendingAssets`、`OShareSeedlingAssets`、`ReceiveFiles`、
  `scope.list`、UID 校验、`queries` 全部按实际安装包工作；`common.sh` 提供唯一的 `oshare_pkg()` 解析。
- UPK 模板身份按国际版更新：`OShareSending2.0.upk` id `268451948`（国行 `268451905`）、
  `OShareConfirm2.0.upk` id `268451947`（国行 `268451904`），改为 `(id,url)` 配对校验，两者都兼容。
- `OShareServer` service 在 manifest 中存在（`exported=false`，`foregroundServiceType=location`）；
  旧脚本用 `dumpsys package` grep 类名的判据无效（该方法只列带 intent-filter 的组件），已改为
  "`am startservice` + `dumpsys activity services` 出现存活 ServiceRecord"。
- 国际版 OShare 只在 `Settings.System.oshare_state` 为 `1`(且进程内缓存为 1) 或 `2` 时保持接收宿主，
  否则 `onStartCommand` 会重置设置并 `stopSelf()`。模块仅在宿主启动后不存活时写入 `2`，保存原值、
  停止时恢复，并在日志中显式记录。

### 2. Mosey 必须是系统应用（本次最大卡点）

国际版 ROM **自带** `/system_ext/priv-app/MoseyApp/MoseyApp.apk`（系统镜像内），但 PackageManager
从某次更新后不再登记它。真因不在 SELinux，也不在 app_v2 黑名单本身：

- PMS 的系统扫描路径缓存按 OEM 文件名 `MoseyApp.apk` 记录；模块 payload 却提供 `base.apk`
  （与国行一致），挂载后目录里只有 `base.apk`，扫描时按缓存路径找 `MoseyApp.apk` 失败：
  `PackageManager_MultiTaskDealer: Failed to scan /system_ext/priv-app/MoseyApp: Failed to collect certificates from .../MoseyApp.apk`。
- 把模块 payload 的系统基础 APK 改名为 OEM 的 `MoseyApp.apk` 后，PMS 立即登记：
  `flags=[ SYSTEM ... UPDATED_SYSTEM_APP ]`，进程 SELinux 域变为 `u:r:mosey_app:s0`，
  ROM 自带策略与 privapp 权限自动生效（`ACCESS_LOCAL_NETWORK`、`BLUETOOTH_PRIVILEGED`、
  `CONNECTIVITY_USE_RESTRICTED_NETWORKS` 等），不再需要任何 SELinux 放行或 system_server 豁免。
- 区域镜像还有 `/my_stock/etc/config/app_v2.xml` 的 `<disable pkg="com.google.android.mosey">`；
  `bin/appv2-override.sh` 在 post-fs-data 阶段用 `/my_manifest` 的 `enable(6)` 覆盖（与系统对
  `com.android.contacts` 的既有机制一致），并过滤掉可见路径上的 disable 规则。

模块侧相应改动：`callback.sh` / `mount-check.sh` / `common.sh` 同时接受 `MoseyApp.apk` 与 `base.apk`。

### 3. 不能伪造 requestNetwork（发现为空的根因）

此前移植为绕开 data-app 的特权限制，强制把 Mosey 网络请求对象标记为 active，导致 `byt.i` 走
"Network request already active. Ignoring." 分支，`ConnectivityManager.requestNetwork` 永不执行，
native daemon 拿不到链路信息，`UpdateMoseyConfig` 恒为空，`Synthetic SR TLVs` 为空——于是
AirDrop 广播不发出。改为真实调用 `requestNetwork` 后（配合 Mosey 成为系统应用自动获得权限），
iPhone 立即可见。`Entry.hookDiscoveryChannels` 现在只做固定 149 频道选择，不再伪造状态。

### 4. LSPosed 作用域命名

本机 LSPosed 为 Vector 分支，system_server 作用域包名是 **`system`**（不是 `android`）。判定依据：
已在 system_server 加载的其它模块 `scope.list`/DB 使用 `system`。模块 APK 的 `scope.list` 同时保留
`system`、`android`、两个 OShare 包名与 mosey；`native/OPAirShareLSPosed.java` 支持两种命名。

### 5. 开机生命周期

- Mosey 的 credential-encrypted 存储首次解锁前不可用，cold boot 的 provider/认证阶段会瞬时失败：
  `service.sh` 改为有界重试（最多 3 次，仅瞬态返回码、回滚完成才重试、等待首次解锁、可被显式 stop 取消）。
- 失败标记带 boot id：只抑制产生它的那次开机，新的开机自动再试一次；显式用户停止（空标记）仍持久。
- 认证失败路径不再留下 `callback-off` 标记（旧版本会因此静默跳过补丁）；OxygenOS 不会把 Mosey
  注册进 GMS，因此该阶段按显式日志"mounting callback patch without GMS registration"继续挂载补丁。
- `provider.sh release` 在接收开启或传输未空闲时不再 force-stop Mosey，避免杀掉 native AWDL caller
  （旧行为每 ~20s 触发一次 `Mosey caller is dead. Disabling mosey`）。
- 模块目录在 KernelSU 安装后的**第一次重启**可能被 magic mount 指向已删除 inode（系统视图 0 字节）；
  `mount-check.sh` 会报 "missing or empty system APK"。再重启一次即恢复稳定（本机实测）。

## 构建与安装

```sh
# 1) 桥接 APK（JDK 17）
cd oshare
export JAVA_HOME=/opt/homebrew/opt/openjdk@17
export GRADLE_USER_HOME="$PWD/../build/gradle-home"   # 或直接使用默认 ~/.gradle
export ANDROID_HOME="$HOME/Library/Android/sdk"
# 签名密钥库放在仓库外（build/ 不入库），口令通过本机环境变量传入：
#   KEYSTORE_PATH / KEYSTORE_PASS / KEY_ALIAS / KEY_PASSWORD
# 变量含义见 docs/BUILD.md；不要把口令写进仓库。
./gradlew :app:assembleRelease --offline
cd ..

# 2) LSPosed 配置助手
ANDROID_HOME="$HOME/Library/Android/sdk" python3 tools/build-lsposed.py

# 3) 装配（内核/Mosey 载荷取自 build/oneplus13s/module 的已验证栈）
python3 tools/package-oneplus13t.py
# -> dist/OPAirDrop-v1.0.31-oneplus13t.zip
```

安装：KernelSU / Magisk / APatch 中安装 ZIP → **重启两次**（第一次让模块目录稳定，第二次验证全自动启动；
或第一次重启后确认 `mount-check.sh` 输出正常再重启）。WebUI 设置与上游一致。

## 已知限制

- **跨信道共存不可靠**：STA 非 5745MHz 时（例如 5180MHz）AWDL 能发现但发送常超时；建议路由器
  5GHz 使用信道 149（5745MHz），与上游验证场景一致。跨信道修好前的性能优化不在本次范围。
- **Lockscreen 首次解锁**：cold boot 后需要至少解锁一次，模块会在解锁后自动完成启动（最多等 5 分钟）。
- 本次未改内核载荷与 Mosey APK 补丁；内核模块沿用已验证的老化构建，后续可按 `docs/PORTING.md` 用
  目标设备源码重建。
- OShare 的 `oshare_state=2` 在系统 UI 中可能呈现为"联系人/常开"；模块已保存并在停止时恢复原值，
  具体 UI 文案未逐一核对。
- Mac 侧验证工具在 `tools/verify/`，使用说明见 `docs/AIRDROP-ACCEPTANCE.md`。
