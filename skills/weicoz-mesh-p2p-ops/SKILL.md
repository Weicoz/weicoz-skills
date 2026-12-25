---
name: weicoz-mesh-p2p-ops
version: 1.2.1
description: P2P 组网排障（EasyTier/Tailscale 延迟高、丢包、relay 中继或打洞失败）、macOS 广播风暴与 utun 假死诊断、代理 TUN/Fake-IP 冲突与 WebRTC 云串流排障、Moonlight/Sunshine 串流网络链路验收，以及 Tailscale 固定 IP 与移动端单 VPN 共存配置。涉及虚拟局域网传输层排障或串流链路核验时使用；远程游戏串流端到端排障（NVENC/硬缺页/TUN 防回退）转 weicoz-remote-game-streaming，代理订阅维护转 weicoz-claude-citadel-routing，显卡与画质帧时间调校转 weicoz-gaming-optimization。
---

# P2P 组网排障与串流链路运维

按固定顺序建立只读证据并隔离变量，定位传输层瓶颈（物理链路、P2P 打洞、广播风暴、代理 TUN 冲突或守护进程假死）。涉及远程游戏串流全链路分层定界（Process Lasso 硬缺页、NVENC 挂死恢复、Sunshine 显示雷区、动态公网 IP + Bettbox TUN 绕过）时委派 `weicoz-remote-game-streaming`；涉及代理 Gist 与分流规则修改时委派 `weicoz-claude-citadel-routing`；涉及显卡驱动、DLSS 模型、编码画质与帧时间调校时委派 `weicoz-gaming-optimization`。

## 核心护栏

- **带外通道优先**：重启远端节点 EasyTier 前，先验证存在不依赖该实例的备选通路（LAN SSH 或 Tailscale），并确认能正常连通后再动手。
- **配置备份放目录外**：修改 `config.d/*.toml` 前先备份到 `config.bak_archive/`，禁止把备份文件留在 `config.d/` 内，避免扫描器重复加载冲突。
- **零凭据泄漏**：严禁在日志、终端回显或总结中输出 `network_secret`、Tailscale `auth-key`、WireGuard `private-key` 或代理鉴权 secret。
- **不误杀活跃协助进程**：发现局域网发现广播源（如跨屏键鼠协同工具）时，用内核黑洞路由与 ACL 隔离虚拟网卡，不直接终止用户正在使用的工具。
- **无免密权限时交人执行**：无免密 `sudo` 权限时，只准备脱敏且经过语法预检的脚本与精确单行命令交由用户执行。

## 只读诊断流程（5 步逐层推进）

按从底层到应用层的顺序排查，每步满足完成判据后再进入下一步。可用 `scripts/mesh_probe.py` 一次性采集前几层数据。

1. **物理链路与本机负载基线**
   - 同网段优先测物理网卡 `ping` 与网关 `ping`；若物理链本身抖动或高丢包，先排查 Wi-Fi 节能、射频干扰或路由器，不误判虚拟网软件。
   - **完成判据**：取得网关/物理直连 RTT 与丢包率、EasyTier/Tailscale 进程 CPU 增量。

2. **虚拟网路由与 NAT/STUN 状态**
   - 检查本端 `node`、`peer`、`route` 与 STUN 结果，确认当前链路是 `p2p`（`udp`/`wg`/`tcp`）还是 `relay` 中继。
   - 对 Tailscale 检查 `tailscale status` 与 `tailscale ping`，核对为 `direct` 还是经 DERP 中继，再以 `tailscale netcheck` 核实 NAT 映射与 DERP 延迟；若出现 `UDP: false` 且 `IPv4: (no addr found)`，须用物理网卡绑定发包直测 `UDP/3478` STUN（同时在中继机用同脚本交叉确认 STUN 服务本身存活），区分「代理 TUN 劫持」还是「办公网/防火墙屏蔽出站 UDP 3478」。
   - **纯 IPv4 禁 UDP 场景判别**：若办公网仅放通 TCP 而拦截 STUN/未建链 UDP，Tailscale（仅支持 UDP/WireGuard 直连）将锁死 DERP 中继；EasyTier 可在具备公网 IPv4 + UPnP 的被控端补齐 `tcp://` 监听、`mapped_listeners` 与路由器 UPnP TCP 映射，经信令公告后直接建立 `p2p tcp`（详见 `references/easytier-runbook.md` 第 4 节）。
   - **完成判据**：明确当前路由跳数、传输协议、两端 NAT 类型（如 `PortRestricted` vs `Symmetric`）。

