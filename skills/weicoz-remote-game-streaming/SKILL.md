---
name: weicoz-remote-game-streaming
version: 1.0.0
description: 远程游戏串流（Moonlight/Sunshine）全链路排障与调优：5 分钟只读分层取证树（区分游戏卡/NVENC 编码卡死/网络卡）、Process Lasso SmartTrim 硬缺页修复（UTF-16LE BOM）、6GB 显存/UE 限帧红线、NVENC 挂死恢复 SOP、Sunshine 多虚拟屏与捕获雷区、动态公网 IP + 代理 TUN（mihomo/Clash/Bettbox）+ EasyTier 叠加网 5 大反直觉坑与防回退规则。
---

# 远程游戏串流全链路排障与调优

面向「串流服务端（Windows PC）+ 客户端（macOS / 笔记本）」远程游戏串流（Moonlight + Sunshine + 代理 TUN + EasyTier/ZeroTier 叠加组网）的实战排障入口。核心原则：**5 分钟只读分层取证定界，再按故障域精准修复，禁止盲目降画质、乱重启代理或折腾防火墙**。

## 职责边界与委派

- **本 Skill 负责**：Moonlight/Sunshine 串流端到端定界、Windows 宿主机硬缺页/显存/限帧调优、NVENC 挂死恢复、Sunshine 显示/捕获配置雷区、动态公网 IP 与代理 TUN + 叠加组网协同防回退。
- **底层 P2P 选型、Tailscale/DERP、广播风暴与单线程阻塞**：转 `weicoz-mesh-p2p-ops`。
- **NVIDIA 驱动、DLSS K/L/M 模型覆盖与逐游戏 A/B 实测**：转 `weicoz-gaming-optimization`。
- **代理订阅单主源规则发布与分流验收**：转 `weicoz-claude-citadel-routing`。

## 不可违背红线

1. **先只读取证，后动手修改**：未定位是「游戏卡」「编码器卡死」还是「网络卡」前，禁止盲目调低游戏画质、重启代理或修改防火墙。
2. **禁止 `libx264` 软编码掩盖故障**：NVENC 挂死必须走驱动重置 + 服务冷启动恢复；全部操作收尾后必须验证 `SunshineService` 及伴随远控服务为 `Running` / `Automatic`。
3. **改前必备份并严格保编码**：每次改动配置前留可恢复副本并将备份路径告知用户；`prolasso.ini` 必须保留 **UTF-16LE BOM**，`GameUserSettings.ini` 保持 **UTF-8 无 BOM + CRLF**，`sunshine.conf` 保持 **ASCII**。
4. **帧率与 6GB 显存硬红线**：保留 `FrameRateLimit=60.000000`（禁解锁无限帧防 NVENC 超时）；6GB 显存主机 `sg.TextureQuality=2`（中档）留足编码器显存余量。
5. **禁盲删 `tcp://` 监听**：在 `p2p_only=true` 且客户端受办公网 CGNAT 丢弃未建链 UDP 的场景下，删掉 `mapped_listeners` 中的 `tcp://` 会直接失联。
6. **停游/重置驱动前先确认**：关闭运行中游戏、触发显卡驱动重置或重启串流服务前，必须征得用户同意或等待停玩窗口。

## 5 分钟只读分层取证树

按从宿主机到网络的顺序快速采样，3 分钟内锁定故障层级（完整 PS5.1 兼容采样脚本见 `references/windows-host-tuning.md` §3）：

| 层级 | 快速取证命令 / 观察源 | 异常特征（判定信号） | 结论与跳转 |
| :--- | :--- | :--- | :--- |
| **L1 宿主机 GPU / 内存 / 硬缺页** | `nvidia-smi --query-gpu=utilization.gpu,utilization.encoder,memory.used,memory.total,power.draw --format=csv,noheader`；查进程 WorkingSet vs PrivateMemory 与 `Page Faults/sec`、`Pages Input/sec` | GPU 占用大幅跳变且功耗远低于 TDP（多为等 CPU/驱动，非显卡吃满）；Private Commit 高但 WorkingSet 被压扁、硬缺页上万/s；或 6GB 显存接近顶满 | **游戏/宿主机卡** → 读 `references/windows-host-tuning.md` |
| **L2 Sunshine 编码器与捕获** | 核对 `Get-Process Sunshine` 的 `Id`/`StartTime` 与 `<SUNSHINE_DIR>\config\sunshine.log`（含 `.1/.2`）时间戳，检索编码器与会话日志 | 报 UDP 47998/48000 但控制口通；日志见 `NvEnc: frame ... encode wait timeout`、`Fatal: Hang detected`、`Couldn't find any working encoder`、`DuplicateOutput()` | **编码器/捕获卡死** → 读 `references/sunshine-nvenc-recovery.md` |
| **L3 物理链路 / 代理 TUN / 叠加网** | 物理网关 `ping` + 网卡 errors/discards 增量；`easytier-cli -p 127.0.0.1:<RPC_PORT> peer`；`Get-NetTCPConnection -OwningProcess <pid>` 与代理 API `/connections`；Moonlight 统计浮层（`Ctrl+Alt+Shift+S` / macOS `⌃⌥⇧S`） | 物理网关正常但隧道报 `session id mismatch` / `peer conn is closed` / `peer rpc transport read aborted`；家宽公网 IP 变更后流量虽 `DIRECT` 仍落入用户态 TUN；浮层 RTT/丢帧飙升而解码正常 | **网络/TUN 层卡** → 读 `references/tun-overlay-network.md` |

