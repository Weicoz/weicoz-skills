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
