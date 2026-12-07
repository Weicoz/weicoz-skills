#!/usr/bin/env python3
"""
weicoz-epic-seven 统一 CLI 总入口：
  - capture      Windows pktmon 兼容代理抓包导出最新全量英雄/装备 JSON（零 Npcap）
  - analyze      全简体中文账号体检（英雄池、套装、一速上限、闲置极品、优先重铸）
  - eval         +0/+3/+6/+9/+12 双轨强化止损、AccountProfile 自适应校准、属性变换石潜能与 K1–K8 跨界保底评估
  - mod          属性变换石（上级变换石）单件分析与全号 Top 待转换 +15 极品清单（联动 fribbels_optimize）
  - audit        背包未穿戴旧 +15（Lv90 重铸预估）、锁字段保护、UI 碰撞提醒与 +0 好胚结构审计
  - clean-bag    纯 ADB 调用官方「快速选择」安全清理装备背包（默认 --dry-run，红队 v2.2 基线，支持 --stage）
  - clean-vault  纯 ADB 调用官方「快速选择」安全清理装备保管箱（默认 --dry-run，强制 1280x720 与参数校验，支持 --stage）
  - sync-aes     按 gear_rules.json 与账号阶段同步 AutoEpicSeven 自动整理安全参数（默认 --dry-run）
  - driver-status 统一探测本机规则真源、AutoEpicSeven、Fribbels 与 ADB/Pillow 可用性（脱敏体检）
"""

import argparse
import os
import sys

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
from capture_pktmon import run_capture
from gear_eval import run_analyze, run_audit, run_eval, run_mod
from unified_driver import run_driver_status, run_sync_aes


class _TrackExplicitStore(argparse.Action):
    """记录用户显式传入的清包覆盖参数，未传时由 --stage 从 gear_rules.json 动态填充。"""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        explicit = set(getattr(namespace, "_explicit_clean_args", set()))
        explicit.add(self.dest)
        setattr(namespace, "_explicit_clean_args", explicit)


class _TrackExplicitConst(argparse.Action):
    def __init__(self, option_strings, dest, const, default=None, required=False, help=None):
        super().__init__(option_strings=option_strings, dest=dest, nargs=0, const=const, default=default, required=required, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, self.const)
        explicit = set(getattr(namespace, "_explicit_clean_args", set()))
        explicit.add(self.dest)
        setattr(namespace, "_explicit_clean_args", explicit)


