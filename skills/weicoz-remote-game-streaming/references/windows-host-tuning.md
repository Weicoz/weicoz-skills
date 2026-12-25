# Windows 串流服务端调优与只读取证（PS5.1 兼容）

覆盖串流服务端（Windows PC）的 **Process Lasso SmartTrim 硬缺页修复**、**动作类 / UE 游戏 6GB 显存与 60fps 红线**，以及 **5 分钟只读分层取证脚本**。所有 PowerShell 片段均按 **Windows PowerShell 5.1 兼容**编写。

---

## 1. Process Lasso SmartTrim 导致游戏疯狂硬缺页

### 1.1 典型特征与只读取证

- **特征**：游戏进程 `PrivateMemorySize`（Private Commit）很高，但 `WorkingSet` 被压得极低（例如约 `11.5 GB` vs `2.3 GB`）；`\Process(<GAME_NAME>)\Page Faults/sec` 高达约 `24,000/s`；`\Memory\Pages Input/sec` 达上千/s；16GB 物理内存宿主机内存负载长期卡在 ~`83%`。
- **根因**：`%LOCALAPPDATA%\ProcessLasso\config\prolasso.ini` 开启了 `SmartTrimIsEnabled=true`、`SmartTrimAutoMinimumRAMLoad=65`，且 `SmartTrimExclusions` 未排除 `<GAME_EXE>`，导致 ProcessGovernor 持续强制裁剪活跃游戏工作集并反复从页面文件换入。

只读取证命令（PS5.1 兼容）：

```powershell
$OutputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$gameName = "<GAME_NAME>"  # 不含 .exe，例如 MyActionGame-Win64-Shipping
Get-Process -Name $gameName -ErrorAction SilentlyContinue |
  Select-Object Name, Id,
    @{Name="WS_GB"; Expression={[math]::Round($_.WorkingSet64 / 1GB, 2)}},
    @{Name="PM_GB"; Expression={[math]::Round($_.PrivateMemorySize64 / 1GB, 2)}}

Get-Counter -Counter @(
  "\Process($gameName)\Page Faults/sec",
  "\Memory\Pages Input/sec",
  "\Memory\% Committed Bytes In Use"
) -SampleInterval 1 -MaxSamples 5

$iniPath = Join-Path $env:LOCALAPPDATA "ProcessLasso\config\prolasso.ini"
if (Test-Path $iniPath) {
  $bytes = [System.IO.File]::ReadAllBytes($iniPath)
  if ($bytes.Length -ge 2) {
    $bomHex = "{0:X2} {1:X2}" -f $bytes[0], $bytes[1]
  } else {
    $bomHex = "EMPTY"
  }
  Write-Host "prolasso.ini BOM: $bomHex (FF FE = UTF-16LE BOM)"
  $txt = [System.IO.File]::ReadAllText($iniPath, [System.Text.Encoding]::Unicode)
  $txt -split "`r?`n" | Where-Object { $_ -match "^SmartTrim" }
}
```

### 1.2 安全修复（无需重启游戏或系统）

ProcessGovernor 会自动热重载 `prolasso.ini`，无需关闭游戏或重启系统。

> [!WARNING]
> **UTF-16LE BOM 编码大坑**：`prolasso.ini` 是 **UTF-16LE 带 BOM（`FF FE`）** 编码。若用 UTF-8 的 `ReadAllText`/`WriteAllText` 或不指定编码的 `Set-Content`，会把 BOM 损坏为 UTF-8 替换字符 `EF BF BD`，导致 ProcessGovernor 解析失败或配置回退！必须先检测 BOM，严格使用 `[System.Text.Encoding]::Unicode`（.NET 中即 UTF-16LE + BOM）读写回写。

修复脚本（PS5.1 兼容，执行前请替换 `<GAME_EXE>`，并将生成的备份路径明确告知用户）：

