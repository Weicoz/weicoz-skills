# Sunshine NVENC 挂死恢复与显示捕获排障

覆盖 Moonlight 误报 UDP 47998/48000 的真实日志判别、**5 步 NVENC 挂死恢复 SOP**，以及 Sunshine 多虚拟屏与捕获配置雷区。

---

## 1. 「没有从主机接收到视频画面（检查 UDP 47998/48000）」≠ 防火墙

### 1.1 典型误判与正确首查动作

当客户端（Moonlight）可以正常拉取服务端应用列表、控制端口（TCP `47984` / `47989` / `48010`）连通、Windows 防火墙规则均为 Allow，但启动串流后黑屏并弹出「没有从主机接收到视频画面（检查 UDP 47998/48000）」时，**不要盲目折腾端口转发或重装客户端**——高概率是服务端 **Sunshine NVENC 编码线程已挂死**，根本没有视频帧发出。

### 1.2 Sunshine 日志恶化链

立即只读检查 `<SUNSHINE_DIR>\config\sunshine.log`（及滚动日志 `sunshine.log.1` / `.2`），常见完整恶化链如下：

1. `NvEnc: frame ... encode wait timeout`（显存顶满或未限帧导致编码提交超时）
2. 频繁销毁并重建编码器：`Creating encoder [hevc_nvenc]`
3. 会话退出卡死：`Fatal: Hang detected! Session failed to terminate in 10 seconds, the video thread did not return`
4. 后续每次建连均无法初始化硬编：`Encoder [nvenc] failed` / `Couldn't find any working encoder matching [nvenc]`

### 1.3 只读核验命令（PS5.1 兼容，防误读旧日志）

必须同步核对 `Sunshine` 进程启动时间（`StartTime`）与 `sunshine.log` 最后修改时间（`LastWriteTime`），防止误把历史日志当成当前会话状态：

