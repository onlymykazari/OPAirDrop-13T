# OnePlus 13T (CPH2723, OxygenOS 16.1.0) 移植工作笔记

上游仓库为权威基线：`github.com/Weverses/OPAirDrop`，当前分支 `oneplus13t-port`
基于 `28a3a1d`（v1.0.31）+ 前一 agent 的 WIP 提交 `7e93c6a`。

## 目标设备（已核实）

| 项 | 值 |
| --- | --- |
| 型号 | CPH2723（OnePlus 13T 国际版） |
| 系统 | OxygenOS 16.1.0 / `CPH2723_16.0.9.401(EX01)`，Android 16 / SDK 36 |
| SoC / 平台 | SM8750 / `ro.board.platform=sun` |
| 内核 | `6.6.118-android15-8-g2e6b9c3812c5`（与上游已验证基线同类） |
| Root | KernelSU（`u:r:ksu:s0`），metamodule `hybrid_mount` 6.2.0（opairshare 规则为 magic mount） |
| LSPosed | “Vector” 分支（zygisk_vector），scopes: mosey / com.oneplus.oshare / android 均已启用 |

## 关键差异（ColorOS 国行 vs OxygenOS 国际版）

- 系统互传：国行 `com.coloros.oshare`；本机 `com.oneplus.oshare`（`/product/priv-app/OShare/OShare.apk`，v16.10.10）。
  - APK 里仍有 `com.oplus.oshare.*` 类（`OShareApplication`、`ShareActivity`、`OShareServer`、`GrantUriActivity`）。
  - 资源同名：`assets/OShareConfirm2.0.upk`、`assets/OShareSending2.0.upk`。
  - 上游代码里若以 `com.oplus.oshare` 类名/资源为锚点，多数无需改；需要改的是包名/进程名/注册与 UID 校验。
- Google Quick Share（mosey）在本机不是系统预置包。模块把 `MoseyApp` 挂到
  `/system_ext/priv-app/MoseyApp`，mount 在 system_server namespace 可见（hybrid_mount state.json
  记录 successful_mounts），但 PackageManager **没有**把它当作 system/priv-app 扫描：
  `pm list packages -s` 无 mosey，`dumpsys package` 显示 codePath=/data/app、initiatingPackageName=com.android.shell、
  firstInstallTime=2026-11-10 10:52:07（前一 agent 手动 `pm install` 的数据应用）。
- 因此 `grant-permissions.sh` 无法授予 `android.permission.ACCESS_LOCAL_NETWORK`
  （boot-start.log: `Permission grant skipped: android.permission.ACCESS_LOCAL_NETWORK`）。
  前一 agent 用 system_server hook 绕过 `enforceConnectivityRestrictedNetworksPermission`，
  并在 discovery 启动处强行把 `MoseyNetworkRequest.c=true`。这些属于未验证的绕过，需重新评估。

## 已观察到的运行时状态

1. 手动 `control.sh start` 可以成功：wonder / oneplus13_wonder_provider / 修改版 qca_cld3_peach_v2 /
   mac80211 全部加载，`mosey_server` 原生 Binder 服务注册成功，supervisor 运行。
2. 开机自动启动当前失败：`service.sh` 在 boot_completed 后启动，trace 到 `AUTH_BEGIN`（约 21s）
   后回滚（fail_cleanup → STOCK_STACK_RESTORED），`startup-incomplete`/`disabled` 语义导致不再自动重试。
   疑似与 data-app Mosey 在开机初期无法启动 / GMS 未就绪有关（手动在 90s 后启动即可）。
3. 回滚/失败后 `callback.sh off` 留下的 `callback-off` 标记会让后续 `callback-bootstrap.sh`
   直接跳过补丁（提前 exit 0），于是 `callback_enabled=no`，supervisor 循环打印
   `COEX_BLOCKED callback patch disabled`。恢复需手动 `rm callback-off` 再跑 bootstrap。
4. supervisor 反复打印 `OShareServer host absent in com.oneplus.oshare; background receive host disabled`
   来自前一 agent 直接改在打包产物里的降级逻辑（用 `dumpsys package` grep 类名，方法本身无效），
   结果后台接收宿主被关闭。