```powershell
$OutputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$gameExe = "<GAME_EXE>"  # 含 .exe，例如 MyActionGame-Win64-Shipping.exe
$iniPath = Join-Path $env:LOCALAPPDATA "ProcessLasso\config\prolasso.ini"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupPath = "$iniPath.bak.$stamp"

# 1. 留可恢复备份（放原文件旁或独立备份目录，并向用户汇报路径）
Copy-Item -LiteralPath $iniPath -Destination $backupPath -Force
Write-Host "Backup saved: $backupPath"

# 2. 校验 BOM 并按 UTF-16LE 读取
$rawBytes = [System.IO.File]::ReadAllBytes($iniPath)
if ($rawBytes.Length -lt 2 -or $rawBytes[0] -ne 0xFF -or $rawBytes[1] -ne 0xFE) {
  throw "Unexpected encoding in $iniPath (expected UTF-16LE BOM FF FE)."
}
$content = [System.IO.File]::ReadAllText($iniPath, [System.Text.Encoding]::Unicode)
$lines = $content -split "`r?`n"

$hasEnabled = $false
$hasExcl = $false
$updated = New-Object System.Collections.Generic.List[string]

foreach ($line in $lines) {
  if ($line -match "^SmartTrimIsEnabled=") {
    $updated.Add("SmartTrimIsEnabled=false")
    $hasEnabled = $true
  } elseif ($line -match "^SmartTrimExclusions=(.*)$") {
    $cur = $Matches[1].Trim()
    $items = @()
    if ($cur -ne "") {
      $items = $cur -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" }
    }
    if ($items -notcontains $gameExe) {
      $items += $gameExe
    }
    $updated.Add("SmartTrimExclusions=" + ($items -join ","))
    $hasExcl = $true
  } else {
    $updated.Add($line)
  }
}

if (-not $hasEnabled) { $updated.Add("SmartTrimIsEnabled=false") }
if (-not $hasExcl) { $updated.Add("SmartTrimExclusions=$gameExe") }

# 3. 严格以 UTF-16LE BOM 写回
$newText = ($updated -join "`r`n")
[System.IO.File]::WriteAllText($iniPath, $newText, [System.Text.Encoding]::Unicode)

# 4. 读回验证 BOM 与 SmartTrim 行完整
$checkBytes = [System.IO.File]::ReadAllBytes($iniPath)
Write-Host ("Post-write BOM: {0:X2} {1:X2}" -f $checkBytes[0], $checkBytes[1])
$verifyTxt = [System.IO.File]::ReadAllText($iniPath, [System.Text.Encoding]::Unicode)
$verifyTxt -split "`r?`n" | Where-Object { $_ -match "^SmartTrim" }
```

### 1.3 生效验收

1. **校验配置已被 ProcessGovernor 热加载**：核对 `%LOCALAPPDATA%\ProcessLasso\logs\governor-status.json` 的 `loadCount` 递增、`lastLoadAttempt.ok = true`，且其中记录的 `sha256` 与磁盘上 `prolasso.ini` 的 `Get-FileHash -Algorithm SHA256` 完全一致。
2. **复测硬缺页指标**：再次采样 `Page Faults/sec` 与 `Pages Input/sec`。实测验收参考：硬缺页约 `24,500/s` → ~`1,271/s`（降幅约 **95%**）。
3. **向用户回报**：明确提供备份文件路径 `$backupPath` 与回滚命令（直接覆盖回 `$iniPath` 即可热恢复）。

```powershell
$iniPath = Join-Path $env:LOCALAPPDATA "ProcessLasso\config\prolasso.ini"
$statusPath = Join-Path $env:LOCALAPPDATA "ProcessLasso\logs\governor-status.json"
$diskHash = (Get-FileHash -LiteralPath $iniPath -Algorithm SHA256).Hash.ToLower()
Write-Host "Disk prolasso.ini SHA256: $diskHash"
if (Test-Path $statusPath) {
  Get-Content -LiteralPath $statusPath -Raw -Encoding UTF8
}
```

---

## 2. 动作类 / UE 游戏画质、6GB 显存与帧率红线

### 2.1 修改 `GameUserSettings.ini` 的前置纪律

1. **必须先退出游戏再备份与修改**：Unreal Engine 游戏退出时会将内存中的当前设置回写磁盘，运行期间直接编辑 `<GAME_SETTINGS_DIR>\GameUserSettings.ini` 会被覆盖。
2. **文件格式**：保持 **UTF-8 无 BOM** 与 **CRLF（`\r\n`）** 换行。
3. **双字段同步陷阱**：部分动作/UE 游戏同时存在 `gq.Ind.*` 与 `sg.*` 两套画质字段；若进游戏后发现菜单 UI 触发重置，需在游戏设置界面手动微调一次对应项，迫使游戏内写回同步两套字段。

### 2.2 中端 CPU + 6GB 显存 + 16GB 内存甜点配置参考

适用于在 6GB 显存宿主机上兼顾 1080p 60fps 流畅游玩与 Sunshine NVENC 稳定编码的参考基线：

```ini
[ScalabilityGroups]
sg.ResolutionQuality=85.000000
sg.ViewDistanceQuality=2
sg.AntiAliasingQuality=2
sg.ShadowQuality=2
sg.GlobalIlluminationQuality=2
sg.ReflectionQuality=1
sg.PostProcessQuality=2
sg.TextureQuality=2
sg.EffectsQuality=2
sg.FoliageQuality=2
sg.ShadingQuality=2

[/Script/Engine.GameUserSettings]
FrameRateLimit=60.000000
FrameRateLimit_InMenu=60.000000
```

- **超分建议**：游戏支持 DLSS 时开启 **DLSS 质量**档；注意 RTX 20 系显卡无原生 DLSS 帧生成（FG），不要强求帧生成，且串流端更看重稳定基础帧与低输入延迟。
- **深度驱动/DLSS K/L/M 模型微调**：按需委派 `weicoz-gaming-optimization`。

### 2.3 两条硬红线（禁止突破）

