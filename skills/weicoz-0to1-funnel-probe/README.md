# weicoz-0to1-funnel-probe

0→1 系列前 100 付费用户漏斗归因、`$5/天` 精准 Google Ads 录屏探针、测卡盗刷预警、商业化 UV 坐标系、上线后全链复盘回填与飞书快报 Skill（V1.2 / 套件 V4.5）。

## 核心能力

- **漏斗四环确定性诊断**：自动计算 `CTR`、核心激活率、付费墙触达率、付费墙转化率、整站付费率与退款率，并按 **200 欧美精准访客标尺** 区分“样本不足”与“需求/转化真问题”；
- **`$5/天` 精准广告探针护栏**：硬拦截新手烧钱 4 大坑（误开 PMax、探针日限过高、调价单次超 `+20%`、未排除低付费地区）；
- **低价测卡盗刷自动标红**：识别“0 核心功能使用却直接下单”或高频换卡订单，协助将拒付率控制在 `< 0.5%`；
- **飞书 Webhook 每日快报**：默认 dry-run 输出文本与 JSON 载荷，传入 `--send` 且配置 `WEICOZ_0TO1_FEISHU_WEBHOOK_URL` 时才发送。

## 文件结构

- `SKILL.md`：漏斗诊断、单变量改版与日报主流程。
- `references/ads-probe-and-triage.md`：输入 JSON Schema、`$5/天` Google Ads 探针 SOP、Clarity+Crisp 48h 排障法、测卡处理规范、商业化 UV 坐标系与跳出率红灯线、上游 27 条 6 类正则脱敏规则摘要及单条独立反馈文件自进化闭环。
- `scripts/funnel_probe.mjs`：零依赖 Node ESM 脚本（`diagnose` / `digest`）。
- `scripts/funnel_probe.test.mjs`：单元测试与 CLI 端到端测试。

## 环境变量

- `WEICOZ_0TO1_FEISHU_WEBHOOK_URL`：可选，仅在使用 `digest --send` 推送飞书自定义机器人群消息时需要（参见仓库根目录 `.env.example`）。

## 运行测试

```bash
node --test scripts/funnel_probe.test.mjs
```