5. 部署的脚本仍是 `build/oneplus13s/module` 里的“repack”产物，与仓库 `module/` 源码已经分叉，
   需要把 repack 的修改合并回源码，而不是继续在产物上改。
6. 已安装桥接 APK = `oshare/app/build/outputs/apk/release/app-release.apk`（2026-11-09 07:43，
   sha256 7d08b530…，含 `android` scope），LSPosed verbose log 确认桥接在 mosey 进程内安装了三处 hook，
   但在 `com.oneplus.oshare` 进程里只有 “Loaded module”，没有任何 “Hooking:” 记录 → OShare 侧 hook 未装上，
   需要按新包名/新 APK 重新核对 `hookOShareApplication` 与 DexKit 锚点。

## 验证资源

- 主机为 macOS，`awdl0` 存在（AWDL 可用），可作为 AirDrop 对端（待搭建自动化）。
- 手机当前有安全锁屏，屏幕锁定状态下无法做分享面板/确认框 UI 级验证。
- `build/oneplus13s/selfverify.sh` 是前一 agent 的一次性验证脚本，可参考但已过时。
- 解包后的国际版 OShare：`/tmp/oshare/OShare.apk`（27MB，classes.dex ×3）。

## 重要工程约定

- 上游 `module/` 是源码；`build/` 是产物。所有修复先落到源码与 `tools/`，再重新装配模块，不在产物上打补丁。
- 内核/驱动载荷来自已归档快照（`build/oneplus13s/module/payload`），暂不重编译；验证以其在本机能否工作为准。
- 单台真机、需要串行：重启、替换系统挂载、重装模块等破坏性操作由 Lead 统一调度。
- 验证以真实链路为准：Mac↔手机 AirDrop 发现/收发；仅日志与静态分析不作为“通过”。

## Mosey 特权层与 SELinux 事实记录（2026-11-10，task-3）

以下均为设备上只读探针 + 反编译证据，标注证据等级。设备已由 Lead 热修 SELinux 并经我复核。

### 1. 国际版 ROM 其实自带 Mosey priv-app，但 PMS 不登记它

- [ESTABLISHED] `/system_ext/priv-app/MoseyApp/` 目录存在于原厂 erofs 镜像（`/dev/block/dm-18`）：直接
  `grep -a -o MoseyApp /dev/block/dm-18` 命中，目录数据块附近可见 `MoseyApp.odex`/`MoseyApp.vdex`。
  原厂权限配置也存在：`/system_ext/etc/default-permissions/default-permissions-com.google.android.mosey.xml`、
  `/system_ext/etc/permissions/privapp-permissions-com.google.android.mosey.xml`（后者只授予
  BLUETOOTH_PRIVILEGED/LOCAL_MAC_ADDRESS/MANAGE_WIFI_INTERFACES/NETWORK_FACTORY/CREATE_APP_SPECIFIC_NETWORK/
  CONNECTIVITY_USE_RESTRICTED_NETWORKS/LOCATION_HARDWARE，不含 ACCESS_LOCAL_NETWORK）。
- [ESTABLISHED] PMS 曾扫描过它：`/data/system/package_cache/0428f1a1…/MoseyApp-16-438144057`
  存在，mtime 为镜像首启 2026-10-30 03:54；该 0428f1a1… 正是 `dumpsys package` 里的
  `fingerprint=0428f1a1…`（包缓存按 build fingerprint 目录隔离）。
- [ESTABLISHED] 但当前 PMS 状态里 `com.google.android.mosey` 只有 data app（codePath=/data/app，
  flags 无 SYSTEM，initiatingPackageName=com.android.shell，firstInstallTime=2026-11-10 10:52:07）。
- [ESTABLISHED] 模块把 `base.apk`+5 个 split 挂载在 `/system_ext/priv-app/MoseyApp`，并且
  system_server 的挂载命名空间**看得到**：`/proc/3815/root/system_ext/priv-app/MoseyApp/` 可列出
  `base.apk`（5920469 bytes，module 原版 payload）。所以“挂载不可见”不是原因。