### 宿主机排查脚本 3 大工程坑（必避）

- **`nvidia-smi encodersessions` 无限阻塞**：该子命令默认为持续循环监控模式，直接写入脚本会永久挂住后续命令；只读采样必须用 `--query-gpu=... --format=csv` 等单次退出命令。
- **PowerShell 5.1 语法限制**：Windows 串流服务端自带的 PowerShell 5.1 **不支持**表达式内联 `(if (...) { ... } else { ... })`，也**不支持**裸哈希表直接相加 `@{a=1} + @{b=2}`（应先赋变量再合并或改用 `if` 语句块）。
- **UTF-8 / 中文脚本输出防乱码**：复杂排查脚本避免使用 `-EncodedCommand`（默认输出冗长 CLIXML）；写入临时 `.ps1` 文件后用 `powershell -NoProfile -ExecutionPolicy Bypass -File <abs_path>` 执行，并在脚本首行设置 `$OutputEncoding = [Text.Encoding]::UTF8; [Console]::OutputEncoding = [Text.Encoding]::UTF8`。

## 6 类高频故障速查路由

| 现象 | 典型根因 | 执行入口 |
| :--- | :--- | :--- |
| 1. 画面周期性大卡顿、内存占用长期 ~83%、WorkingSet 远小于 Private Commit | Process Lasso `SmartTrim` 强制回收游戏工作集引发海量硬缺页 | `references/windows-host-tuning.md` §1 |
| 2. UE / 动作类游戏在 6GB 显存机上掉帧、显存逼近上限导致编码超时 | 未限帧或贴图/反射/GI 档位过高；改 ini 未先退出游戏或 `gq.Ind.*` / `sg.*` 未同步 | `references/windows-host-tuning.md` §2 |
| 3. Moonlight 报「没有从主机接收到视频画面（检查 UDP 47998/48000）」但应用列表可拉取 | Sunshine NVENC 编码线程挂死或驱动上下文卡死，单纯重启服务常失效 | `references/sunshine-nvenc-recovery.md` §1–§2 |
| 4. 串流启动黑屏、首帧超时、日志报找不到指定显示器或 WGC 回退 | 多虚拟屏冲突、失效 `output_name = {GUID}` 或 `display_device_prep = ensure_only_display` | `references/sunshine-nvenc-recovery.md` §3 |
| 5. 家宽换 IP 或刷新代理订阅后串流抖动/断连、`DIRECT` 规则看似生效却仍断流 | TUN `route-exclude-address` 缺失新 IP 或被桌面端本地持久配置覆写 | `references/tun-overlay-network.md` §1–§3 |
| 6. 链路已通但跨网串流周期糊屏或延迟高 | 码率超出跨网甜点或编码预设过重 | `references/tun-overlay-network.md` §4 |

## 按需深入参考

仅在命中对应故障域时读取相应手册：

| 文档 | 覆盖范围 |
| :--- | :--- |
| [references/windows-host-tuning.md](references/windows-host-tuning.md) | Process Lasso SmartTrim 硬缺页定位与 UTF-16LE BOM 安全修改/验收、UE/动作游戏 6GB 显存与 60fps 红线配置、PS5.1 兼容只读分层取证脚本 |
| [references/sunshine-nvenc-recovery.md](references/sunshine-nvenc-recovery.md) | UDP 47998/48000 误判日志链、5 步 NVENC 挂死恢复 SOP（Session 1 `Win+Ctrl+Shift+B` + ≥8 秒拓扑等待 + 冷启动验收）、多虚拟屏与 `sunshine.conf` 雷区 |
| [references/tun-overlay-network.md](references/tun-overlay-network.md) | 动态公网 IP + 代理 TUN + EasyTier 失败链、5 大反直觉坑（Bettbox 覆写/`bind_device`/假 ping/TCP 保护）、`whois` 宽带段永久防回退规则、Moonlight/Sunshine 跨网基线 |
