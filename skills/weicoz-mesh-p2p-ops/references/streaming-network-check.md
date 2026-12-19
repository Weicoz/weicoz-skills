# Moonlight / Sunshine 串流链路验收标准

完成底层 P2P 调优或切换隧道后，必须通过传输端口可达性与实流验收确认可用。

## 1. 被控端（Sunshine 宿主）端口矩阵与检查

默认配置下 Sunshine 占用以下端口（若修改过基端口需按实际偏移换算）：

| 协议 | 端口 | 用途 |
| :--- | :--- | :--- |
| TCP | `47984` | HTTPS 配对与控制通道 |
| TCP | `47989` | HTTP `/serverinfo` 服务发现与元数据 |
| TCP | `47990` | Sunshine Web 管理台 |
| TCP | `48010` | RTSP 串流会话协商 |
| UDP | `47998` | 视频流 |
| UDP | `47999` | 控制信令（键鼠/手柄输入） |
| UDP | `48000` | 音频流 |

### 被控端自检（Windows 示例）

```powershell
Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
  Where-Object { $_.LocalPort -in 47984,47989,47990,48010 } |
  Select-Object LocalAddress,LocalPort,OwningProcess
Get-NetUDPEndpoint -ErrorAction SilentlyContinue |
  Where-Object { $_.LocalPort -in 47998,47999,48000 } |
  Select-Object LocalAddress,LocalPort,OwningProcess
```

确认监听地址为全部接口（`0.0.0.0`），避免只绑在物理网卡导致虚拟网卡（Tailscale / EasyTier）进包无响应。

## 2. 控制端（Moonlight 客户端）通道验收

替换 `<STREAM_TARGET_IP>` 为被控端 Tailscale IP 或 EasyTier IP（建议优先测 Tailscale 通道）：

```bash
nc -zv -w 3 <STREAM_TARGET_IP> 47984
nc -zv -w 3 <STREAM_TARGET_IP> 47989
curl -fsS --max-time 5 "http://<STREAM_TARGET_IP>:47989/serverinfo" | head -c 300
ping -c 10 -i 0.2 <STREAM_TARGET_IP>
```

通过判据：
- TCP `47984` 与 `47989` 连接成功。
- `/serverinfo` 返回 HTTP 200 及含正确宿主机名的 XML。
- `ping` `0.0%` 丢包且无周期性百毫秒以上长尾尖刺。

## 3. 双通道（Tailscale vs EasyTier）满载串流 A/B 对照

当需要对比两条 VPN 在真实游戏码率下的流畅度与 CPU 占用时：

1. 保持同一游戏、同一分辨率/帧率与相同 Sunshine 编码预设。
2. 在 Moonlight 客户端按快捷键开启性能统计浮层（macOS：`Ctrl+Alt+Shift+S`），各运行 2 分钟高动态画面。
3. 分别记录 **Tailscale 通道** 与 **EasyTier 通道**下的：
   - Moonlight 统计的网络平均延迟、网络抖动、因网络丢帧率；
   - 主被控端 VPN 守护进程在 2 分钟内占用的 CPU 与内存变化；
   - macOS EasyTier 是否出现 `utun` 队列写满或停包假死。
4. 若网络指标正常但客户端画面仍卡顿或编码耗时高，将调校转交 `weicoz-gaming-optimization`。

## 4. WebRTC 远程桌面 / 云串流（如云玩加等）在代理 TUN 下的排查清单

基于 WebRTC/ICE/STUN 协议族的远程桌面与云串流工具（包括同局域网串流）在代理开启 TUN + Fake-IP 时，容易被同时劫持信令定位与局域网候选交换，须逐项核对以下两层：

### 4.1 代理 5 层隔离核对
1. **信令/API 域名全链路直连**：将 `<SIGNALING_DOMAIN>` 同时写入 `DIRECT` 规则、`fake-ip-filter` 与国内 DoH `nameserver-policy`，防止信令服务器把本地或局域网客户端识别为代理出口归属地并下发错误 TURN/Relay。
2. **硬编码 STUN 服务器双层排除**：若客户端直连固定 `<STUN_SERVER_IP>`，须同时添加 `IP-CIDR,<STUN_SERVER_IP>/32,DIRECT,no-resolve` 与 `tun.route-exclude-address`，保证 STUN UDP 映射端口与真实物理出口端口一致。
3. **局域网 mDNS 防劫持**：`fake-ip-filter` 补齐 `*.local` 与 `+.lan`，防止代理劫持 WebRTC 局域网主机候选的 mDNS 解析（即使两端在同一物理局域网也会因此建连失败）。
4. **进程规则覆盖完整**：为主界面进程、后台桌面被控进程与系统服务全部配置 `PROCESS-NAME`（或正则 `PROCESS-NAME-REGEX`）`DIRECT`。
5. **重载后清理缓存与存量连接**：修改分流后清空 DNS/Fake-IP 缓存，并经控制 API `DELETE /connections/<id>` 断开此前已落入代理出口的存量长连接，再重测连接。