- [INFERRED, MEDIUM] Oplus 的禁用名单导致扫描期跳过：
  `/my_stock/etc/config/app_v2.xml` 原厂内容含 `<disable pkg="com.google.android.mosey" priority="10"/>`
  （已从 `/dev/block/dm-30` 原始镜像读取确认）；Oplus 定制类
  `com.android.server.pm.OplusAppConfigManager`（位于 `/system/framework/oplus-services.jar`）的
  `isSkipAppInBootScanStage()` 对命中的系统包返回 true（PMS 跳过扫描并记 "ignored"），其配置来源是
  `ALL_CUSTOM_PARTITIONS` 各分区 `/etc/config/*.xml`（my_stock 10 / my_region 9 / my_carrier 8 /
  my_company 8 / my_product 7 / my_product/cust/<region> 6 / my_manifest 6），enable/disable 按
  priority 合并（enable.priority <= disable.priority 时移除 disable）。旁证：`com.android.contacts`
  在 my_stock 里被 disable(10)，但 `/my_manifest/etc/config/app_v2.xml` 里 `<enable … priority="6"/>`
  把它救回，实际仍是已注册系统应用。
- [INFERRED, LOW-MEDIUM] 前一 agent 的 post-fs-data hack 只把 my_stock 的 app_v2.xml 过滤掉 mosey 行
  （bind mount 已确认存在于 init 与 system_server 命名空间，日志
  `appv2 mosey-disable rule hidden`），但本次开机 PMS 仍未登记 MoseyApp —— 说明要么过滤发生在
  Oplus 读取之后，要么还有第二个 skip 来源（如 `IOplusCustomizePmsFeature.isUninstalledByCustomize`）。
  [UNKNOWN] 精确定位需要一次带 PackageManager/OplusAppConfigManager verbose 日志的重启实验。
- 备注（可尝试的最小修复，待实验）：在 my_manifest 优先级的 app_v2 里给 mosey 加
  `<enable pkg="com.google.android.mosey" priority="6"/>`（与 contacts 同机制），比过滤更接近 ROM 本意；
  或用 `cmd package`/重启把 PMS 黑名单状态清掉。但若 PMS 成功登记系统 MoseyApp，它的 SELinux 域会
  自动变成 ROM 的 `mosey_app`，可省掉下面所有 untrusted_app 放行。

### 2. ACCESS_LOCAL_NETWORK 在本机（SDK 36）不是发现链路的必要条件

- [ESTABLISHED] 反编译原版 base.apk（jadx）：`defpackage.btw.a()` 为发现/注册/解析的权限闸门：
  `if (Build.VERSION.SDK_INT < 37) return true;`，否则才查 tethering 模块版本或
  `checkSelfPermission(ACCESS_LOCAL_NETWORK)`。本机 `ro.build.version.sdk=36`，恒为 true；
  缺权限时真正的失败分支（"Bypassing discoverServices/registerService/resolveService because
  ACCESS_LOCAL_NETWORK is missing."，btw.java:105/143、cce.java:459）不会走到。
- [ESTABLISHED] 另一条路径 `bza`（日志名 `com/google/android/mosey/network/MoseyNetworkRequest`）
  只有 `unregisterNetworkCallback`，原版 base.apk 中看不到 requestNetwork/registerNetworkCallback；
  受限网络相关逻辑可能在可选 javalib（`com.google.android.moseylib`）或补丁 APK 中。
- [ESTABLISHED] 本机 privapp-permissions XML（原厂）本来也不含 ACCESS_LOCAL_NETWORK；模块自己的
  `privapp-permissions-opairshare-mosey.xml` 才补了 MANAGE_WIFI_NETWORK_SELECTION/READ_WIFI_CREDENTIAL/
  ACCESS_LOCAL_NETWORK，属于面向 Android 17 的预防性授权。
- 结论：boot-start.log 的 `Permission grant skipped: android.permission.ACCESS_LOCAL_NETWORK` 对本机
  发现链路**无害**，无需为它死磕系统应用身份（但 CONNECTIVITY_USE_RESTRICTED_NETWORKS / NETWORK_FACTORY
  这类 signature|privileged 权限仍是 data-app 路线要评估的）。

### 3. SELinux 域才是 data-app 路线的真正卡点（Lead 已实测验证）

