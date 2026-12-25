# 动态公网 IP + 代理 TUN + 叠加组网排障与永久防回退

覆盖「家宽动态公网 IP + 代理 TUN（mihomo / Clash / Bettbox）+ EasyTier / ZeroTier 叠加组网」层面的失败链、**5 大反直觉坑**、**永久防回退规则模式**与 **Moonlight/Sunshine 跨网串流基线**。底层 P2P 选型、Tailscale/DERP、广播风暴与单线程阻塞请结合 `weicoz-mesh-p2p-ops` 使用。

---

## 1. 完整失败链（为什么突然抖动断连）

1. 串流服务端所在家宽发生 **PPPoE 重拨换公网 IP**（服务端 UPnP 同步脚本自动更新 `mapped_listeners` 为新 `<HOME_WAN_IP>`）。
2. 客户端侧代理 TUN 的 `route-exclude-address` 仍只写着旧的 `/32` IP（或刷新订阅后丢弃了手写 `/32`），**缺失新公网 IP**。
3. 叠加组网的 P2P 隧道连接虽命中代理规则里的 `DIRECT`，但流量**仍先进入用户态 TUN 栈**（如核心 `Mips` / `processors-per-channel=1` 进行二次 TCP 终结与转发）。
4. 在高码率串流压力下，用户态 TUN 栈引发明显抖动与断流，叠加组网日志出现典型报错：
   - `session id mismatch`
   - `peer conn is closed`
   - `peer rpc transport read aborted`
5. 上层 Moonlight 串流卡顿、掉帧乃至直接断连。

---

## 2. 5 大反直觉排障坑

### 坑 1：`rules: PROCESS-NAME / IP-CIDR -> DIRECT` ≠ 绕过 TUN

- **真相**：在开启 TUN 模式的代理核心（mihomo / Clash / Bettbox）中，`DIRECT` 只是告诉核心「发往真实出口而非代理节点」，但数据包**依然会先被系统路由导进虚拟 TUN 网卡**，经核心用户态协议栈拆包/重组后再转发，照样承受额外上下文切换与 TCP 二次终结风险。
- **真正绕过 TUN 的唯一方式**：经 OS 物理网卡主机路由或代理配置的 `tun.route-exclude-address` 让内核直接把目标段发往物理网关，完全不进 TUN。
- **桌面端持久配置覆写暗坑**：Bettbox 桌面端的 `TunExt.getRealTun` 会使用本地持久配置 `networkProps.bypassPrivateRouteAddress` **无条件覆写**订阅 YAML 里的 `tun.route-exclude-address`！
  - macOS / 常见桌面端常位于应用配置目录的 `config.json`；
  - **Windows 端可能位于 `shared_preferences.json` 内的 `flutter.config` 嵌套 JSON 字符串字段中**（直接改订阅 YAML 重载会被静默覆盖回去）。

### 坑 2：`Find-NetRoute` 指向 TUN ≠ 实际 socket 走 TUN

- **真相**：当叠加组网开启 `bind_device=true` 时，守护进程创建 socket 会直接绑定物理网卡源 IP，绕开默认路由表查询结果；此时单独看 `Find-NetRoute -RemoteIPAddress <HOME_WAN_IP>` 显示走虚拟网卡，可能与真实流量路径不符。
- **正确核验**：同时检查进程真实连接的本地源地址与代理运行态连接表：

```powershell
# Windows（PS5.1 兼容）：核对叠加组网进程的真实 LocalAddress 是否为物理网卡 IP
$proc = Get-Process -Name "easytier-core" -ErrorAction SilentlyContinue
if ($proc) {
  Get-NetTCPConnection -OwningProcess $proc.Id -ErrorAction SilentlyContinue |
    Select-Object LocalAddress, LocalPort, RemoteAddress, RemotePort, State
}
```

```bash
# 同步核对代理控制 API /connections，确认无命中 <HOME_WAN_IP> 或叠加网端口的活跃连接
curl -fsS "http://127.0.0.1:<CLASH_API_PORT>/connections" | \
  python3 -c 'import sys,json; d=json.load(sys.stdin); print([c["metadata"] for c in d.get("connections",[]) if "<HOME_WAN_IP>" in str(c)])'
```

### 坑 3：`ping` 公网 IP 返回 `<1ms` / `TTL=128` 可能是 TUN 假响应

- **真相**：代理 TUN 开启 `disable-icmp-forwarding=true` 时，内核发进 TUN 的 ICMP Echo Request 会被本地代理进程直接拦截代答，导致 `ping <HOME_WAN_IP>` 出现极不合理的 `<1ms` 或 `TTL=128`。
- **判定**：不要把这种回显当成真实外网 RTT，务必先确认目标 IP 是否真的被排除在 TUN 之外，并对比 TCP 握手耗时或 `easytier-cli peer` 实测延迟。

### 坑 4：`ping <MESH_HOST_IP>` 0% 丢包 ≠ 隧道健康

- **真相**：小包 ICMP 0% 丢包只代表隧道 ICMP 基线通畅，不能反映高码率视频流下的协议栈抖动或连接频繁重建。
- **正确核验**：查看 EasyTier RPC `peer` 表中的 `tunnel` 协议、`lat`（延迟）、`loss`（丢包率）以及 `tx` 字节是否持续平滑增长：

```bash
easytier-cli -p 127.0.0.1:<RPC_PORT> peer
easytier-cli -p 127.0.0.1:<RPC_PORT> route
```

### 坑 5：勿盲目把 `tcp` tunnel 当故障强切 UDP

- **真相**：客户端位于办公网 CGNAT / 严苛企业防火墙后时，网络设备常直接丢弃未建链的出站 UDP（导致 UDP 打洞永远失败）。因此串流服务端常**故意**配置：
  - `mapped_listeners = ["tcp://<HOME_WAN_IP>:<PORT>"]`
  - `p2p_only = true`