```powershell
$OutputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$sunshineDir = "<SUNSHINE_DIR>"  # 例如 C:\Program Files\Sunshine
$logPath = Join-Path $sunshineDir "config\sunshine.log"

Write-Host "=== Service & Process State ==="
Get-Service -Name "SunshineService" -ErrorAction SilentlyContinue | Select-Object Name, Status, StartType
Get-Process -Name "Sunshine", "sunshinesvc" -ErrorAction SilentlyContinue | Select-Object Name, Id, StartTime

if (Test-Path $logPath) {
  $fi = Get-Item -LiteralPath $logPath
  Write-Host ("Log mtime: {0} | Size: {1} KB" -f $fi.LastWriteTime, [math]::Round($fi.Length / 1KB, 1))
  Write-Host "`n=== Key Encoder / Session Events (Last 40 matches) ==="
  Select-String -Path $logPath -Pattern "Found H\.264|Found HEVC|First video packet sent|encode wait timeout|Creating encoder|Fatal: Hang detected|Couldn't find any working encoder|DuplicateOutput|Running as SYSTEM" |
    Select-Object -Last 40 |
    ForEach-Object { "{0}: {1}" -f $_.LineNumber, $_.Line }
}
```

### 1.4 为什么单纯 `Restart-Service SunshineService` 常失效

- 处于挂死状态的旧 `Sunshine` 视频线程退出耗时常超过 20 秒，服务管理器超时后可能残留僵尸子进程；
- 更关键的是 NVENC / DXGI 驱动层上下文已卡死，不先释放高显存占用并重置显卡驱动，直接重启 Sunshine 仍会在探针阶段报 `Encoder [nvenc] failed`。

---

## 2. 已验证 NVENC 挂死恢复 SOP（5 步）

> [!CAUTION]
> **恢复过程两条硬红线**：
> 1. **严禁用 `libx264` 软编码替代掩盖 NVENC 故障**（软编码会吃满 CPU 并引入极高编码延迟）。
> 2. **最终服务状态红线**：操作结束后必须确认 `SunshineService` 以及宿主机伴随远控服务均为 `Running` 且启动类型为 `Automatic`，绝不能让串流或远控入口失联。

### 步骤 1：释放高显存占用

征得用户同意后关闭高显存占用游戏（或等待当前停玩窗口），用 `nvidia-smi` 确认显存占用回落至安全水位（6GB 卡建议回落至 `< 1.5 GB`）：

```powershell
& nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu,utilization.encoder --format=csv
```

### 步骤 2：在交互式桌面 Session 1 触发 `Win+Ctrl+Shift+B` 重置显卡驱动

在 Windows 上，`Win+Ctrl+Shift+B` 可无损快速重置 DWM 与显卡驱动上下文（屏幕短暂黑屏闪烁并发出一声提示音）。
**关键**：必须运行在当前登录用户的交互式桌面 **Session 1** 中；若通过非交互 SSH 执行，必须借助 `-LogonType Interactive` 计划任务投递到桌面会话。

PS5.1 兼容的 `user32.dll keybd_event` 触发脚本（保存为 `<TEMP_DIR>\reset_gpu_driver.ps1`）：

```powershell
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class KeySender {
    [DllImport("user32.dll", SetLastError=true)]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    public const uint KEYEVENTF_KEYUP = 0x0002;
    public static void SendWinCtrlShiftB() {
        byte VK_LWIN = 0x5B;
        byte VK_LCONTROL = 0x11;
        byte VK_LSHIFT = 0x10;
        byte VK_B = 0x42;
        keybd_event(VK_LWIN, 0, 0, UIntPtr.Zero);
        keybd_event(VK_LCONTROL, 0, 0, UIntPtr.Zero);
        keybd_event(VK_LSHIFT, 0, 0, UIntPtr.Zero);
        keybd_event(VK_B, 0, 0, UIntPtr.Zero);
        System.Threading.Thread.Sleep(100);
        keybd_event(VK_B, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
        keybd_event(VK_LSHIFT, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
        keybd_event(VK_LCONTROL, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
        keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
    }
}
"@
[KeySender]::SendWinCtrlShiftB()
```

经 SSH 在 Session 1 交互拉起并自动清理任务（PS5.1 兼容）：

```powershell
$taskName = "TempResetGpuDriver"
$scriptPath = "<TEMP_DIR>\reset_gpu_driver.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$scriptPath`""
$principal = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\$env:USERNAME" -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Start-Sleep -Seconds 2
Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
```

### 步骤 3：强制等待 ≥ 8 秒让显示器拓扑稳定

```powershell
Start-Sleep -Seconds 10
```

> [!IMPORTANT]
> 切勿在重置驱动后立刻启动 Sunshine 或探测 DXGI！驱动刚重置的 1–7 秒内显示器拓扑仍在重新枚举，立即探测极易撞上 `DuplicateOutput() test failed [0x80070057]`（`E_INVALIDARG`）。必须等待 **≥ 8 秒**（建议 10 秒）。

### 步骤 4：彻底停止残留进程并冷启动 `SunshineService`

```powershell
Stop-Service -Name "SunshineService" -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

$leftover = Get-Process -Name "Sunshine", "sunshinesvc" -ErrorAction SilentlyContinue
if ($leftover) {
  $leftover | Stop-Process -Force
  Start-Sleep -Seconds 2
}

Start-Service -Name "SunshineService"
Start-Sleep -Seconds 5

# 确认 SunshineService 与伴随远控服务均处于 Running / Automatic
Get-Service -Name "SunshineService" | Select-Object Name, Status, StartType
Get-Process -Name "Sunshine", "sunshinesvc" -ErrorAction SilentlyContinue | Select-Object Name, Id, StartTime
```

### 步骤 5：日志与实流验收

读取最新 `sunshine.log`（确认时间戳晚于新进程 `StartTime`）：

- 必须同时出现：
  - `Found H.264 encoder: h264_nvenc`
  - `Found HEVC encoder: hevc_nvenc`
- 编码器 probe 应在**秒级完成**（实战参考：从 30s+ 卡死恢复为约 `1.04s` 零超时）。
- **正常忽略项**：probe 阶段若日志中出现注明 `"Errors during this phase can be ignored"` 的 `yuv444` / `10bit` / `av1` 探测报错（如老卡不支持 AV1），属于正常能力试探，不必当故障处理。
- 客户端实连验收：Moonlight 发起串流后，日志出现 `First video packet sent`，客户端正常出画。

---

## 3. Sunshine 显示器与捕获配置雷区

### 3.1 多虚拟显示器驱动并存（模拟器 / 远程桌面虚拟屏）

当宿主机装有安卓模拟器或远程桌面虚拟显示器驱动时，DXGI 会列出多个同名 GPU 适配器与虚拟输出：

- 优先运行 `<SUNSHINE_DIR>\tools\dxgi-info.exe` 查看当前真实活跃输出（如 `\\.\DISPLAY1` 及其分辨率、刷新率与坐标），并结合 `sunshine.log` 中的捕获绑定记录综合判定；
- `ddprobe.exe` 静默输出信息有限，不要只凭它做结论。

```powershell
& "<SUNSHINE_DIR>\tools\dxgi-info.exe"
```

### 3.2 `sunshine.conf` 三个典型配置坑

修改 `<SUNSHINE_DIR>\config\sunshine.conf` 前必须先备份，且以 **ASCII** 写入（避免 UTF-8 BOM 污染配置首行）：

| 配置项 | 踩坑值与症状 | 推荐安全值 |
| :--- | :--- | :--- |
| `output_name` | 残留失效的 `{GUID}`，日志报「配置的显示器不存在，改用主显示器」并可能伴随多余的显示拓扑重配 | 置空：`output_name =`（除非确实需要固定多屏中的特定活跃输出并已用 `dxgi-info.exe` 核实） |
| `display_device_prep` | `display_device_prep = ensure_only_display` 在会话启动时强制切换显示拓扑，触发 DDX 重置与首帧超时 | `display_device_prep = disabled` |
| `capture` | 在服务模式（`Running as SYSTEM user (service mode)`）下配置 `capture = wgc` 会自动回退为 DDX capture | 服务模式保持默认/DDX 基线即可，勿反复折腾 WGC |

安全备份并修改 `sunshine.conf` 示例（PS5.1 兼容，ASCII 写入）：

```powershell
$conf = "<SUNSHINE_DIR>\config\sunshine.conf"
$bak = "$conf.bak.$(Get-Date -Format 'yyyyMMdd-HHmmss')"
Copy-Item -LiteralPath $conf -Destination $bak -Force
Write-Host "Backup saved: $bak"

$lines = Get-Content -LiteralPath $conf -Encoding ASCII
$out = foreach ($line in $lines) {
  if ($line -match "^\s*output_name\s*=") { "output_name =" }
  elseif ($line -match "^\s*display_device_prep\s*=") { "display_device_prep = disabled" }
  else { $line }
}
[System.IO.File]::WriteAllLines($conf, [string[]]$out, [System.Text.Encoding]::ASCII)
```

改完后按第 2 节方式冷重启 `SunshineService`，回读日志确认无拓扑切换报错且 `h264_nvenc` / `hevc_nvenc` 秒级就绪。