def _add_clean_protection_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--stage",
        choices=["early", "mid_late", "endgame"],
        default="mid_late",
        help="从 gear_rules.json 读取对应账号阶段的安全默认清包参数（默认 mid_late；显式参数优先覆盖）",
    )
    parser.add_argument(
        "--rules",
        default="",
        help="可选覆盖 gear_rules.json 路径（或设 E7_GEAR_RULES_PATH）",
    )
    parser.add_argument(
        "--max-score",
        type=int,
        default=DEFAULT_CLEAN_MAX_SCORE,
        choices=[22, 24, 26, 28, 30, 32],
        action=_TrackExplicitStore,
        help="快速选择装备分数上限（原生偶数刻度，默认从 gear_rules.json 读取）",
    )
    parser.add_argument(
        "--heroic-spd",
        type=int,
        default=DEFAULT_CLEAN_HEROIC_SPD,
        choices=[2, 3, 4],
        action=_TrackExplicitStore,
        help="英雄紫装速度保护下限（默认从 gear_rules.json 读取）",
    )
    parser.add_argument(
        "--epic-spd",
        type=int,
        default=DEFAULT_CLEAN_EPIC_SPD,
        choices=[2, 3, 4, 5],
        action=_TrackExplicitStore,
        help="传说红装速度保护下限（默认从 gear_rules.json 读取）",
    )
    parser.add_argument(
        "--flat-right",
        dest="flat_right",
        const=True,
        action=_TrackExplicitConst,
        help="显式勾选必选右三件固定主属（默认关闭，防误删 4 速起赌胚）",
    )
    parser.add_argument(
        "--no-flat-right",
        dest="flat_right",
        const=False,
        action=_TrackExplicitConst,
        help="不勾选右三件固定主属（默认行为，保留兼容）",
    )
    parser.set_defaults(flat_right=DEFAULT_CLEAN_FLAT_RIGHT, _explicit_clean_args=set())
    parser.add_argument(
        "--no-skip-otherworld",
        dest="skip_otherworld",
        const=False,
        default=DEFAULT_CLEAN_SKIP_OTHERWORLD,
        action=_TrackExplicitConst,
        help="取消保护异界传说装备（默认保护）",
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="《第七史诗》统一运维、配装分析与安全清包 CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    # capture
    pc = sub.add_parser("capture", help="使用 Windows pktmon 抓包导出最新全量英雄/装备 JSON（兼容 TUN 代理）")
    pc.add_argument("--list-nics", action="store_true", help="列出 pktmon 网卡组件 ID")
    pc.add_argument("--comp-id", default="", help="pktmon 网卡组件 ID（或设 E7_PKTMON_COMP_ID）")
    pc.add_argument("--pcap", default="", help="离线重解已有 .pcapng 文件路径")
    pc.add_argument("--out", default="", help="导出 JSON 路径（或设 E7_EXPORT_JSON）")
    pc.add_argument("--fribbels-dir", default="", help="Fribbels 目录（或设 E7_FRIBBELS_DIR）")
    pc.add_argument("--api-url", default="", help="可选解析 API 地址（或设 E7_FRIBBELS_API_URL）")
    pc.add_argument("--relaunch-adb", action="store_true", help="通过 ADB 自动重启游戏并点击进大厅")
    pc.add_argument("--adb", default="", help="adb 路径（或设 E7_ADB_PATH）")
    pc.add_argument("--serial", default="", help="ADB 序列号（或设 E7_ADB_SERIAL）")
    pc.add_argument("--package", default="", help="游戏包名（默认 com.stove.epic7.google）")
    pc.add_argument("--boot-wait", type=int, default=14, help="重启后等待到达标题页秒数")
    pc.add_argument("--lobby-wait", type=int, default=15, help="点击进大厅后等待抓包秒数")
    pc.add_argument("--manual-wait", type=int, default=30, help="手动重登进大厅的等待秒数")

    # analyze
    pa = sub.add_parser("analyze", help="全简体中文账号体检、一速上限、闲置极品与重铸清单")
    pa.add_argument("--json", default="", help="导出 JSON 路径（或设 E7_EXPORT_JSON）")
    pa.add_argument("--fribbels-dir", default="", help="Fribbels 目录（用于简体译名与英雄元数据）")
    pa.add_argument("--top", type=int, default=15, help="闲置极品展示件数")

    # eval
    pe = sub.add_parser("eval", help="+0/+3/+6/+9/+12 双轨强化止损与 K1–K8 跨界角色保底评估")
    pe.add_argument("--json", default="", help="导出 JSON 路径（或设 E7_EXPORT_JSON）")
    pe.add_argument("--single", default="", help="单件即时评估，例: 'lv=85 rank=红 enh=9 set=毁灭套 gear=衣服 main=固定防 subs=生命%%:22,防御%%:12'")
    pe.add_argument(
        "--stage",
        choices=["early", "mid_late", "endgame"],
        default="mid_late",
        help="单件评估时的账号练度分档（默认 mid_late；批量 --json 时自动从实盘数据动态计算）",
    )

    # audit
    pu = sub.add_parser("audit", help="背包未穿戴旧 +15（Lv90 重铸预估）、锁字段保护与 +0 赌速/高分胚结构审计")
    pu.add_argument("--json", default="", help="导出 JSON 路径（或设 E7_EXPORT_JSON）")
    pu.add_argument("--fribbels-dir", default="", help="Fribbels 目录（用于核验 herodata.json 缓存时效）")

    # mod
    pm = sub.add_parser("mod", help="属性变换石（上级变换石）潜能分析与 Top 待转换 +15 极品清单")
    pm.add_argument("--json", default="", help="导出 JSON 路径（或设 E7_EXPORT_JSON）")
    pm.add_argument("--single", default="", help="单件即时变换石分析，例: 'lv=90 rank=红 enh=15 set=速度套 gear=武器 main=固定攻 subs=攻击%%:18:3,暴击率%%:10:2,速度:12:3,固定攻:45:1'")
    pm.add_argument("--fribbels-dir", default="", help="Fribbels 目录（用于简体英雄译名）")
    pm.add_argument("--top", type=int, default=15, help="展示 Top 待转换件数（默认 15）")
    pm.add_argument("--min-enhance", type=int, default=15, help="最低强化等级（默认 15；传 9/12 可看高潜能半成品）")

    # clean-bag
    pb = sub.add_parser("clean-bag", help="纯 ADB 安全清理装备背包 +0 低分无高速装备")
    pb.add_argument("--adb", default="", help="adb 路径（或设 E7_ADB_PATH）")
    pb.add_argument("--serial", default="", help="ADB 序列号（或设 E7_ADB_SERIAL）")
    pb.add_argument("--out-dir", default="", help="日志与截图目录（或设 E7_LOG_DIR）")
    _add_clean_protection_args(pb)
    pb.add_argument("--already-in-arrange", action="store_true")
    pb.add_argument("--action", choices=["extract", "sell"], default="extract")
    pb.add_argument("--dry-run", action="store_true")
    pb.add_argument("--execute", action="store_true")
    pb.add_argument("--confirm-xy", default="", help="二次确认坐标 x,y（留空安全暂停）")

    # clean-vault
    pv = sub.add_parser("clean-vault", help="纯 ADB 安全清理装备保管箱（仓库）+0 低分无高速装备")
    pv.add_argument("--adb", default="", help="adb 路径（或设 E7_ADB_PATH）")
    pv.add_argument("--serial", default="", help="ADB 序列号（或设 E7_ADB_SERIAL）")
    pv.add_argument("--out-dir", default="", help="日志与截图目录（或设 E7_LOG_DIR）")
    _add_clean_protection_args(pv)
    pv.add_argument("--action", choices=["extract", "sell"], default="extract")
    pv.add_argument("--dry-run", action="store_true")
    pv.add_argument("--execute", action="store_true")
    pv.add_argument("--confirm-xy", default="", help="二次确认坐标 x,y（留空安全暂停）")

    # sync-aes
    psa = sub.add_parser("sync-aes", help="按 gear_rules.json 与账号阶段生成/同步 AutoEpicSeven 安全自动整理参数")
    psa.add_argument("--json", default="", help="导出 JSON 路径（可选，用于自动识别 AccountProfile 阶段；或设 E7_EXPORT_JSON）")
    psa.add_argument("--stage", choices=["early", "mid_late", "endgame"], default="", help="显式指定账号阶段（覆盖自动识别）")
    psa.add_argument("--rules", default="", help="可选覆盖 gear_rules.json 路径（或设 E7_GEAR_RULES_PATH）")
    psa.add_argument("--aes-ctl", default="", help="AutoEpicSeven aesctl.py 路径（或设 E7_AES_CTL）")
    psa.add_argument("--aes-api-url", default="", help="AutoEpicSeven 本地 API 地址（或设 E7_AES_API_URL）")
    psa.add_argument("--aes-config", default="", help="AutoEpicSeven 配置实例名（或设 E7_AES_CONFIG）")
    psa.add_argument("--dry-run", action="store_true", help="仅预览目标配置 JSON 与差异（默认行为）")
    psa.add_argument("--apply", action="store_true", help="将目标安全参数推送至 AutoEpicSeven")
    psa.add_argument("--json-out", action="store_true", help="以纯 JSON 格式输出结果")

    # driver-status
    pds = sub.add_parser("driver-status", help="统一探测规则真源、AutoEpicSeven、Fribbels 与 ADB/Pillow 就绪状态（脱敏）")
    pds.add_argument("--rules", default="", help="可选覆盖 gear_rules.json 路径（或设 E7_GEAR_RULES_PATH）")
    pds.add_argument("--probe-live", action="store_true", help="可选探测已配置的本机回环服务连通性")
    pds.add_argument("--json-out", action="store_true", help="以纯 JSON 格式输出结果")

    return p


def main() -> int:
    args = build_parser().parse_args()
    if args.cmd == "capture":
        return run_capture(args)
    if args.cmd == "analyze":
        return run_analyze(args.json, args.fribbels_dir, args.top)
    if args.cmd == "eval":
        return run_eval(args.json, args.single, args.stage)
    if args.cmd == "audit":
        return run_audit(args.json, args.fribbels_dir)
    if args.cmd == "mod":
        return run_mod(args.json, args.single, args.fribbels_dir, args.top, args.min_enhance)
    if args.cmd == "clean-bag":
        return run_clean_bag(args)
    if args.cmd == "clean-vault":
        return run_clean_vault(args)
    if args.cmd == "sync-aes":
        return run_sync_aes(args)
    if args.cmd == "driver-status":
        return run_driver_status(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
