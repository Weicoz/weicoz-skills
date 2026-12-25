# weicoz-remote-game-streaming

面向远程游戏串流（Moonlight + Sunshine + Windows 宿主机 + 代理 TUN + EasyTier/ZeroTier 叠加组网）的全链路排障与调优 Skill。

## 解决什么问题

远程串流卡顿、掉帧或黑屏断连时，瓶颈可能藏在宿主机内存/硬缺页、显存与游戏限帧、Sunshine NVENC 编码器/DXGI 捕获，或代理 TUN 与叠加组网路由中的任意一层。本 Skill 提供 **5 分钟只读分层取证树** 与 **6 类实战排障 SOP**，帮助 Agent 先准确定界再做最小可恢复修复。

## 目录结构

```text
skills/weicoz-remote-game-streaming/
├── SKILL.md                               # Agent 入口：硬红线、5 分钟只读分层取证树、6 类故障路由
├── README.md                              # 人类维护手册（本文件）
└── references/
    ├── windows-host-tuning.md             # Process Lasso SmartTrim 硬缺页（UTF-16LE BOM）、6GB 显存/UE 红线、PS5.1 取证脚本
    ├── sunshine-nvenc-recovery.md         # UDP 47998/48000 误判日志链、NVENC 挂死 5 步恢复 SOP、显示器与捕获雷区
    └── tun-overlay-network.md             # 动态公网 IP + 代理 TUN + EasyTier 5 大反直觉坑、永久防回退规则与串流基线
```

## 与相邻 Skill 的分工

| Skill | 职责边界 |
| :--- | :--- |
| `weicoz-remote-game-streaming` | Moonlight/Sunshine 端到端分层排障、宿主机硬缺页/显存/限帧、NVENC 恢复、显示捕获与动态 IP + TUN 协同防回退 |
| `weicoz-mesh-p2p-ops` | 底层 P2P 选型、Tailscale/DERP、广播风暴、单线程阻塞与四向对照验收 |
| `weicoz-gaming-optimization` | NVIDIA 驱动、DLSS K/L/M 模型覆盖与逐游戏画质/帧时间 A/B 测试 |
| `weicoz-claude-citadel-routing` | 代理订阅单主源规则维护、发布与实网分流验收 |

## 开源与安全口径

- 全部脚本与文档均不含任何私有公网 IP、内网 IP、真实用户名、个人绝对路径、机器名或凭据，示例地址统一使用占位符（`<HOME_WAN_CIDR>`、`<HOME_WAN_IP>`、`<MESH_HOST_IP>` 等）与 RFC 5737 保留示例网段（`203.0.113.0/24`、`198.51.100.10`）。
- 所有 Windows PowerShell 片段均显式按 **PowerShell 5.1 兼容**编写，避免语法报错或编码损坏。
- 涉及关闭游戏、触发显卡驱动重置或修改系统配置的操作，默认先只读取证并在获得用户确认、完成备份后执行。

## 本地校验

在仓库根目录执行：

```bash
bash scripts/validate-skills.sh
python3 scripts/skill-budget-lint.py skills --mode warn --compact
python3 -m unittest scripts/test_lints.py
```
