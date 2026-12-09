# weicoz-pstack-sync

无克隆、可增量升级的 `pstack-claude` 同步工具，面向 `skills-manager-cli` + `weicoz-skill-tiers` 组合环境。

## 设计目标

1. **零仓库克隆**：通过单次 `gh api repos/<repo>/git/trees/<sha>?recursive=1` 读取每个 skill 目录的 `tree SHA` 与 `agents/*.md` 的 `blob SHA`，只安装或更新发生变化的条目。
2. **原件零改动**：所有上游 skill 保持原文存于 `skills-manager` 库目录，冲突隔离与护栏全部通过 `weicoz-skill-tiers` 的 L2/L3 桩与 `stub_preamble` 外挂，兼容上游持续升级。
3. **冲突保护**：
   - 默认跳过 `tdd`（保留现有常驻 TDD skill）并将 `teach` 重命名为 `pstack-teach`（避免覆盖同名教学 skill）。
   - 上游新增 skill 若与非 pstack 已装 skill、L1 或其他 Hub 重名，立刻阻断并报告。
   - 默认仅将 3 个低风险单兵工具放入 L2（`blast-radius`、`statechart`、`deslop`），其余全部归入 `weicoz-hub-pstack`（L3 手动调用并强制前置 `stub_preamble`）。
4. **安全幂等**：默认 dry-run；`--apply` 写入 `manifest.json` 前自动备份并跑 `skill_tiers.py plan`，失败即刻回滚；所有步骤成功后原子写回状态文件 `pstack-sync.json`。

## 本机配置

将 [references/config.example.json](references/config.example.json) 复制为 `~/.agents/skill-tiers/pstack-sync.config.json`（或通过 `PSTACK_SYNC_CONFIG` 指定路径），按需填写本机 `skills-manager-cli` 预设列表、跳过项、重命名映射与 L2 清单：

```bash
mkdir -p ~/.agents/skill-tiers
cp references/config.example.json ~/.agents/skill-tiers/pstack-sync.config.json
```

个人预设名、私有护栏文本均留在本机数据目录，不提交至公开仓库。

## 单元测试

```bash
python3 -m unittest discover -s skills/weicoz-pstack-sync/scripts -p 'test_*.py' -v
```