- [ESTABLISHED] ROM 的 `/system_ext/etc/selinux/system_ext_seapp_contexts:42`：
  `user=_app isPrivApp=true name=com.google.android.mosey domain=mosey_app type=app_data_file levelFrom=all`
  —— 只有 **priv-app** 才能拿到 `mosey_app` 域；data app 安装后是 `u:r:untrusted_app:s0`。
- [ESTABLISHED] ROM 原生策略已为 mosey 设计好（`system_ext_sepolicy.cil`/vendor CIL）：
  `allow mosey_app* mosey_server (binder (call transfer))`、`allow mosey_server mosey_app* (binder (transfer))`、
  `allow mosey_app* mosey_service (service_manager (find)))`、`allow mosey_server mosey_service (service_manager (add find)))`、
  `allow mosey_server mosey_app* (fd (use))`、`typetransition init mosey_server_exec process mosey_server`，
  file_contexts `/(vendor|odm)/bin/mosey_server u:object_r:mosey_server_exec:s0`。
- [ESTABLISHED] 模块 `module/bin/root-sepolicy.rule` 沿用了上游假设（客户端是 ROM 的 mosey_app、服务端是
  ROOT_DOMAIN 即 ksu）：`allow mosey_app ROOT_DOMAIN binder call/transfer` 等；对 untrusted_app 无效，
  于是 app 拿不到 `com.google.android.moseyservice.IMoseyService`。
- [ESTABLISHED] Lead 用 `ksud sepolicy apply` 热加 4 条规则后，force-stop+provider ensure：
  `mosey_server: Starting mosey on channels [149]`、config-trace `field5_true 58->60` +
  `original_start_success`、驱动 `accepting=1 vdev=3 freq=5745`、wonder0/wondertap0/mosey0 UP。
  → 原生发现会话真正建立，且不需要 ACCESS_LOCAL_NETWORK 突破。

### 4. 特权层推荐路线（task-3 结论）

1. 短期（解锁当前功能验证）：保持 data app + 在模块 root-sepolicy.rule 里补 untrusted_app 侧规则
   （见下），风险是“所有 untrusted app 都能 find/调用 mosey 服务且能向 ksu 域 binder 发 call/transfer”。
   mosey_server 目前在 ksu 域，因此放行 untrusted_app→ksu binder 等于把 ksu 域持有的所有 binder 对象都
   暴露给普通 app，**这是需要收敛的风险**；建议至少把 mosey_server 迁到独立域（或 ROM 的 mosey_server
   域）后再放行，长期目标是修好 PMS 让 MoseyApp 真正成为 priv-app（自动获得 mosey_app 域，沿用 ROM 策略）。
2. `Entry.hookSystemServer` 的 `enforceConnectivityRestrictedNetworksPermission` 豁免与
   `hookDiscoveryChannels` 里强写 `byt.f.c=true` 属于 data-app 时代绕过；既然 SELinux 修好后原生
   mosey 已 start，应在关闭这两个 hack 的条件下重新验证（见部署验证序列），确认后再删除，减少
   system_server 级行为篡改与隐式语义。

### 5. 部署后验证序列（Mosey 特权层，供 Lead 执行）

前提：已把 sepolicy 规则与脚本改动装配进模块并重启（热 apply 只用做方向验证）。

```sh
# 1) 规则已加载、mosey_server 起来且在预期域
adb shell su -c 'cat /data/adb/modules/opairshare/sepolicy.rule'
adb shell su -c 'pidof mosey_server; ps -AZ | grep -iE "mosey"'

# 2) app 已连上 IMoseyService（不再出现 Cannot get ... IMoseyService）
adb shell su -c 'logcat -b main -d | grep -E "Cannot get com.google.android.moseyservice|MoseyAidl|IMoseyService"'

# 3) 原生发现会话真的建立（config wrapper 生效 + 驱动 accepting）
adb shell su -c 'cat /data/adb/opairshare/config-trace.log | tail -8'   # 期望 field5_true / original_start_success
adb shell su -c 'cat /sys/module/qca_cld3_peach_v2/parameters/opairshare_channel_state'  # 期望 accepting=1 vdev>=0 freq=5745

# 4) 接口与拒绝审计
adb shell su -c 'ip link | grep -E "wonder0|wondertap0|mosey0"'
adb shell su -c 'logcat -b all -d | grep -E "avc: denied.*(mosey|untrusted_app.*ksu)" | tail -20'

# 5) 继续按 task-4 的真实 Mac↔手机发现/收发验证（日志不算通过）
```

