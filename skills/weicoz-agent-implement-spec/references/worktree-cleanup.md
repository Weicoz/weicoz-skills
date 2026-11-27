### 合入后的工作树与 Orca worker 清理

用户已给出持续授权（2026-10-22）：本次派单创建的本机 worktree 与 Orca 托管 worker／worktree，在成果合入并验收后由编排方**自动清理**，不再逐次询问。授权只覆盖下列安全条件全部满足的对象；任一条件不满足即保留，并在汇报中列出原因，需要删除时再单独问用户。

**安全条件**

1. **归属**：只清理本次派单创建的对象——本机 worktree 按本次票名前缀识别，Orca worker／worktree 按本次 `run_id` / `dispatch_id` 识别。同仓库其他会话或无关工作树一律不碰，即使它们已合入。
2. **无存活进程**：没有实现、审查、测试会话仍在使用该目录；Orca 派单时 `orca orchestration worker-show --dispatch <id> --json` 确认已 settled。
3. **工作区干净**：没有未提交或未跟踪的改动。有改动时保留并汇报，不用 `--force` 丢弃；只有用户明确说“半成品不要了”时才强制清理。
4. **成果已持久化**：提交已合入目标分支（本地合入即可，不要求已推送）；票据证据与汇报输出已保存（需要在票据里引用的产物先复制到持久目录）。

**时机**：每张票合入目标分支并通过编排方验收后立即清理该票资源；整份规格终验后再清理 integration 与审查用 worktree。不等空间不足才清理。

**做法**

- Orca 派单：先核对 `worker-read` 输出并导出需要保留的产物，再运行 `orca orchestration worker-release --dispatch <id> --json`；若该票创建了独立 Orca worktree 且不再续用，确认干净并已合入后运行 `orca worktree rm --worktree <selector> --json`。
- 本机 worktree：`bash "$skill/scripts/cleanup-merged.sh" --repo <仓库> --into <目标分支> --prefix <本次票名前缀> [--dry-run]`。只移除前缀匹配、干净、已合入且无 codex 占用的 worktree，分支保留。
- 汇报释放量用实际可用空间差（`df`），不用 `du`：pnpm 在 APFS 上克隆依赖，`du` 会把共享块按每个 worktree 重复计数。

删除后：本地分支与已合入提交不受影响；worktree 内的依赖与构建缓存需要时重新安装；原会话无法在该目录续跑。
