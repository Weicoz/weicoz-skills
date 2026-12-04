# 预审报告与强制原因输出规范

每次预审必须在输出目录生成 `preflight-report.json` 与 `preflight-report.md`，严禁只给「存在隐私风险」「请自查」等无证据、无定位的模糊结论。

## 一、`preflight-report.json` 必填 Schema

```json
{
  "run_meta": {
    "timestamp": "2026-12-04T18:30:00+08:00",
    "project_name": "example-app",
    "framework": "uni-app",
    "build_mode": "cloud | offline | native",
    "platforms": ["app_store", "yingyongbao"],
    "artifacts_scanned": {
      "source_dir": "<relative_or_env_path>",
      "ipa": "path/to/app.ipa or null",
      "apk": "path/to/app.apk or null",
      "official_privacy_report": "path/to/report.pdf or null"
    }
  },
  "tracks": [
    {
      "track_id": "track1_uniapp_static",
      "tools": ["uniapp-static-audit.py"],
      "work_status": "已完成 | 跳过 | 阻塞",
      "verify_status": "已验证 | 未验证 | 失败",
      "note": "原因或跳过说明"
    }
  ],
  "summary": {
    "verdict": "BLOCKED | NEEDS_REVIEW | READY",
    "blocker_count": 0,
    "likely_count": 0,
    "watch_count": 0,
    "unconfirmed_count": 0,
    "suppressed_false_positives": 0
  },
  "findings": [
    {
      "finding_id": "UNI-YYB-001",
      "platform": "yingyongbao | app_store | both",
      "guideline_ref": "工信部164号文 / 应用宝隐私规范 - 同意隐私政策前禁止采集设备信息",
      "status": "confirmed | unconfirmed",
      "severity": "blocker | likely | watch",
      "source_tracks": ["track1_uniapp_static", "track5_privacy_dynamic"],
      "title": "未启用原生 template 隐私弹窗，存在同意前 SDK 初始化风险",
      "location": "androidPrivacy.json:3",
      "reason": "当前 prompt 值为 custom，DCloud 云打包仅在 prompt=template 时原生阻塞底座及三方 SDK 提前采集；自定义 Vue 弹窗无法拦截冷启动前设备信息读取。",
      "evidence": {
        "snippet_or_field": "\"prompt\": \"custom\"",
        "screenshot": null,
        "stack_or_log": null,
        "repro_steps": [
          "查看项目根目录 androidPrivacy.json",
          "卸载重装云打包 APK，停留在首屏隐私弹窗不点击，用优测/camille 观察设备标识调用"
        ]
      },
      "skeptic_verified": true,
      "remediation": "在 manifest.json 勾选「使用原生隐私政策提示框」，将 androidPrivacy.json 的 prompt 改为 \"template\"，并重新云打包验证。",
      "manual_check_if_unconfirmed": null
    }
  ],
  "suppressed_fp_log": [
    {
      "tool": "greenlight",
      "raw_rule": "ATT / Google Ads regex (#30)",
      "location": "utils/sdk.js:18",
      "dismiss_reason": "源码实际为业务函数 loadSdk()，经查 manifest.json 与 .ipa 无任何广告/IDFA 框架。"
    }
  ]
}
```

## 二、判定与分级标准

- **`blocker`（必拒项）**：触碰明确硬红线（如缺 `androidPrivacy.json` `template`、缺 `PrivacyInfo.xcprivacy`、虚拟商品绕过 IAP、含微信登录缺苹果登录、冷启动崩溃、隐私协议 404、缺 ICP 备案），**清零前不得提审**。
- **`likely`（高概率驳回）**：权限文案过于空泛、缺少权限同步告知浮层、注销入口深藏或文案含测试占位词、iPad 布局错位。
- **`watch`（人工复核/易误伤）**：WebView 占比高易触 4.2、动态下发配置、主观审美品控项。
- **`unconfirmed`（未确认项）**：因缺少包体、缺少真机、未跑官方动态隐私检测或属平台主观裁量（如 4.3 重复应用）而未能验证的条款；**必须写明确认方法**。

## 三、`preflight-report.md` 展示结构

1. **一句话总判定**：`BLOCKED / NEEDS_REVIEW / READY` + 各级计数。
2. **轨道执行与验证矩阵**：逐条列出 6 条轨道的工作状态、验证状态与未跑原因。
3. **阻断项（`blocker`）**：按「编号 + 平台 + 条款号 → 具体原因 → 硬证据（代码/包体/截图）→ 复现步骤 → 修改方案」逐项展开。
4. **高风险项（`likely`）与观察项（`watch`）**：同上结构。
5. **未确认项（`unconfirmed`）**：列出条款、缺少的证据与最小人工确认步骤。
6. **Skeptic 已过滤误报记录**：简列已排除的上游工具误报及依据，方便开发者追溯。
7. **提审备注草稿**（Reviewer Notes / 应用宝审核留言 / 历史拒审逐条回应）。