1. **严禁解锁无限帧**：始终保留 `FrameRateLimit=60.000000`（对齐 60fps 串流输出）。解锁无限帧会让 GPU 3D 队列长期 99%–100%，挤占 NVENC 上下文提交时间片，直接诱发 `NvEnc: frame ... encode wait timeout`。
2. **6GB 显存贴图锁中档（`sg.TextureQuality=2`）**：显存需为 Windows DWM、Sunshine DDX 捕获缓冲区与 NVENC 编码器保留余量。实战参考：6GB 卡显存被游戏推满至 ~`4.4 GB+` 时，NVENC 出现频繁超时与 30s+ 自检卡死；释放显存后自检恢复为 ~`1.04s` 零超时。

备份与 UTF-8 无 BOM（CRLF）写回示例（PS5.1 兼容）：

```powershell
$ini = "<GAME_SETTINGS_DIR>\GameUserSettings.ini"
$bak = "$ini.bak.$(Get-Date -Format 'yyyyMMdd-HHmmss')"
Copy-Item -LiteralPath $ini -Destination $bak -Force
Write-Host "Backup saved: $bak"

# 若以脚本写入，必须使用 UTF-8 无 BOM 编码器
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$text = [System.IO.File]::ReadAllText($ini, $utf8NoBom)
# ... 按需替换键值后保持 CRLF ...
$normalized = ($text -replace "`r?`n", "`r`n")
[System.IO.File]::WriteAllText($ini, $normalized, $utf8NoBom)
```

---

## 3. 5 分钟只读分层取证脚本（PS5.1 兼容）

将下面脚本保存为本地临时 `.ps1` 文件，以 `-File <abs_path>` 运行，一次性收集宿主机 GPU、进程显存、内存/硬缺页、物理网关与网卡错误增量。

> [!NOTE]
> **PowerShell 5.1 与 `nvidia-smi` 避坑备忘**：
> - 严禁在非交互脚本里调用 `nvidia-smi encodersessions`（无限循环监控，不会自行退出）。
> - PS5.1 不允许 `@{a=1} + @{b=2}` 直接拼接未赋值字面量，也不允许把 `if (...) { ... } else { ... }` 嵌进子表达式中；请拆成明确变量赋值。
> - 避免对含中文或复杂引号的脚本使用 `-EncodedCommand`（默认输出 CLIXML 污染解析）；统一写 `.ps1` 后 `-File` 执行。

```powershell
$OutputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8

Write-Host "=== 1. GPU Snapshot (5 samples, 1s) ==="
for ($i = 1; $i -le 5; $i++) {
  $line = & nvidia-smi --query-gpu=timestamp,utilization.gpu,utilization.encoder,utilization.decoder,memory.used,memory.total,power.draw,power.limit,temperature.gpu --format=csv,noheader
  Write-Host "[$i] $line"
  Start-Sleep -Seconds 1
}

Write-Host "`n=== 2. GPU Compute/Graphics Processes ==="
& nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv
& nvidia-smi pmon -c 1 -s um

Write-Host "`n=== 3. Top Memory Processes & Page Faults ==="
Get-Process | Sort-Object PrivateMemorySize64 -Descending | Select-Object -First 8 |
  Select-Object Name, Id,
    @{Name="WS_MB"; Expression={[math]::Round($_.WorkingSet64 / 1MB, 1)}},
    @{Name="PM_MB"; Expression={[math]::Round($_.PrivateMemorySize64 / 1MB, 1)}} |
  Format-Table -AutoSize

Get-Counter -Counter @("\Memory\Pages Input/sec", "\Memory\Page Faults/sec", "\Memory\Available MBytes") -SampleInterval 1 -MaxSamples 3

Write-Host "`n=== 4. Physical Gateway Ping & NIC Error/Discard Delta (3s) ==="
$gw = (Get-NetRoute -DestinationPrefix "0.0.0.0/0" | Sort-Object RouteMetric | Select-Object -First 1).NextHop
if ($gw) {
  Write-Host "Default gateway: $gw"
  & ping.exe -n 4 $gw
}

$nicBefore = Get-NetAdapterStatistics
Start-Sleep -Seconds 3
$nicAfter = Get-NetAdapterStatistics
foreach ($a in $nicAfter) {
  $b = $nicBefore | Where-Object { $_.Name -eq $a.Name } | Select-Object -First 1
  if ($b) {
    $dErr = ($a.ReceivedPacketErrors - $b.ReceivedPacketErrors) + ($a.OutboundPacketErrors - $b.OutboundPacketErrors)
    $dDisc = ($a.ReceivedDiscardedPackets - $b.ReceivedDiscardedPackets) + ($a.OutboundDiscardedPackets - $b.OutboundDiscardedPackets)
    Write-Host ("NIC={0} DeltaErrors={1} DeltaDiscards={2}" -f $a.Name, $dErr, $dDisc)
  }
}
```

判读要点：
- **GPU 占用大幅跳变（如 30%–80%）且功耗远低于 TDP**：通常是游戏在等 CPU、驱动调度或硬缺页 I/O，**不是显卡算力吃满**，先查硬缺页与进程调度。
- **物理网关 `ping` 正常且 `DeltaErrors/DeltaDiscards = 0`**：宿主机物理网卡层健康，继续向上查 Sunshine 日志或虚拟隧道层。
