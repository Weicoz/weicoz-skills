# EasyTier 排障与配置手册

本文记录生产多机验证过的 EasyTier 排障机制与版本级坑点，全部采用脱敏占位符，实际参数从各自运行环境或私有清单注入。

## 1. 广播反射风暴根因与双保险修复

### 触发条件（缺一不可时仍需全链核对）
1. 宿主机开启数据包转发（macOS 上 `net.inet.ip.forwarding = 1`）。
2. 客户端虚拟网卡 `utun` 处于点对点（`POINTOPOINT`）状态且系统路由表没有 `<MESH_BCAST_IP>` 的本地屏蔽路由。
3. 本机局域网发现或跨屏协作软件（如高频向 `<MESH_BCAST_IP>` 发广播发现包的后台进程）持续发送 UDP 广播，且虚拟网各节点 `enable_udp_broadcast_relay = true` 会进一步将广播跨域放大。

### 现象特征
- EasyTier 守护进程单核 CPU 持续异常偏高，`utun` 速率达数千至上万 PPS，上行物理网卡流量激增。
- 对端与中继延迟跳变至 `300 ms` 至 `1000+ ms` 且高丢包，TCP/P2P 连接反复断开重连。
- 在中继节点对 `tun` 口抓包时，可见**相同 IP ID 且 TTL 逐跳递减**的同一广播报在毫秒内反复环路转发。

### 双保险修复（系统路由层 + EasyTier ACL 层）
- **macOS 系统层**（阻止内核把虚拟网广播回灌给自身 `utun`）：
  - 通过系统守护机制在开机和修障时执行黑洞路由：
    ```bash
    sudo route -n add -host <MESH_BCAST_IP> 127.0.0.1 -blackhole
    ```
  - 同时关闭所有节点的 `enable_udp_broadcast_relay = false`。
- **EasyTier ACL 层**（即使未部署系统路由的节点，也在虚拟网入站/出站/转发三链拦截）：
  - 在中继端与各客户端配置 `[acl.acl_v1]`（`2.6.4` 版本已实测有效）。

## 2. EasyTier 2.6.x 实测硬坑清单