回退：删除 root-sepolicy.rule 中新增的 untrusted_app 段、重装模块并重启即可恢复原策略；
`ksud sepolicy apply` 的热规则在重启后自然失效。

### 6. native daemon 广播为空：mosey_dump 实证（2026-11-10 12:41，task-3）

用 `native/tools/MoseyDumpProbe.java`（app_process + binder dump，源码在仓库 native/tools）拿到 native daemon 的真实状态：

```
Cached country code: Some("CN")
Channels: [Ch149]
Master node:
Host
    Synthetic SR TLVs:  []          <-- 本机没有任何可发送的服务记录
Peer master 76:19:c7:c7:e3:21. Top master: 76:19:c7:c7:e3:21
Active peers (2):
22:bc:a8:2c:3f:9d
    Last action frame: ... # action frames: 249
    Svc _airdrop._tcp.local - Last mDNS frame: 972ms, 33 total sent
...
```

结论与证据链：
- [ESTABLISHED] native daemon 已在跑、已在 AWDL 上收发 action/mDNS 帧，但 **Host 的 `Synthetic SR TLVs` 为空**——即本机没有可被 Mac/iPhone 看到的 `_airdrop._tcp` 广告记录。这是“广播没有真正上air”的 native 侧直接证据。
- [ESTABLISHED] app→native 的广告/服务信息通道是 `IMoseyService.update(UpdateMoseyParam.countryCode + updateMoseyConfig)`；native 日志每次 start 前都是 `updateMoseyConfig is: []`（空 protobuf）。native 侧注释性日志明确 “this will get applied the next time mosey is started or stopped”，所以空 config 生效。
- [ESTABLISHED] app 侧 `updateMoseyConfig` 由 `byt` 的 Mosey 网络回调路径构造（`byt.java` 约 540-620 行：从 `bxq/bxp/bxt` 事件取 link-local 地址等，`bto.b/cpr.T(address)` + `bto.c(btm.c/d)` 填入 `ejp`/`ehe` proto，再 `bxc.d(country, bytes)`）。
- [ESTABLISHED] 但补丁 APK 的前一 agent hack 在 `byt.i` 里先把 `bza.c=true`（`byt.smali`：iget-boolean `Lbza;->c:Z` → 若 true 走 "Network request already active. Ignoring."；只有 false 才 `new NetworkRequest.Builder().clearCapabilities().addTransportType(5)` 并 `ConnectivityManager.requestNetwork(...)`，见 `/tmp/cb-apktool/smali_classes2/byt.smali` 约 7917-870 行）。hack 之后 requestNetwork 永远不执行 → 没有 NetworkCallback（`byz.onAvailable/onLinkPropertiesChanged`）→ 没有链路信息 → updateMoseyConfig 恒为空 → Synthetic SR TLVs 为空。
- [ESTABLISHED] 广告请求本身其实是成功的：logcat 里 `Mosey.A: Mosey invoking StartAdvertising` → `cad.f` 返回 0 → `OSHARE_RECEIVE_ADVERTISING`；只是 native 没有服务数据可发。所以问题不是“没触发 advertising”，而是“广告数据到不了 native”。
- [ESTABLISHED] `Mosey caller is dead. Disabling mosey` 的 caller 是 app 传进 `StartMoseyParam.binder` 的 `byt.r`（app 进程 Binder）。logcat 时间线：12:33:54.807 `Force stopping com.google.android.mosey ... from pid 1679` → 12:33:54.836 `Mosey caller is dead` → 55.158 app 重启 → 55.671 native 再次 start。是 runtime 的 provider 生命周期（force-stop/pm disable-user 周期）把 app 杀掉导致 native 反复禁用，不是 bridge binder。
- [ESTABLISHED] capability 事务 4 语义：`MoseyHardwareCapability` 只有一个 protobuf 字段（`btc.b`，bool），app 在 `byt.o()` 打印为 `Mosey hardware isChannelHoppingSupported: %b`。模块 `capability.c` 返回 `08 00`（field1=false，表示不支持信道跳频），**不影响 Apple 广告**，只是让 app 走非跳频/固定信道配置。
- [ESTABLISHED] 修复广告的正路：恢复 `byt.i` 里的 `requestNetwork` 路径（删掉 `bza.c=true` 强制 hack），并给 mosey 数据应用放行该路径需要的特权检查（当前 LSPosed `hookSystemServer` 只豁免了 `enforceConnectivityRestrictedNetworksPermission`，可能还需要 NetworkFactory/NETWORK_FACTORY 相关豁免；或长期回到 priv-app 路线，模块自带的 privapp-permissions 已含 NETWORK_FACTORY/CREATE_APP_SPECIFIC_NETWORK/CONNECTIVITY_USE_RESTRICTED_NETWORKS）。验证标准：`MoseyDumpProbe` dump 里 `Synthetic SR TLVs` 非空 + native 日志 `updateMoseyConfig is: [<非空>]` + mosey0 TX 增长 + Mac/iPhone 能看到设备。

