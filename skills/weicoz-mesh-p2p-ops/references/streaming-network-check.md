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