### 4.2 Windows 被控端安装、防火墙与交互拉起要点
- **WiX Burn 安装包静默参数**：常见 MSI/Burn 安装包使用 `/install /quiet /norestart /log <log_path>` 安装至目标目录，完成后清理临时安装程序。
- **Windows 防火墙全协议放行（`Profile=Any`）**：安装器常只放行前端 GUI 的 `UDP-In`；须核查并补齐前端 GUI 的 `TCP-In`（ICE-TCP）以及后台桌面被控守护进程的 `TCP-In` 与 `UDP-In`，避免局域网/直连入站被拦截。
- **SSH 交互拉起 GUI**：非交互 SSH 会话无法直接显示桌面窗口，须通过 `Register-ScheduledTask` 设置 `-WorkingDirectory` 与 `-LogonType Interactive`（账号使用 `$env:COMPUTERNAME\$env:USERNAME`）在当前登录桌面（Session 1）启动客户端。
- **禁止跨主机复制系统级加密凭据**：使用 `flutter_secure_storage`（macOS Data Protection Keychain / Windows 本机 DPAPI）且绑定独立设备 ID 的客户端登录态不可跨系统迁移；安装完成后交由用户在目标机桌面直接登录。

## 5. 中继饱和、多地址选路与码率/MTU 对齐清单

当「主机编码/解码仅数毫秒、小包 ICMP `ping` 正常，但串流浮层出现 `Network 500–1000+ ms`、`Bandwidth < 1 Mbps` 或 `Ping Timeout`」时，按以下顺序核查：

1. **先查中继实时吞吐是否打满（区分假正常）**：
   - 在中继云主机上采样 2 秒网卡 `rx_bytes` / `tx_bytes` 速率，并与单流 TCP 测速对比。
   - 核对总线上码率估算：`客户端 bitrate × (1 + Sunshine fec_percentage / 100) + 音频 (约 0.5 Mbps)`。例如 `20 Mbps + 20% FEC + 音频 ≈ 24.5 Mbps`，一旦超过 `20 Mbps` 云中继上限，无论 TCP DERP 还是 UDP relay 都会发生严重 bufferbloat。
   - **处理**：经中继串流时，将客户端 `bitrate` 控制在中继实测上限的 **60%–75%**（例如 `20 Mbps` 上限取 `12–14 Mbps`）；恢复物理局域网或确认 P2P 直连后再调回高码率。
2. **核查实际建连的隧道 IP（多地址槽位误选）**：
   - Moonlight 客户端同时配置 `hosts.<n>.localaddress` 与 `manualaddress`（如一条为 EasyTier、一条为 Tailscale）时，`Auto` 选路会优先命中 `localaddress`，且界面重试可能仍落回旧隧道。
   - 以被控端 Sunshine 日志（如 `Unable to find MAC address for <IP>` 与 `Ping Timeout`）为准，确认实际建连的是哪条隧道 IP；改写 macOS plist 前必须先优雅退出 Moonlight（避免 `cfprefsd` 或退出时回写覆盖）。
3. **显式对齐 `packetsize` 与隧道 MTU**：
   - 对 MTU `1280–1340` 的虚拟隧道，勿留 `packetsize = 0`（自动值易贴边引发分片放大丢包）；显式设为略低于隧道实效 MTU 的值（如 `1200` 字节），并以 `ping -D -c 20 -i 0.05 -s 1200 <STREAM_TARGET_IP>` 验证突发大包 `0.0%` 丢包与低方差。