| 坑点 | 原因与表现 | 处理方案 |
| :--- | :--- | :--- |
| **`[acl.acl_v1]` 写入后零命中** | 在 `acl.proto` 枚举中 `protocol = 0` 对应 `Unspecified`，不匹配任何流量，导致规则显示生效但放行所有包 | 必须使用 **`protocol = 5`（`Any`）** 或 `protocol = 2`（`UDP`），`chain_type` 设为 `1/2/3`（入站/出站/转发），`action = 2`（丢弃），`default_action = 1`（允许） |
| **macOS `2.6.4` 高突发流量 `utun` 假死** | 对端高码率突发（如百 MB 级下行或高帧率串流）后，虚拟网卡收发包停滞，`ping` 报错 `sendto: No buffer space available`，但同进程内 `rpc-portal` 与其他网络实例仍通（对应上游问题 `#2440`） | 验证确认 `netstat -I <utun> -b` 计数字段静止即判定触发；需重启守护进程 `launchctl kickstart -k system/easytier-gui`，游戏串流主力通道优先切换为 Tailscale |
| **Windows 多虚拟网卡刷 `code: 10049` 日志** | 存在 VMware/Hyper-V 等未连接适配器的 `169.254.x.x` `Tentative` 地址时，EasyTier 逐网卡绑定源地址触发大量 `AddrNotAvailable` | 在 `[flags]` 下显式添加 **`bind_device = false`** |
| **Windows TOML 与远程脚本编码坑** | 记事本或 PowerShell `Set-Content -Encoding UTF8` 带 BOM 会导致 TOML 解析失败；`cmd.exe` 单行命令超 `8191` 字符会截断报错 | 写入文件使用 `[System.Text.UTF8Encoding]::new($false)`；远端短指令走 UTF-16LE Base64 的 `powershell -NoProfile -EncodedCommand`，完整 TOML 优先走 `scp` 传输并附 `--check-config` 校验 |
| **Windows GUI 静默升级遗漏 CLI 与服务** | 官方 `x64-setup.exe /S` 更新 `easytier-gui.exe`，不一定附带最新 `easytier-cli.exe` 与 `--daemon` 系统服务 | 升级后从同版本压缩包补齐 `easytier-cli.exe` 并核对 `--version`；用 `sc.exe` 注册服务加载 `config.d`，并移除 `HKCU\...\Run` 中旧自启项防止端口与虚拟 IP 冲突 |
| **配置了 `route-exclude-address` 反而无法直连** | 只排除了目标对端公网 IP 而没有同步让 STUN 域名/端口直连，导致 STUN 探测走物理口、打洞包却走代理口或相反，两侧公网映射端口完全不一致 | 代理排除策略中确保控制面中继、STUN 域名解析与 P2P 进程遵循同一路径口径，避免把单个对端公网 IP 孤立塞入 TUN 排除列表 |
| **Bettbox / Mihomo `route-exclude-address` 或 EIM 不生效/重启丢失** | macOS 仅 `PATCH /configs` 更新排除列表不重建内核路由表；桌面壳 `config.json` 中 `patchClashConfig.tun.endpoint-independent-nat: false` 会覆盖订阅 YAML 的 `true`；Windows 开启 `bypassPrivateRoute=true` 会用 `route-address` 覆盖 `route-exclude-address` | macOS 通过 API 切换 `tun.enable` `false -> true` 触发重建并同步持久化进 `config.json`；Windows 物理网卡补低 metric 持久化主机路由绕过中继 IP |
| **macOS 单线程事件循环在高码率下阻塞（连同局域网都高延迟）** | 客户端 `[flags]` 漏设 `multi_thread = true`（且常与第二实例共进程 + `use_smoltcp = true`），大码率串流时内核 `Recv-Q` 积压数万字节，连同局域网 UDP 对端 RTT 也一起飙升数倍、甚至 `rpc-portal` 短暂报 `Timeout: deadline has elapsed` | 在 `[flags]` 补齐 `multi_thread = true` 与 `multi_thread_count = 4`，并重启守护进程（macOS：`sudo launchctl kickstart -k system/easytier-gui`）清理累积状态与残留重复连接 |
| **多出口 CGNAT 下两台设备同在办公网却对家网表现迥异** | 同一家网路由下，未挂代理 TUN 的设备（如 NAS）直发外网建立真实 NAT 映射且 TCP NAT 为锥形；挂了代理 TUN（`find-process-mode: off`）的 PC 出站被捕获，导致 `tcp_nat_type` 变为 `Symmetric` 且 UDP 打洞易失败 | 用中继机 `easytier-cli -v peer` 对照全网各端真实公网 `IP:端口` 与 `nat_type`，必要时在代理排除清单或主机路由中放行对端公网网段，或直接启用第 4 节的 TCP 直连监听 |

## 4. 纯 IPv4 禁 UDP/无 IPv6 办公网：UPnP TCP 直连 + `p2p_only` 方案

当办公网出口丢弃 `UDP 3478` STUN 与未建链出站 UDP、且无法使用 IPv6 或联系网管时，只要**被控端具备公网 IPv4 且家网路由支持 UPnP/NAT-PMP**，可用 TCP 直连绕过 UDP 封锁并彻底消除中继流量：

1. **先用最小探针证实「TCP 入站通、UDP 被拦」**：
   - 在公网中继机与办公网两端同时向已知公共 STUN（`UDP 3478`）发包，确认中继机可收包而办公网端超时。
   - 在被控端路由器临时添加 `UPnP TCP` 映射并监听测试端口，由办公网控制端（绑定物理网卡）直连测 RTT 与下行吞吐（区分 `bypass=false` 与 `bypass=true` 是否受代理 TUN 影响）。
2. **被控端开启 `tcp://` 监听与永久 UPnP 映射**：
   - 路由器添加 `lease=0` 的永久 UPnP 映射：`TCP 11010`、`UDP 11010`、`UDP 11011` → `<HOST_LAN_IP>`。
   - 被控端 `config.d/*.toml` 的 `listeners` 补齐 `"tcp://0.0.0.0:11010"`，并配置：
     ```toml
     mapped_listeners = [
         "tcp://<HOST_PUBLIC_IP>:11010",
     ]
     ```
   - 重启被控端服务后，其余节点经中继信令会自动发现 `tcp://<HOST_PUBLIC_IP>:11010` 并建连，无需逐台硬编码 IP。
   - 控制端代理 TUN 的 `route-exclude-address` 需加入 `<HOST_PUBLIC_IP>/32`，确保 TCP 直连不经代理绕行。
