#!/usr/bin/env python3
"""weicoz-epic-seven 统一 CLI 总入口。

支持 capture / analyze / eval / mod / audit / regear-report / regear-plan / equip / advent /
expedition / recover / faults / delegate / inspect / fact-check / lock / craft / apply-mod /
daily-audit / shop-audit / blessing-assign / clean-bag / clean-vault / find-bag / select-batch /
batch-enhance / reforge / vault-move / sync-aes / driver-status。
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
from typing import Any, Callable, Sequence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from adb_cleaner import (
    DEFAULT_CLEAN_EPIC_SPD,
    DEFAULT_CLEAN_FLAT_RIGHT,
    DEFAULT_CLEAN_HEROIC_SPD,
    DEFAULT_CLEAN_MAX_SCORE,
    DEFAULT_CLEAN_SKIP_OTHERWORLD,
    run_clean_bag,
    run_clean_vault,
)
from advent_runner import register_subparser as register_advent_subparser
from advent_runner import run_advent_cli
from bag_finder import run_find_bag
from batch_enhancer import run_batch_enhance
from batch_selector import run_select_batch
from blessing_runner import register_blessing_runner_subparser, run_blessing_runner_cli
from capture_pktmon import (
    DEFAULT_BOOT_WAIT_S,
    DEFAULT_LOBBY_WAIT_S,
    DEFAULT_MANUAL_WAIT_S,
    run_capture,
)
from craft_runner import register_craft_subparser, run_craft_cli
from daily_audit import register_daily_audit_subparser, run_daily_audit_cli
from delegate_runner import register_subparser as register_delegate_subparser
from delegate_runner import run_cli as run_delegate_cli
from dispose_runner import register_dispose_subparser, run_dispose_cli
from e7_recovery import register_subparser as register_recover_subparser
from e7_recovery import run_cli as run_recover_cli
from equip_runner import run_equip_cli
from expedition_runner import register_subparser as register_expedition_subparser
from expedition_runner import run_cli as run_expedition_cli
from fact_checker import register_subparser as register_fact_check_subparser
from fact_checker import run_cli as run_fact_check_cli
from fault_tracker import configure_utf8_stdio, record_fault, sanitize_text
from fault_tracker import register_subparser as register_faults_subparser
from fault_tracker import run_cli as run_faults_cli
from gear_eval import run_analyze, run_audit, run_eval, run_mod
from lock_runner import register_lock_subparser, run_lock_cli
from mod_runner import register_mod_runner_subparser, run_apply_mod_cli
from reforge_runner import DEFAULT_MIN_ESSENCE_RESERVE, DEFAULT_MIN_REFORGED_ES, DEFAULT_MIN_REFORGED_SPD, run_reforge
from regear_pipeline import run_regear_plan_cli
from regear_report import DEFAULT_PURE_BAG_MAX_GS, run_regear_report
from screen_inspector import register_subparser as register_inspect_subparser
from screen_inspector import run_cli as run_inspect_cli
from shop_auditor import register_shop_auditor_subparser, run_shop_auditor_cli
from unified_driver import run_driver_status, run_sync_aes
from vault_mover import MAX_VAULT_MOVE_BATCH, run_vault_move


ENV_DISABLE_AUTO_FAULT_LOG: str = "E7_DISABLE_AUTO_FAULT_LOG"
_OFFLINE_ONLY_CMDS: frozenset[str] = frozenset({
    "analyze",
    "eval",
    "audit",
    "mod",
    "regear-report",
    "fact-check",
    "faults",
    "driver-status",
})
_BRACKET_ERR_CODE_RE = re.compile(r"\[([A-Z][A-Z0-9_]{2,})\]")


class _StderrTee(io.TextIOBase):
    """透明镜像 stderr：保持实时输出不失真，同时捕获报错文本供故障自动落单解析。"""

    def __init__(self, target: Any) -> None:
        self._target = target
        self._buf = io.StringIO()

    def write(self, s: str) -> int:
        self._buf.write(s)
        return self._target.write(s)

    def flush(self) -> None:
        self._target.flush()

    def isatty(self) -> bool:
        return bool(getattr(self._target, "isatty", lambda: False)())

    def getvalue(self) -> str:
        return self._buf.getvalue()


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _should_auto_record_fault(args: argparse.Namespace) -> bool:
    """判定是否触发全局故障自动落单：仅对非 faults、非纯 --dry-run 的实机执行命令启用。"""
    if _is_truthy_env(ENV_DISABLE_AUTO_FAULT_LOG):
        return False
    if bool(getattr(args, "no_fault_log", False)):
        return False
    cmd = str(getattr(args, "cmd", "") or "").strip()
    if not cmd or cmd in _OFFLINE_ONLY_CMDS:
        return False
    if bool(getattr(args, "dry_run", False)):
        return False
    if cmd == "capture":
        return not bool(getattr(args, "list_nics", False))
    has_exec_flag = hasattr(args, "execute") or hasattr(args, "apply")
    if has_exec_flag:
        return bool(getattr(args, "execute", False)) or bool(getattr(args, "apply", False))
    return True


def _extract_fault_fields_from_exc(exc: BaseException) -> tuple[str, str, str, str, str]:
    details = getattr(exc, "details", None)
    details_dict = details if isinstance(details, dict) else {}
    code = str(getattr(exc, "code", "") or "").strip()
    if not code:
        m = _BRACKET_ERR_CODE_RE.search(str(exc))
        code = m.group(1) if m else type(exc).__name__.upper()
    message = str(exc) or type(exc).__name__
    page_state = str(details_dict.get("page_state") or details_dict.get("state") or "")
    snapshot_path = str(details_dict.get("snapshot_path") or details_dict.get("path") or "")
    ocr_snippet = str(details_dict.get("ocr_snippet") or details_dict.get("raw_text") or "")
    return code, message, page_state, snapshot_path, ocr_snippet


def _extract_fault_fields_from_stderr(stderr_text: str, rc: int) -> tuple[str, str]:
    lines = [ln.strip() for ln in str(stderr_text or "").splitlines() if ln.strip()]
    msg = lines[-1] if lines else f"子命令实机执行失败（exit={rc}）"
    m = _BRACKET_ERR_CODE_RE.search(stderr_text or "")
    code = m.group(1) if m else f"CLI_EXIT_{abs(int(rc))}"
    return code, msg


def _record_cli_fault_safe(
    *,
    subcmd: str,
    error_code: str,
    message: str,
    argv: Sequence[str],
    page_state: str = "",
    snapshot_path: str = "",
    ocr_snippet: str = "",
) -> None:
    """隔离调用 fault_tracker.record_fault，绝不抛出二次异常掩盖原始报错。"""
    try:
        repro = sanitize_text(" ".join(["e7_cli.py", *(str(x) for x in argv)]))
        record_fault(
            script=f"e7_cli:{subcmd}",
            error_code=error_code,
            message=message,
            page_state=page_state,
            ocr_snippet=ocr_snippet,
            repro_cmd=repro,
            snapshot_path=snapshot_path,
            severity="P1",
        )
    except Exception:
        return None


class _TrackExplicit(argparse.Action):
    def __call__(self, parser, ns, values, option_string=None):
        setattr(ns, self.dest, self.const if self.nargs == 0 else values)
        setattr(ns, "_explicit_clean_args", set(getattr(ns, "_explicit_clean_args", set())) | {self.dest})


def _add_clean_args(p: argparse.ArgumentParser, with_already: bool = False) -> None:
    for f in ("--adb", "--serial", "--out-dir", "--rules", "--confirm-xy"):
        p.add_argument(f, default="")
    p.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="mid_late")
    p.add_argument("--max-score", type=int, default=DEFAULT_CLEAN_MAX_SCORE, choices=[22, 24, 26, 28, 30, 32], action=_TrackExplicit)
    p.add_argument("--heroic-spd", type=int, default=DEFAULT_CLEAN_HEROIC_SPD, choices=[2, 3, 4], action=_TrackExplicit)
    p.add_argument("--epic-spd", type=int, default=DEFAULT_CLEAN_EPIC_SPD, choices=[2, 3, 4, 5], action=_TrackExplicit)
    p.add_argument("--flat-right", dest="flat_right", nargs=0, const=True, action=_TrackExplicit)
    p.add_argument("--no-flat-right", dest="flat_right", nargs=0, const=False, action=_TrackExplicit)
    p.add_argument(
        "--no-skip-otherworld",
        dest="skip_otherworld",
        nargs=0,
        const=False,
        default=DEFAULT_CLEAN_SKIP_OTHERWORLD,
        action=_TrackExplicit,
    )
    p.set_defaults(flat_right=DEFAULT_CLEAN_FLAT_RIGHT, _explicit_clean_args=set())
    if with_already:
        p.add_argument("--already-in-arrange", action="store_true")
    p.add_argument("--action", choices=["extract", "sell"], default="extract")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--execute", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="《第七史诗》统一运维、配装分析与安全清包 CLI")
    p.add_argument(
        "--no-fault-log",
        dest="no_fault_log",
        action="store_true",
        default=False,
        help="禁用实机异常自动落单（也可设 E7_DISABLE_AUTO_FAULT_LOG=1）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("capture", help="Windows pktmon 抓包导出全量 JSON")
    pc.add_argument("--list-nics", action="store_true")
    pc.add_argument("--relaunch-adb", action="store_true")
    for f in ("--comp-id", "--pcap", "--out", "--fribbels-dir", "--api-url", "--adb", "--serial", "--package"):
        pc.add_argument(f, default="")
    for f, d in (
        ("--boot-wait", DEFAULT_BOOT_WAIT_S),
        ("--lobby-wait", DEFAULT_LOBBY_WAIT_S),
        ("--manual-wait", DEFAULT_MANUAL_WAIT_S),
    ):
        pc.add_argument(f, type=int, default=d)
    pc.add_argument("--min-heroes", type=int, default=1, help="最小英雄数完整性门禁（默认 1，全量导出推荐 100）")
    pc.add_argument("--expect-lv90-ids", default="", help="期望已重铸为 Lv90 的装备 ID 列表（逗号分隔或文件/JSON 路径）")

    pa = sub.add_parser("analyze", help="全简体中文账号体检与重铸清单")
    pa.add_argument("--json", default="")
    pa.add_argument("--fribbels-dir", default="")
    pa.add_argument("--top", type=int, default=15)

    pe = sub.add_parser("eval", help="+0~+15 双轨强化止损与 K1–K8 跨界评估")
    pe.add_argument("--json", default="")
    pe.add_argument("--single", default="")
    pe.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="mid_late")

    pu = sub.add_parser("audit", help="背包未穿戴旧 +15 与 +0 好胚结构审计")
    pu.add_argument("--json", default="")
    pu.add_argument("--fribbels-dir", default="")

    pm = sub.add_parser("mod", help="属性变换石潜能分析与 Top 极品清单")
    pm.add_argument("--json", default="")
    pm.add_argument("--single", default="")
    pm.add_argument("--fribbels-dir", default="")
    pm.add_argument("--top", type=int, default=15)
    pm.add_argument("--min-enhance", type=int, default=15)

    prr = sub.add_parser("regear-report", help="配装 15 项确定性机械硬门禁预审与交互式 HTML 审核报告生成")
    prr.add_argument("--base", default="", help="改前基准 Fribbels JSON 路径（留空读 E7_EXPORT_JSON）")
    prr.add_argument("--plan", default="", help="改后目标配装方案 Fribbels JSON 路径")
    prr.add_argument("--raw", default="", help="可选未过滤原始导出 JSON（用于保管箱 0 取出与 3★/4★ 已穿装保护校验）")
    prr.add_argument("--rationales", default="", help="可选角色配装思路/波次/取舍/变换石提案 JSON")
    prr.add_argument("--pve-protected", default="", help="可选 PvE 保护角色列表（逗号分隔或 JSON 路径）")
    prr.add_argument("--protected-heroes", default="", help="可选护盾保护角色列表（0 借用，逗号分隔或 JSON 路径）")
    prr.add_argument("--protected-item-ids", default="", help="可选受保护装备 ID 列表（0 借用，逗号分隔或 JSON 路径）")
    prr.add_argument("--pure-bag-heroes", default="", help="可选纯背包隔离角色列表（0 原已穿戴且 GS<=上限）")
    prr.add_argument("--pure-bag-max-gs", type=float, default=DEFAULT_PURE_BAG_MAX_GS, help="纯背包角色单件 GS 上限（默认 68）")
    prr.add_argument("--pure-mule-heroes", default="", help="可选显式纯仓管挂件白名单（仅白名单角色豁免 Check #15 散件检查，逗号分隔或 JSON 路径）")
    prr.add_argument("--allow-222", action="store_true", help="显式允许三套 2 件套（2+2+2）作为合法实战套装")
    prr.add_argument("--require-4-plus-2", action="store_true", help="Check #15 强制要求完整 4+2 套装（而非仅 1 套 4 件套）")
    prr.add_argument("--constellations-json", default="", help="可选 5 系星座考验配队 JSON（校验属性/6件/克制暴击）")
    prr.add_argument("--herodata", default="", help="可选 Fribbels herodata.json 路径（用于 5 系属性与祝福槽星座/属性/职业硬校验）")
    prr.add_argument("--blessing-json", default="", help="可选 6 座 30 槽星座祝福 JSON（校验满编/星座+属性+职业硬约束/0冲突/倍率加权 ES 0 偏差）")
    prr.add_argument("--exempt-heroes", default="", help="可选低级装/Lv85 豁免名单（如 'Harsetti:Boots' 或 JSON 路径）")
    prr.add_argument("--out-html", default="", help="输出自包含交互式 HTML 审核报告路径")
    prr.add_argument("--out-audit-json", default="", help="输出 15 项确定性预审结构化 JSON 路径")
    prr.add_argument("--title", default="", help="可选审核报告标题")
    prr.add_argument("--fribbels-dir", default="", help="可选 Fribbels 安装目录（用于自动简体中文译名）")
    prr.add_argument("--strict-exit", action="store_true", help="存在 P0/P1 时返回非零退出码（1）")
    prr.add_argument("--json-out", action="store_true")

    prp = sub.add_parser("regear-plan", help="声明式策略 JSON 驱动的多波次配装编排与 15 项机械自检（默认 --dry-run）")
    prp.add_argument("--policy", default="", help="声明式配装策略 JSON 路径（参考 references/regear-policy-template.json）")
    prp.add_argument("--base", default="", help="改前基准 Fribbels JSON 路径（留空读 E7_EXPORT_JSON）")
    prp.add_argument("--raw", default="", help="可选未过滤原始导出 JSON（用于 0 保管箱与 3★/4★ 保护）")
    prp.add_argument("--herodata", default="", help="可选 Fribbels herodata.json 路径")
    prp.add_argument("--fribbels-dir", default="", help="可选 Fribbels 安装目录")
    prp.add_argument("--out-plan", default="", help="输出目标配装方案 JSON 路径（严禁指向 autosave.json）")
    prp.add_argument("--out-audit-json", default="", help="输出 15 项机械自检 JSON 路径")
    prp.add_argument("--out-html", default="", help="输出交互式 HTML 审核报告路径")
    prp.add_argument("--dry-run", action="store_true")
    prp.add_argument("--execute", action="store_true")
    prp.add_argument("--strict-exit", action="store_true", help="执行模式下自检存在 P0/P1 返回非零退出码（1）")
    prp.add_argument("--json-out", action="store_true")

    peq = sub.add_parser("equip", help="高性能实机全自动换装状态机（nemu_ipc+持久adb+极速OCR+三重门禁，默认 --dry-run）")
    peq.add_argument("--base", default="", help="改前基准 Fribbels JSON 路径（留空读 E7_EXPORT_JSON）")
    peq.add_argument("--plan", default="", help="改后目标配装方案 Fribbels JSON 路径")
    peq.add_argument("--raw-export", dest="raw_export", default="", help="可选未过滤原始导出 JSON（反算最小副属性集与星级）")
    peq.add_argument("--raw", default="", help="--raw-export 别名")
    peq.add_argument("--summary", default="", help="可选配装汇总 JSON（按 optimized_heroes/blessing 波次顺序驱动）")
    peq.add_argument("--herodata", default="", help="可选 Fribbels herodata.json 路径（解析属性/职业筛选）")
    peq.add_argument("--locale-zh", default="", help="可选官方简体中文英雄译名表 JSON 路径")
    peq.add_argument("--fribbels-dir", default="", help="可选 Fribbels 安装目录（自动探测 herodata 与简体中文译名）")
    peq.add_argument("--waves", default="", help="可选波次过滤（如 'Wave1-T0,Wave2-T1' 或 '1,2'）")
    peq.add_argument("--only", default="", help="可选仅执行指定英雄（逗号分隔，支持英文或简中名）")
    peq.add_argument("--checkpoint", default="", help="断点续跑 checkpoint JSON 路径（兼容 v31 与 v1.5 格式）")
    peq.add_argument(
        "--allow-paid-gold",
        action="store_true",
        default=False,
        help="显式允许消耗金币换装（默认 False，严格 OCR+像素双锁 0 金币硬锁）",
    )
    peq.add_argument("--nemu-folder", default="", help="可选 MuMu 12/15 安装目录（留空自动探测或读 E7_NEMU_FOLDER）")
    peq.add_argument("--nemu-instance-id", default="", help="可选 MuMu 实例号（默认 0 或读 E7_NEMU_INSTANCE_ID）")
    for f in ("--adb", "--serial", "--out-dir", "--audit-log", "--wave-label"):
        peq.add_argument(f, default="")
    peq.add_argument("--dry-run", action="store_true")
    peq.add_argument("--execute", action="store_true")
    peq.add_argument("--json-out", action="store_true")

    _add_clean_args(sub.add_parser("clean-bag", help="纯 ADB 安全清理装备背包"), with_already=True)
    _add_clean_args(sub.add_parser("clean-vault", help="纯 ADB 安全清理装备保管箱"))

    pfb = sub.add_parser("find-bag", help="背包内置筛选 + 详细视图一帧全览导航")
    pfb.add_argument("--set", dest="set_name", default="")
    pfb.add_argument("--main", dest="main_stat", default="")
    pfb.add_argument("--sub", dest="substat", default="")
    pfb.add_argument("--view", choices=["detail", "score", "basic"], default="detail")
    pfb.add_argument("--hide-equipped", action="store_true")
    pfb.add_argument("--hide-max", action="store_true")
    for f in ("--adb", "--serial", "--out-dir"):
        pfb.add_argument(f, default="")
    pfb.add_argument("--dry-run", action="store_true")
    pfb.add_argument("--execute", action="store_true")
    pfb.add_argument("--json-out", action="store_true")

    pbe = sub.add_parser("batch-enhance", help="原生「批量强化」确定性逐阶段状态机（5 重安全门禁）")
    pbe.add_argument("--registry", default="", help="入池装备元数据登记表 JSON 路径")
    pbe.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="mid_late")
    pbe.add_argument("--max-stage", type=int, choices=[3, 6, 9, 12, 15], default=15)
    pbe.add_argument("--stop-on-yellow", action="store_true", help="遇 ⚠️黄灯观望 自动停手（默认已开启，同传时优先于 --allow-yellow）")
    pbe.add_argument("--allow-yellow", action="store_true", help="显式放行 ⚠️黄灯观望 继续强化（默认黄灯自动停手）")
    for f in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--rules"):
        pbe.add_argument(f, default="")
    pbe.add_argument("--audit-log", default="", help="独立审计报告 JSON 输出路径（自动同步生成同名 .md 汇总）")
    pbe.add_argument("--wave-label", default="", help="可选波次归档标签（如 wave2-speed-lv88）")
    pbe.add_argument("--dry-run", action="store_true")
    pbe.add_argument("--execute", action="store_true")
    pbe.add_argument("--json-out", action="store_true")

    psb = sub.add_parser("select-batch", help="批量强化智能选装规划 + 五元组核验 + 生成 registry.json")
    psb.add_argument("--export", default="", help="Fribbels 导出 JSON 路径（留空读 E7_EXPORT_JSON）")
    psb.add_argument("--json", default="", help="--export 别名")
    psb.add_argument("--ids", default="", help="逗号分隔指定装备 ID 列表（与 --mode/--sets 并存）")
    psb.add_argument("--ids-file", dest="ids_file", default="", help="指定装备 ID 列表文件（JSON 或每行一 ID）")
    psb.add_argument("--location", choices=["bag", "vault", "all"], default="bag")
    psb.add_argument("--sets", default="", help="逗号分隔套装过滤（中英文均可）")
    psb.add_argument("--min-level", type=int, default=85)
    psb.add_argument("--max-enhance", type=int, default=14)
    psb.add_argument("--mode", choices=["godroll", "speedcheck", "semi", "all"], default="all")
    psb.add_argument("--limit", type=int, default=16)
    psb.add_argument("--include-yellow", action="store_true")
    psb.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="")
    psb.add_argument("--use-filter", dest="use_filter", action="store_true", help="启用跨部位/套装/副词条筛选直达")
    psb.add_argument(
        "--sort-by",
        dest="sort_by",
        choices=["obtained", "score"],
        default="obtained",
        help="选装页排序方式：obtained(获得) 或 score(装备分数)",
    )
    psb.add_argument("--out-registry", default="", help="输出 batch_enhancer 兼容登记表 JSON 路径")
    psb.add_argument("--enter-batch", action="store_true", help="--execute 选完后点击 批量强化(N) 并自动对齐 16 槽")
    for f in ("--adb", "--serial", "--nemu-folder", "--nemu-instance-id", "--out-dir", "--rules", "--audit-log", "--wave-label"):
        psb.add_argument(f, default="")
    psb.add_argument("--dry-run", action="store_true")
    psb.add_argument("--execute", action="store_true")
    psb.add_argument("--json-out", action="store_true")

    prf = sub.add_parser("reforge", help="钢铁工坊无损重铸 5 重门禁确定性状态机")
    prf.add_argument("--export", default="", help="Fribbels 导出 JSON 路径（自动生成高价值重铸计划）")
    prf.add_argument("--json", default="", help="--export 别名")
    prf.add_argument("--plan", default="", help="显式白名单重铸计划 JSON 路径")
    prf.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="")
    prf.add_argument("--min-es", type=float, default=DEFAULT_MIN_REFORGED_ES)
    prf.add_argument("--min-spd", type=int, default=DEFAULT_MIN_REFORGED_SPD)
    prf.add_argument("--min-reserve", type=int, default=DEFAULT_MIN_ESSENCE_RESERVE)
    prf.add_argument("--limit", type=int, default=20)
    for f in (
        "--adb", "--serial", "--nemu-folder", "--nemu-instance-id",
        "--out-dir", "--rules", "--audit-log", "--wave-label",
    ):
        prf.add_argument(f, default="")
    prf.add_argument("--dry-run", action="store_true")
    prf.add_argument("--execute", action="store_true")
    prf.add_argument("--json-out", action="store_true")

    pvm = sub.add_parser("vault-move", help="装备保管箱高优待强化批量取出规划与安全转移")
    pvm.add_argument("--export", default="", help="Fribbels 导出 JSON 路径（自动筛保管箱 storage=True）")
    pvm.add_argument("--json", default="", help="--export 别名")
    pvm.add_argument("--sets", default="", help="逗号分隔套装过滤（中英文均可）")
    pvm.add_argument("--min-level", type=int, default=85)
    pvm.add_argument("--max-enhance", type=int, default=14)
    pvm.add_argument("--mode", choices=["godroll", "speedcheck", "semi", "all"], default="all")
    pvm.add_argument("--limit", type=int, default=MAX_VAULT_MOVE_BATCH)
    pvm.add_argument("--include-yellow", action="store_true")
    pvm.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="")
    pvm.add_argument("--coords", default="", help="实机待点选坐标列表（如 '186,220;377,220'）")
    for f in ("--adb", "--serial", "--out-dir", "--rules", "--audit-log", "--wave-label"):
        pvm.add_argument(f, default="")
    pvm.add_argument("--dry-run", action="store_true")
    pvm.add_argument("--execute", action="store_true")
    pvm.add_argument("--json-out", action="store_true")

    psa = sub.add_parser("sync-aes", help="按 gear_rules.json 同步 AutoEpicSeven 自动整理参数")
    for f in ("--json", "--rules", "--aes-ctl", "--aes-api-url", "--aes-config"):
        psa.add_argument(f, default="")
    psa.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="")
    psa.add_argument("--dry-run", action="store_true")
    psa.add_argument("--apply", action="store_true")
    psa.add_argument("--json-out", action="store_true")

    register_advent_subparser(sub)
    register_expedition_subparser(sub)
    register_recover_subparser(sub)
    register_faults_subparser(sub)
    register_delegate_subparser(sub)
    register_inspect_subparser(sub)
    register_fact_check_subparser(sub)
    register_lock_subparser(sub)
    register_dispose_subparser(sub)
    register_craft_subparser(sub)
    register_mod_runner_subparser(sub)
    register_daily_audit_subparser(sub)
    register_shop_auditor_subparser(sub)
    register_blessing_runner_subparser(sub)

    pds = sub.add_parser("driver-status", help="脱敏探测统一驱动就绪状态")
    pds.add_argument("--rules", default="")
    pds.add_argument("--probe-live", action="store_true")
    pds.add_argument("--json-out", action="store_true")

    for sp in sub.choices.values():
        if "--no-fault-log" not in sp._option_string_actions:
            sp.add_argument(
                "--no-fault-log",
                dest="no_fault_log",
                action="store_true",
                default=argparse.SUPPRESS,
                help="禁用实机异常自动落单",
            )
    return p


def _build_dispatch(a: argparse.Namespace) -> dict[str, Callable[[], int]]:
    return {
        "capture": lambda: run_capture(a),
        "analyze": lambda: run_analyze(a.json, a.fribbels_dir, a.top),
        "eval": lambda: run_eval(a.json, a.single, a.stage),
        "audit": lambda: run_audit(a.json, a.fribbels_dir),
        "mod": lambda: run_mod(a.json, a.single, a.fribbels_dir, a.top, a.min_enhance),
        "regear-report": lambda: run_regear_report(a),
        "regear-plan": lambda: run_regear_plan_cli(a),
        "equip": lambda: run_equip_cli(a),
        "advent": lambda: run_advent_cli(a),
        "expedition": lambda: run_expedition_cli(a),
        "recover": lambda: run_recover_cli(a),
        "faults": lambda: run_faults_cli(a),
        "delegate": lambda: run_delegate_cli(a),
        "inspect": lambda: run_inspect_cli(a),
        "fact-check": lambda: run_fact_check_cli(a),
        "lock": lambda: run_lock_cli(a),
        "dispose": lambda: run_dispose_cli(a),
        "craft": lambda: run_craft_cli(a),
        "apply-mod": lambda: run_apply_mod_cli(a),
        "daily-audit": lambda: run_daily_audit_cli(a),
        "shop-audit": lambda: run_shop_auditor_cli(a),
        "blessing-assign": lambda: run_blessing_runner_cli(a),
        "clean-bag": lambda: run_clean_bag(a),
        "clean-vault": lambda: run_clean_vault(a),
        "find-bag": lambda: run_find_bag(a),
        "select-batch": lambda: run_select_batch(a),
        "batch-enhance": lambda: run_batch_enhance(a),
        "reforge": lambda: run_reforge(a),
        "vault-move": lambda: run_vault_move(a),
        "sync-aes": lambda: run_sync_aes(a),
        "driver-status": lambda: run_driver_status(a),
    }


def main(argv: Sequence[str] | None = None) -> int:
    configure_utf8_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    a = build_parser().parse_args(raw_argv)
    dispatch = _build_dispatch(a)
    handler = dispatch.get(a.cmd)
    if handler is None:
        return 1

    should_record = _should_auto_record_fault(a)
    if not should_record:
        return int(handler())

    orig_stderr = sys.stderr
    tee = _StderrTee(orig_stderr)
    sys.stderr = tee
    try:
        rc = int(handler())
    except Exception as exc:
        sys.stderr = orig_stderr
        code, msg, page_state, snap_path, ocr_snip = _extract_fault_fields_from_exc(exc)
        _record_cli_fault_safe(
            subcmd=str(a.cmd),
            error_code=code,
            message=msg,
            argv=raw_argv,
            page_state=page_state,
            snapshot_path=snap_path,
            ocr_snippet=ocr_snip,
        )
        print(f"错误：{exc}", file=orig_stderr)
        return 2
    finally:
        sys.stderr = orig_stderr

    if rc != 0:
        code, msg = _extract_fault_fields_from_stderr(tee.getvalue(), rc)
        _record_cli_fault_safe(
            subcmd=str(a.cmd),
            error_code=code,
            message=msg,
            argv=raw_argv,
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