MoseyDumpProbe 用法（只读，root）：
```sh
javac --release 17 -cp $ANDROID_HOME/platforms/android-36/android.jar -d classes native/tools/MoseyDumpProbe.java
$ANDROID_HOME/build-tools/36.0.0/d8 --lib .../android.jar --min-api 31 --output dex classes/MoseyDumpProbe.class
adb push dex/classes.dex /data/local/tmp/moseyprobe.dex
adb shell 'su -c "cd /data/local/tmp && CLASSPATH=/data/local/tmp/moseyprobe.dex app_process /system/bin MoseyDumpProbe"'
adb shell su -c 'cat /data/local/tmp/mosey-dump.txt'
```

## 2026-11-10 重大进展（Lead 实测）

### 已打通：kernel → native daemon → AWDL 会话
- SELinux 是 discovery 启动的真正卡点（不是权限申请）：mosey 作为 data app 运行在 `untrusted_app` 域，
  而模块只 allow 了 `mosey_app` 域。app 日志 `Mosey.A: Cannot get com.google.android.moseyservice.IMoseyService/default`。
- 用 `ksud sepolicy apply` 热加最小规则后，mosey 能拿到 native 服务：
  `allow untrusted_app mosey_service service_manager find;` + `allow untrusted_app ksu binder { call transfer };`
  + `allow ksu untrusted_app binder { call transfer };`（fd use 待验证是否必需）。
- 结果：`mosey_server: Starting mosey on channels [149]` / `call to start mosey in dylib succeeded`；
  `opairshare_channel_state: accepting=1 vdev=3 freq=5745`；`wonder0/wondertap0/mosey0` 三接口 UP；
  config-trace 出现 `field5_true config_bytes=58->60`、`original_start_success`。
  ROM 的 wonder/provider 绑定在 6.6.118 上工作正常（dmesg: `Connected to wlan ver 5 (cur: wonder ver 7)`）。
- ROM seapp_contexts 事实：`/system_ext/etc/selinux/system_ext_seapp_contexts:42`
  `user=_app isPrivApp=true name=com.google.android.mosey domain=mosey_app type=app_data_file levelFrom=all`
  → 只有 priv-app 才能拿 mosey_app 域；data app 只能靠上面的 untrusted_app 规则。

### 未打通：AirDrop 广播（当前唯一阻塞）
- Mac awdl0 原生 DNS-SD 扫描 + iPhone 实测都看不到设备；手机 mosey0 tx 866B/11 包 vs rx 201KB/367 包；
  `op13_mgmt_submitted=0`。
- mosey 同伴用 binder dump 探针（`native/tools/MoseyDumpProbe.java`）拿到根因：
  `Master node: Host; Synthetic SR TLVs: []` —— native daemon 没有可广播的服务记录。
