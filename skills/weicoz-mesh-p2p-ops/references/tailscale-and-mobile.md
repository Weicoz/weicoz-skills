# Tailscale 固定 IP、DERP 与移动端单 VPN 共存指南

## 1. EasyTier vs Tailscale（游戏串流场景选型口径）

| 维度 | Tailscale | EasyTier `2.6.4` | 选型结论 |
| :--- | :--- | :--- | :--- |
| **直连通信机制** | WireGuard（纯 UDP）按需直连，无业务时 peer 进入 `idle` | 维护全网 OSPF，同时支持 `udp` / `wg` / `tcp` 监听与 `mapped_listeners` 公告 | Tailscale 空载 CPU 更低；禁 UDP 办公网下仅有 EasyTier 可靠 `tcp://` 直连穿透 |
| **穿网能力（UDP 受限时）** | 依赖 `UDP 3478` STUN + UDP 打洞，无 TCP 直连监听模式；一旦 `netcheck` 出现 `UDP: false` 即锁死 TCP DERP 中继 | 可对具备公网 IPv4 + UPnP 的被控端公告 `mapped_listeners = ["tcp://<PUBLIC_IP>:11010"]`，客户端经信令自动建立 `p2p tcp` | 正常 UDP 环境优先比对直连质量；办公网拦 UDP/禁 IPv6 时改用 EasyTier TCP P2P |
| **突发流量稳定性** | WireGuard 直连稳定；但退回 DERP 中继时受中继带宽上限与 TCP-over-TCP 队头阻塞限制（实测高码率易丢包 80%+） | macOS 上 `2.6.4` 漏设 `multi_thread = true` 易阻塞事件循环，偶发高突发写满队列假死（`#2440`） | 先看实际是否 `direct`/`p2p`：Tailscale 为 DERP 时不得跑高码率串流；EasyTier 务必开启 `multi_thread` |
| **移动端双开冲突** | 原生 App 独占系统 VPN；代理内核可内嵌节点 | 移动端单独开启也会与代理软件争抢 VPN 位 | 手机与代理同开需走内嵌出站方案 |

### 常见疑问：为什么同一网络下 EasyTier 能直连而 Tailscale 不行？

在「办公网拦截 `UDP 3478` STUN / 未建链出站 UDP、且家网有公网 IPv4 + UPnP」环境下，两者的本质差异在**传输协议栈**：

1. **EasyTier 在此场景下实际走的是 `p2p tcp`，未必是 UDP 打洞**：被控端开放 `tcp://0.0.0.0:11010` + 路由器 UPnP `TCP 11010` + `mapped_listeners` 后，控制端直接向家网公网 TCP 端口发起三次握手建连（绕过被拦截的 UDP 路径）。
2. **Tailscale 只支持 WireGuard（UDP）直连**：即使被控端已成功映射 `UDP 41641` 且自身 `netcheck` 显示 `UDP: true`，只要办公网控制端 `netcheck` 为 `UDP: false`（`IPv4: (no addr found)`），Tailscale 便无法建立任何直连，只能永久退回 DERP（TCP 中继）。
3. **易混的例外**：同处家网路由下若某台设备（如 NAS）未挂代理 TUN 且能先发包打开锥形映射，EasyTier 仍可能与办公网个别节点建立 `p2p udp`；但这属于双向状态打洞特例，不能据此推断 Tailscale 也能直连。

### Tailscale 退回 DERP 卡顿的 4 项常见根因

| 根因 | 判定证据 | 处理方向 |
| :--- | :--- | :--- |
| **办公网拦 `UDP 3478` STUN / 未建链 UDP** | 绑定物理网卡直测公共 STUN 超时（中继机对照正常），`tailscale netcheck` 显示 `UDP: false` | 非网管权限下无法强行直连 Tailscale；大流量改走 EasyTier `p2p tcp`，Tailscale 仅留作 SSH/管理备援 |
| **代理 TUN 覆写 `endpoint-independent-nat`** | 客户端订阅 YAML 为 `true`，但桌面壳 `config.json` 中 `patchClashConfig.tun.endpoint-independent-nat` 为 `false` 压过订阅 | 改为 `true` 并重建 TUN 后复测 `tailscale netcheck`（若仍 `UDP: false` 则属上游网络拦截） |
| **DERP 域名被 Fake-IP 劫持** | `dig +short <DERP_DOMAIN> A` 返回 `198.18.0.0/15`，`netcheck` 丢失自定义 DERP 延迟 | 将 DERP 域名加入 `fake-ip-filter` 与 `DIRECT`，并排除 `route-exclude-address` |
| **DERP 云主机带宽打满与 TCP-over-TCP 阻塞** | 小包 ping 正常（10–20 ms），但高码率 UDP 压测/实流丢包飙升、大包 DF 探测高丢包 | 客户端码率须控制在 DERP 上限 60%–75% 以内，或彻底切换至无中继的 P2P 通道 |

## 2. 配置 Tailscale 固定 / 自定义 IPv4

Tailscale 支持为每台已注册机器绑定永久静态内网 IP，也支持通过 ACL 规划不同设备分组的子段：