4. **Tailscale TCP DERP 与 EasyTier UDP Relay 优先级**：
   - 若 `tailscale netcheck` 显示 `UDP: false` 且 `IPv4: (no addr found)`，说明 Tailscale 被迫退回纯 TCP DERP（易出现队头阻塞与高抖动）；此时优先确认代理 TUN 是否劫持 `UDP/3478` 与 `endpoint-independent-nat` 是否生效，或暂切至已实测 `0.0%` 大包丢包的 EasyTier UDP 中继通道。
   - 若两类隧道共用同一台中继云主机，必须确保同一时刻只压一条流且总码率低于该中继上限。
5. **警惕残留虚拟网卡的 mDNS 自动覆盖**：
   - 若主被控端同时装有旧组网工具（如 ZeroTier 历史私网），被控端 mDNS（`<HOST>.local.`）可能会将慢路径虚拟 IP 自动写入 Moonlight `hosts.<n>.localaddress`，导致重连后绕回高延迟隧道；应通过 `route -n get <localaddress>` 与 `ping` 核查真实出接口（必要时停用旧虚拟网或固定走手动地址）。
6. **中继云主机 UDP 缓冲区检查**：
   - 中继节点长期运行出现 `UdpRcvbufErrors` 激增或突发 UDP 丢包时，检查 `net.core.rmem_default` / `rmem_max` / `wmem_default` / `wmem_max`（Linux 默认常仅 `212992` B ≈ `208 KB`）；建议持久化调大至 `rmem_default=2097152`、`rmem_max=8388608`、`netdev_max_backlog=4096`（`/etc/sysctl.d/99-relay-udp.conf`），低峰重启中继服务后新 socket 全面生效。

## 6. 「直连已通但实流仍高 loss」的四向对照定位法

当 `easytier-cli peer` 已显示 `p2p`（含 `p2p tcp`）、空闲 `ping` 正常，但串流时仍报高丢包或百毫秒级抖动时，用以下四向对照在 1 分钟内锁定瓶颈层级：

| 对照测试 | 异常特征 | 真正瓶颈所在 |
| :--- | :--- | :--- |
| **1. 物理 LAN ping（网关 / 同局域网主机）** | 物理直连本身高抖动或丢包 | Wi-Fi 节能、射频干扰、AP/路由器问题 |
| **2. 经虚拟网 ping 同局域网对端（如 `en0` 仅数 ms，虚拟网却飙升至数十至数百 ms）** | 物理 LAN 平稳、但串流期间**所有虚拟网对端（含同局域网 UDP 节点）延迟一起飙升**，且 `netstat` 可见隧道 `Recv-Q` 非零积压 | **本机 VPN 守护进程事件循环阻塞**（典型为 macOS EasyTier 未开 `multi_thread = true`、双实例共进程或累积状态异常/残留重复 TCP 连接）；停止串流后延迟会瞬间回落 |
| **3. 另选一台同办公网参考机 ping / 测速同一家网被控端** | 参考机稳定 `10–17 ms / 0%` 丢包，仅控制端抖动 | 控制端本机问题（进程单线程阻塞、代理/防火墙拦截、或控制端无线链路） |
| **4. 阶梯 UDP 突发与 60 fps 帧突发模拟（12 / 18 / 25 / 35 Mbps + 每 16.6 ms 连发 38 包）** | 低码率正常、高码率或帧突发时 `max_gap > 50 ms` 或出现乱序（`ooo > 0`） | 上行带宽上限、TCP-over-TCP 队头阻塞或并行双隧道乱序；应排查重复 `ESTABLISHED` TCP 连接、核对并发 `rx/tx` 是否在双连接间切换，并按实测拐点控制码率 |

排查细节：
- **抓 live 现场优于复盘空闲状态**：单线程事件循环阻塞在串流停止后瞬间消失，须在串流高负载**进行中**同步采样 `netstat -an -p tcp`（关注 `Recv-Q`/`Send-Q` 与同一对端是否出现多条 `ESTABLISHED`）、`easytier-cli -v peer` 单连接字节增量与同局域网 `ping`。
- **中继机交叉验证 STUN 与入站端口**：测试公网端口可达性或 STUN 可用性时，必须同时由公网中继机发包作对照组，区分「被控端路由/防火墙/进程未放行」与「办公网出口拦截」。
- **核对「假 `p2p` vs 真实零中继」**：压测前后采样 `easytier-cli -v peer` 的 `rx_bytes`/`tx_bytes`，确认被控端增量等于测试总量、中继机增量仅剩 KB 级心跳。