- 因果链：前一 agent 在 `Entry.hookDiscoveryChannels` 强制 `bza.c=true` → `byt.i` 走
  "Network request already active. Ignoring." 分支 → `ConnectivityManager.requestNetwork(...)` 不执行 →
  无 link-local/链路信息 → app `updateMoseyConfig` 恒为空 [] → native 无 Synthetic SR TLVs。
  `advertising_started`/`apl.f` 均成功；capability code4 的 field1=false 只是 isChannelHoppingSupported，不影响广播。
- 修复方向：删除 bza hack（保留 hookSystemServer，若 requestNetwork 抛 SecurityException 再补对应豁免方法）。

### 其它定位
- LSPosed(Vector) 的 system_server scope 包名是 `system`（不是 `android`）。证据：eta 模块 scope.list/DB 用 `system`，
  其 verbose log 有 `Loaded module io.github.mangi.eta successfully.`；我们的模块只有 `android` scope →
  system_server 段没加载我们的模块，`hookSystemServer` 实际从未生效。需要在 scope.list+DB 里加 `system` 并重启。
- `Mosey caller is dead. Disabling mosey` 每 ~20s 一次：runtime 的 provider 周期 force-stop 了 mosey
  （时间线 12:33:54.807 Force stopping → 54.836 native disable → 55.158 app 重启 → 55.671 native start）。
  广播/接收期间禁止 force-stop mosey；provider release 只做 disable-user/停服务。
- 国际版 OShare 的 `OShareServer` service 存在且可启动，但只有 `settings system oshare_state` 为 1(且进程内缓存为1)
  或 2 时才不自 killSelf；设为 2 后服务存活、isFgsDelegate=true，bridge 的 receive host 能连上并触发
  `discover_start`/`receive_ui_ready`。注意 supervisor 环境里用裸 `settings` 会因 shell 包装/SELinux 出现
  `cmd: Failure calling service settings`，应避免在 supervisor 内读写该设置（改为入口处设置一次）。
- 系统 MoseyApp 注册问题：即使把 `/my_stock` 与 `/my_manifest` 的 app_v2.xml 在 post-fs-data 阶段都覆盖
  （mount 在 system_server namespace 可见，日志确认 3 处 override 成功），PMS 仍不登记 MoseyApp 为系统包。
  => OPlus 可能把 disable 决策持久化在别处（或读取其它配置），继续追这条线的性价比低于"data app + SELinux + bza 修复"。

## 2026-11-10 收尾：端到端验收通过

- 关键修复全部合并进源码与正式模块包（`tools/package-oneplus13t.py`）：
  1. 系统 MoseyApp payload 改名为 `MoseyApp.apk`（OEM 缓存扫描路径）→ PMS 登记为系统应用，
     `u:r:mosey_app:s0` + ROM privapp 权限自动生效；不再需要 untrusted_app SELinux 规则与 system_server 豁免；
  2. 删除 `bza.c=true` 伪造，真实执行 `requestNetwork`，`Synthetic SR TLVs` 非空、iPhone 可见；
  3. OShare `oshare_state` 稳定化（仅宿主不存活时写 2，保存并恢复原值）；
  4. 开机有界重试 + per-boot 失败标记 + 不把 `callback-off` 当持久标记 + OxygenOS 无 GMS 注册时显式挂载补丁；
  5. LSPosed `system` 作用域 + Android 16 jarjar 类名豁免（保留但不再是必需路径）。
- 真机验收（2026-11-10 下午）：
  - 全新模块包安装 + 重启两次后，开机全自动启动：`BOOT_START_READY`（~64s）→ `COEX_READY` →
    `RECEIVE_GATE_OPEN`，`accepting=1 vdev=3 freq=5745`，`field5_true`/`original_start_success`。
  - Mac 侧 awdl0 扫描到手机 `Android_XF9UP9A9.local.`（`_airdrop._tcp`, flags=489）。
  - iPhone → 手机：设备可见、照片接收确认、保存成功。
  - 手机 → iPhone：STA 5180MHz（跨信道）时 iPhone 接受后传输超时失败；把路由器 5G 改到信道 149
    （STA 5745MHz 与 AWDL 同信道）后，发送照片 iPhone 接受并成功接收。
- 结论：按“STA 与 AWDL 同信道（信道 149）”使用即双向可用；docs/ONEPLUS13T-PORT.md 为交付说明。
