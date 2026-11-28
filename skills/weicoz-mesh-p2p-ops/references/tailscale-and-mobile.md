# Tailscale 固定 IP、DERP 与移动端单 VPN 共存指南

## 1. EasyTier vs Tailscale（游戏串流场景选型口径）

| 维度 | Tailscale | EasyTier `2.6.4` | 选型结论 |
| :--- | :--- | :--- | :--- |
| **直连通信机制** | WireGuard 按需直连，无业务时 peer 进入 `idle` | 维护全网 OSPF、持续打洞与探活心跳 | Tailscale 空载常驻 CPU 明显更低 |
| **穿网能力** | 自动通过路由器 UPnP/NAT-PMP 映射端口 | 依赖配置列表中的 STUN 与参数调优 | 被控端在家用路由下 Tailscale 极易直连 |
| **突发流量稳定性** | WireGuard 批处理稳定，高码率串流抗突发强 | macOS 上 `2.6.4` 偶发高突发写满队列假死（`#2440`） | macOS 客户端串流主用 Tailscale，EasyTier 作多机全互联与兜底 |
| **移动端双开冲突** | 原生 App 独占系统 VPN；代理内核可内嵌节点 | 移动端单独开启也会与代理软件争抢 VPN 位 | 手机与代理同开需走内嵌出站方案 |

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