- **红线**：在 `p2p_only = true` 下删掉 `tcp://` 监听或强制只留 UDP，会导致办公网客户端直接失联！确认是否需要保留 TCP 前，必须先对照客户端网络环境的 UDP 放行情况（详见 `weicoz-mesh-p2p-ops`）。

---

## 3. 永久防回退规则模式

彻底解决「PPPoE 换 IP + 刷新订阅后绕回 TUN」的三步固化方案：

### 步骤 1：用 `whois` 确定家宽宽带聚合网段

不要只排除单个易变的 `/32`，先对当前 `<HOME_WAN_IP>` 查 `whois`，确认运营商分配给当地家宽的 CIDR 网段（记为 `<HOME_WAN_CIDR>`，例如 RFC 5737 示例 `203.0.113.0/24`）：

```bash
whois <HOME_WAN_IP> | grep -Ei 'inetnum|cidr|route|netname|descr'
```

### 步骤 2：双处同步写入排除网段（订阅 YAML + 桌面端持久配置）

1. **代理订阅 YAML**（涉及单主源分流维护时委派 `weicoz-claude-citadel-routing`）：
   在 `tun.route-exclude-address` 中加入 `<HOME_WAN_CIDR>`（示例采用 RFC 5737 文档地址 `203.0.113.0/24`）：

```yaml
tun:
  enable: true
  route-exclude-address:
    - 203.0.113.0/24   # 替换为 whois 核实后的 <HOME_WAN_CIDR>
```

2. **桌面端本地持久配置（Bettbox 防覆写）**：
   将同一 `<HOME_WAN_CIDR>` 同步写入 `networkProps.bypassPrivateRouteAddress`：
   - 若使用 `config.json`：直接更新 JSON 中的 `networkProps.bypassPrivateRouteAddress` 数组；
   - 若为 Windows 端 `shared_preferences.json`：先解析顶层 JSON，再把键 `flutter.config` 对应的 **JSON 字符串**二次 `JSON.parse`，更新 `networkProps.bypassPrivateRouteAddress` 后重新 `JSON.stringify` 写回（改前必备份原文件，修改前先优雅退出桌面端防退出回写覆盖）。
   - **自动化脚本建议**：预留 `--extra-exclude <CIDR>` 参数，方便未来 PPPoE 越段分配新前缀时一键追加而不覆盖既有排除列表。

### 步骤 3：补齐辅助叠加网进程直连规则

若同时装有辅助叠加组网守护进程（如带外应急通道 ZeroTier），需在代理分流规则中补齐进程直连，防止其控制面或数据面流量误绕海外代理节点：

```yaml
rules:
  - PROCESS-NAME,zerotier-one_x64.exe,DIRECT   # Windows
  - PROCESS-NAME,zerotier-one,DIRECT           # macOS / Linux
```

### 生效验收清单

- 重载/重启代理客户端后，检查运行态配置确认 `tun.route-exclude-address` 包含 `<HOME_WAN_CIDR>`；
- 核对代理控制 API `/connections`，确认发往 `<HOME_WAN_IP>` 的叠加网流量**不再出现在代理连接表中**；
- 核对 `Get-NetTCPConnection -OwningProcess <pid>`（Windows）或 `lsof -nP -iTCP -a -p <pid>`（macOS）显示绑定物理网卡 IP；
- 核对 `easytier-cli -p 127.0.0.1:<RPC_PORT> peer` 延迟稳定、丢包 `0.0%`、`tx` 持续增长，日志不再出现 `session id mismatch` / `peer conn is closed` / `peer rpc transport read aborted`。

---

## 4. Moonlight / Sunshine 跨网串流基线与统计浮层验收

### 4.1 推荐跨网基线

| 侧 | 参数 | 推荐基线 | 说明 |
| :--- | :--- | :--- | :--- |
| **Moonlight 客户端** | 分辨率与帧率 | `1080p 60fps` | 对齐宿主机 `FrameRateLimit=60.000000` |
| **Moonlight 客户端** | 解码器 | HEVC 硬件解码 | 优先利用客户端硬解降低解码耗时 |
| **Moonlight 客户端** | 跨网码率甜点 | `12000 kbps` | 链路不稳或跨网抖动时，从 `20000 kbps` 下调至 `12000 kbps` 即可大幅减少突发拥塞与掉帧 |
| **Sunshine 服务端** | NVENC 预设 | `preset 1`（最快/最低延迟） | 优先保证低延迟与帧时间稳定 |
| **Sunshine 服务端** | 高开销开关 | 关闭 `two-pass`、关闭 `spatial-aq` | 减少单帧编码耗时与显存/算力瞬时尖峰 |

### 4.2 用 Moonlight 统计浮层做最终端到端定界

实流验收时，在客户端按下快捷键开启性能统计浮层：
- **Windows / Linux**：`Ctrl+Alt+Shift+S`
- **macOS**：`⌃⌥⇧S`（`Control+Option+Shift+S`）

按浮层指标做最终归因：
- **Network latency / jitter / Frames dropped by network 异常**：归因于物理链、代理 TUN 或叠加网隧道 → 回查本手册 §1–§3 或 `weicoz-mesh-p2p-ops`。
- **Host processing latency 偏高或波动大**：归因于宿主机 GPU/显存/硬缺页或 NVENC → 回查 `references/windows-host-tuning.md` 与 `references/sunshine-nvenc-recovery.md`。
- **Average decoding time 偏高 / Rendering lag**：归因于客户端解码器未走硬解、节能模式或本地显示器刷新率不匹配。
