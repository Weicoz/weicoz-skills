# Tailscale 固定 IP、DERP 与移动端单 VPN 共存指南

## 1. EasyTier vs Tailscale（游戏串流场景选型口径）

| 维度 | Tailscale | EasyTier `2.6.4` | 选型结论 |
| :--- | :--- | :--- | :--- |
| **直连通信机制** | WireGuard 按需直连，无业务时 peer 进入 `idle` | 维护全网 OSPF、持续打洞与探活心跳 | Tailscale 空载常驻 CPU 明显更低 |
| **穿网能力** | 自动通过路由器 UPnP/NAT-PMP 映射端口 | 依赖配置列表中的 STUN 与参数调优 | 被控端在家用路由下 Tailscale 极易直连 |
| **突发流量稳定性** | WireGuard 批处理稳定，高码率串流抗突发强 | macOS 上 `2.6.4` 偶发高突发写满队列假死（`#2440`） | macOS 客户端串流主用 Tailscale，EasyTier 作多机全互联与兜底 |
| **移动端双开冲突** | 原生 App 独占系统 VPN；代理内核可内嵌节点 | 移动端单独开启也会与代理软件争抢 VPN 位 | 手机与代理同开需走内嵌出站方案 |

## 2. 配置 Tailscale 固定 IPv4

Tailscale 支持为每台已注册机器绑定永久静态内网 IP：

1. 登录 [Tailscale Admin Console](https://login.tailscale.com/admin/machines)。
2. 找到目标机器，点击右侧 `...` 操作菜单，选择 **Edit machine IPv4**。
3. 在 Tailscale 使用的 RFC 6598 CGNAT 地址空间内填入所需固定 IPv4，避开文档规定的保留子段（例如 MagicDNS 服务所使用的保留段），保存生效。
4. 只要不从控制台删除设备或清空节点密钥重新注册，该 IPv4 长期不变；同时可启用 MagicDNS 配合固定域名访问。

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
    # 可选；留空时首次启动可在核心日志获取一次性授权登录链接
    auth-key: "${TAILSCALE_AUTH_KEY}"
    accept-routes: true
    udp: true

rules:
  # 将尾网 CGNAT 网段直连指入内置 tailscale 节点，外网继续走原代理策略组
  - IP-CIDR,<TAILNET_CGNAT_CIDR>,Tailscale-Mesh,no-resolve
```

- 验证：保存前使用内置或本机同核心 `mihomo -t -f <config.yaml>` 确认配置测试通过。
- 注意事项：部分简化壳 App 的表单 UI 不支持渲染非标出站字段，需用“原始 YAML 导入/覆盖脚本”接入；此外蜂窝网络高码率串流下的实际帧抖动须实流验收，不凭本地校验替代。

### 方案 B：iOS（按客户端能力分支）

| 客户端 | 单 VPN 接入 Tailscale 方式 | 说明 |
| :--- | :--- | :--- |
| **Stash**（≥ 3.4.0） | 原生 `type: tailscale` 节点 | 直接写入配置或图形面板配置 `auth-key` / 交互登录与 `udp: true` |
| **Surge** | 原生 Tailscale 策略节点 | 通过策略组和规则将 Tailnet 网段转发至内嵌节点 |
| **Loon / Shadowrocket 等** | 原生无 `type: tailscale` 时，改用 **`type: wireguard`** | 经服务端（如自建 WireGuard 门户）接入同一私网网段，`allowed-ips` 放行内网网段并保留 `udp: true`、`mtu: 1380` |