1. **单机自定义**：登录 [Tailscale Admin Console](https://login.tailscale.com/admin/machines)，点击目标机器右侧 `...` 菜单 → **Edit machine IPv4**；只要不从控制台删除设备或清空节点密钥重新注册，该 IPv4 长期不变，同时可启用 MagicDNS 配合固定域名访问。
2. **分组 IP 池（`nodeAttrs[].ipPool`）**：可在 Tailnet 策略文件中为管理员或特定标签组指定专属子网池，统一新设备分配范围。
3. **网段限制（重要）**：上述两种自定义均在 Free（Personal）方案可用，但目标 IP **必须**位于 RFC 6598 CGNAT 地址空间（`/10`）内，且必须避开文档规定的官方保留子段（如 MagicDNS Quad100 与内置服务保留段）；**不支持**直接设为企业内网（如 RFC 1918 常见私有网段）等段外 IP。若需访问段外私有网段，请使用 **Subnet Router（子网路由器）** 转发。
4. **移动端内嵌节点做法**：Mihomo / Stash / Loon 原生 `tailscale` 节点不支持在客户端配置中写死本机 IP；应先在节点上配置固定 `hostname` 完成首次网页或 Auth Key 授权入网，再去控制台对该设备执行 **Edit machine IPv4** 永久固定。

## 3. 自建 DERP 排障核对

当两端都在对称 NAT 或跨运营商环境无法 UDP 打洞时，会通过私有 DERP 节点中转，检查以下三点：

1. 用 `tailscale debug derp-map` 确认自建 Region（如 Region ID >= 900）节点域名、公网 IP、`STUNPort` 与 `DERPPort` 下发正确。
2. 对该 DERP 域名执行 `dig +short <DERP_DOMAIN> A`：若返回 `198.18.0.0/15`（代理 Fake-IP），会导致代理劫持 STUN/DERP 控制面。需将该域名加入代理的 `fake-ip-filter` 与 `DIRECT` 规则，并转 `weicoz-claude-citadel-routing` 同步发布主备配置。
3. 检查系统代理 TUN 排除列表与公网路由表（`route -n get <DERP_IP>` / `route print`），使 `tailscale netcheck --verbose` 能正确收到 STUN UDP 回包且实测出自定义 DERP 毫秒延迟（避免 `UDP: false` 导致对称网退回纯 TCP 中继）。

## 4. 手机/移动端：与 Clash / 代理同开单 VPN 共存

手机系统（Android / iOS）同一时刻仅允许存在**一条**全局 VPN 隧道。无需另装并切换独立 Tailscale App，可按客户端内核直接集成：

### 方案 A：Android（Mihomo / Clash Meta 内核，如 FlClash、CMFA）

Mihomo（如实测验证的 `v1.19.32`）已内置 `tsnet` 实现 `type: tailscale` 出站，可直接作为代理配置中的一个出站节点：

```yaml
proxies:
  - name: "Tailscale-Mesh"
    type: tailscale
    hostname: "<MOBILE_NODE_NAME>"
    state-dir: "./tailscale"
    # 建议为每台手机在控制台签发独立的一次性、非临时（non-ephemeral）、短有效期（如 7 天）auth-key；
    # 设备上线并固定 IP 后从配置移除
    auth-key: "${TAILSCALE_AUTH_KEY}"
    accept-routes: true
    udp: true

rules:
  # 将尾网 CGNAT 网段直连指入内置 tailscale 节点，外网继续走原代理策略组
  - IP-CIDR,<TAILNET_CGNAT_CIDR>,Tailscale-Mesh,no-resolve
```

- **Auth Key 无头入网说明**：Mihomo / 部分代理壳不会像 Loon/Stash 那样弹系统交互登录通知，建议设置 `state-dir: "./tailscale"` 并为每台移动端在控制台单独签发**一次性、非临时（non-ephemeral）、短有效期（如 7 天）`auth-key`** 完成首次入网；确认设备出现在 Tailnet 且完成固定 IPv4 后，应及时从订阅配置中移除已消费的 `auth-key`。
- 验证：保存前使用内置或本机同核心 `mihomo -t -f <config.yaml>` 确认配置测试通过。
- 注意事项：部分简化壳 App 的表单 UI 不支持渲染非标出站字段，需用“原始 YAML 导入/覆盖脚本”接入；此外蜂窝网络高码率串流下的实际帧抖动须实流验收，不凭本地校验替代。

### 方案 B：iOS（按客户端能力分支）

| 客户端 | 单 VPN 接入 Tailscale 方式 | 说明 |
| :--- | :--- | :--- |
| **Stash**（≥ 3.4.0） | 原生 `type: tailscale` 节点 | 直接写入配置或图形面板配置 `auth-key` / 交互登录与 `hostname`、`udp: true` |
| **Loon**（≥ 3.5.4 build 1016） | 原生 `tailscale` 节点 | 配置 `Tailscale = tailscale, hostname=<MOBILE_NODE_NAME>, accept-routes=true, magic-dns=true, udp=true`；留空 `auth-key` 时首次使用需允许 Loon 系统通知，点击通知完成网页授权 |
| **Surge** | 原生 Tailscale 策略节点 | 通过策略组和规则将 Tailnet 网段转发至内嵌节点 |
| **Shadowrocket 等（无原生支持时）** | 改用 **`type: wireguard`** | 经服务端（如自建 WireGuard 门户）接入同一私网网段，`allowed-ips` 放行内网网段并保留 `udp: true`、`mtu: 1380` |

- **多端统一订阅构建隔离**：在同一份订阅模板面向桌面与多款移动客户端构建时，应在自定义策略组使用客户端白名单（`clients` 过滤）仅向目标移动端下发内嵌 `tailscale` 节点，避免桌面端引入冗余节点或向不支持原生 `tailscale` 语法的 INI 客户端输出无效行。