3. **动态公网 IP 自愈（针对宽带 PPPoE 重拨）**：
   - 在被控端部署每 15 分钟运行的定时脚本：查询路由器 UPnP `GetExternalIPAddress`，自动续期 `lease=0` 映射；若公网 IP 变更，同时调用 `easytier-cli -p 127.0.0.1:<RPC_PORT> mapped-listener remove/add` 热更新并回写 `.toml`。
4. **验收零中继后再锁定 `p2p_only = true`**：
   - 压测期间对照 `easytier-cli -v peer` 的 `rx/tx` 增量：直连对端承载全部流量，中继节点仅增长 KB 级信令心跳。
   - 仅在确认**所有需互通的对端均已为 `cost = p2p`** 后，才在 `[flags]` 写入 `p2p_only = true`；**严禁**在目标仍为 `relay(2)` 时开启 `p2p_only = true`，否则会立即中断 SSH 与串流。
   - 若控制端仍需访问少量尚未直连的 `relay(2)` 节点（如远端 NAS 或备用云主机），可仅在被控端开启 `p2p_only = true`、暂不在控制端全局开启。

## 5. 脱敏配置模板

### 客户端参考模板（macOS / Linux / Windows 通用基线）

```toml
hostname = "<NODE_HOSTNAME>"
instance_name = "<MESH_NAME>"
instance_id = "<UUID>"
ipv4 = "<NODE_MESH_IP>/<PREFIX_LEN>"
dhcp = false
listeners = [
    "udp://0.0.0.0:11010",
    "wg://0.0.0.0:11011",
]

[network_identity]
network_name = "<MESH_NAME>"
network_secret = "${EASYTIER_NETWORK_SECRET}"

# 仅保留可控中继并把 UDP/WG 排在 TCP 之前，清理失效公共中继
[[peer]]
uri = "udp://<RELAY_PUBLIC_IP>:11010"

[[peer]]
uri = "wg://<RELAY_PUBLIC_IP>:11011"

[[peer]]
uri = "tcp://<RELAY_PUBLIC_IP>:11010"

[flags]
mtu = 1440
accept_dns = true
default_protocol = "udp"
disable_kcp_input = true
disable_quic_input = true
enable_udp_broadcast_relay = false
latency_first = false
multi_thread = true
multi_thread_count = 2
need_p2p = true
proxy_forward_by_system = false
relay_all_peer_rpc = false
use_smoltcp = true
# Windows 多虚拟网卡遇到 10049 Bind 报错时取消下一行注释：
# bind_device = false
```

### `[acl.acl_v1]` 广播丢弃标准段（必须用 `protocol = 5`）

```toml
[acl.acl_v1]

[[acl.acl_v1.chains]]
name = "drop_broadcast_in"
chain_type = 1
enabled = true
default_action = 1

[[acl.acl_v1.chains.rules]]
name = "drop_easytier_broadcast_in"
priority = 1000
action = 2
enabled = true
protocol = 5
source_ips = []
destination_ips = ["<MESH_BCAST_IP>/32"]
ports = []
source_ports = []
rate_limit = 0
burst_limit = 0
stateful = false

[[acl.acl_v1.chains]]
name = "drop_broadcast_out"
chain_type = 2
enabled = true
default_action = 1

[[acl.acl_v1.chains.rules]]
name = "drop_easytier_broadcast_out"
priority = 1000
action = 2
enabled = true
protocol = 5
source_ips = []
destination_ips = ["<MESH_BCAST_IP>/32"]
ports = []
source_ports = []
rate_limit = 0
burst_limit = 0
stateful = false

[[acl.acl_v1.chains]]
name = "drop_broadcast_fwd"
chain_type = 3
enabled = true
default_action = 1

[[acl.acl_v1.chains.rules]]
name = "drop_easytier_broadcast_fwd"
priority = 1000
action = 2
enabled = true
protocol = 5
source_ips = []
destination_ips = ["<MESH_BCAST_IP>/32"]
ports = []
source_ports = []
rate_limit = 0
burst_limit = 0
stateful = false
```