3. **广播风暴与内核转发检查**
   - 若出现数十毫秒至数秒级抖动、高 PPS 发包或虚拟网卡 CPU 飙升，优先检查系统转发标志与 `utun` 速率：`sysctl net.inet.ip.forwarding`、`netstat -I <iface> -b` 2 秒增量、`tcpdump -ni <iface>` 或 `easytier-cli acl stats`。
   - **macOS 典型反射风暴机制**：`ip.forwarding = 1` + `utun` 缺少子网广播路由 + 局域网工具定期发送子类/受限广播 UDP，导致内核把广播包反复回灌进 `utun` 并耗尽 TTL 放大成全网风暴。
   - **完成判据**：确认是否存在突发/持续广播包回流，或确认广播 ACL 与内核黑洞路由是否已命中拦截。

4. **代理 TUN 与 Fake-IP 冲突核查**
   - 若 STUN 返回代理出口公网 IP、自建 DERP 延迟丢失或无法打洞：检查目标 STUN/DERP 域名 `dig +short <domain> A` 是否返回 `198.18.0.0/15`（Fake-IP）。
   - 检查代理核心运行态 `tun.endpoint-independent-nat` 是否为 `true`（桌面壳 `config.json` 中的 `patchClashConfig.tun` 覆写会压过订阅 YAML），以及 `route-exclude-address` 是否同时排除控制面中继 IP 与 STUN 服务器 IP；注意部分客户端热更新 `PATCH /configs` 不重建 macOS 内核路由表（须切 `tun.enable` `false -> true`），Windows 开启 `bypassPrivateRoute=true` 会以 `route-address` 覆盖 `route-exclude-address`（须补物理口低 metric 主机路由）。
   - 若为 WebRTC 云串流/远程桌面（同局域网亦连不上）：逐一核对信令域直连+`fake-ip-filter`+国内 `nameserver-policy`、`*.local`/`+.lan` 防 mDNS 劫持、硬编码 STUN 的 `DIRECT` 与 `route-exclude-address`、主/后台进程 `PROCESS-NAME` 直连，并在重载后 `DELETE /connections/<id>` 断开存量被劫持长连接（详见 `references/streaming-network-check.md` 第 4 节）。
   - **完成判据**：STUN/DERP 与信令域名解析返回真实公网 IP，且客户端 STUN 与中继控制信令出口口径一致、无残留旧连接。

5. **串流端口、中继带宽与实流验收**
   - 从控制端验证 Sunshine 端口（TCP/HTTPS 与控制端口）、`/serverinfo` HTTP 200 与**大包 DF 探测**（如 `ping -D -s 1200`）；若小包 ping `0%` 丢包但实流出现百毫秒至秒级抖动或 `Ping Timeout`，必须同时采样**中继云主机网卡实时 RX/TX**、**本机到同局域网对端的「物理 LAN ping vs 虚拟网 ping」对照**（隔离单线程 `easytier-gui` 事件循环阻塞与 `Recv-Q` 积压）以及 Sunshine 日志确认**实际建连的目标 IP**，核对 `bitrate × (1 + FEC%) + 音频` 未超过中继上限（详见 `references/streaming-network-check.md` 第 5 节）。
   - **完成判据**：`peer`/大包 DF `ping` 稳定 `0.0%` 丢包、同局域网虚拟网 ping 与物理 LAN ping 同量级（未见单线程阻塞）、中继吞吐保留余量（或 `p2p_only` 下中继增量仅剩信令心跳）、Sunshine 日志命中预期隧道 IP。

## 按需深入参考

仅在遇到对应场景时读取相应参考文档，避免无谓消耗上下文：

| 场景 | 文档 | 涵盖内容 |
| :--- | :--- | :--- |
| EasyTier 广播风暴、ACL 不生效、`utun` 假死、TCP P2P 穿透与 Windows 配置坑 | [references/easytier-runbook.md](references/easytier-runbook.md) | macOS 黑洞路由、EasyTier 2.6.4 `[acl.acl_v1]`（`protocol = 5`）、单线程阻塞与 `multi_thread` 调优、禁 UDP 办公网下 UPnP TCP + `mapped_listeners` + `p2p_only` 方案、Windows `bind_device = false` 与 `cmd.exe` 传输避坑 |
| Tailscale 固定 IP、自建 DERP、选型对比与手机单 VPN 共存 | [references/tailscale-and-mobile.md](references/tailscale-and-mobile.md) | EasyTier（含 TCP P2P）vs Tailscale（仅 UDP/WG）选型与打洞差异、固定 IPv4 设置、DERP 检查与拥塞特征、Android Mihomo/iOS Stash 原生 `type: tailscale` 单 VPN 方案 |
| Sunshine/Moonlight 串流端口、WebRTC 云串流排查与验收 | [references/streaming-network-check.md](references/streaming-network-check.md) | 端口矩阵、服务端监听核对、客户端 `/serverinfo` 验收、双通道实流对照规程，及 WebRTC 云串流 5 层代理隔离与 Windows 防火墙要点 |
| 一键只读采集多通道链路状态 | [scripts/mesh_probe.py](scripts/mesh_probe.py) | 自动并测 LAN / EasyTier / Tailscale RTT、`peer` 与 Sunshine 端口可达性 |
