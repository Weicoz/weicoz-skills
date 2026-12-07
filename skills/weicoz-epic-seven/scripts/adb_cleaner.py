#!/usr/bin/env python3
"""
《第七史诗》国际服（1280x720 简体中文 ADB）安全清包与清仓库模块。
基于游戏官方「快速选择」机制 + mCurrentFocus/mFocusedApp 精确前台校验 + 1280x720 分辨率核验 +
左侧蓝光装备页签/保管箱视觉熔断 + 复选框点击后二次回读校验 + --confirm-xy 坐标范围校验：
  - 默认 --dry-run，只预选并保存配置/预览截图，不删除任何装备；
  - 红队 v2.2 默认安全参数全部从 gear_eval.load_gear_rules() 动态加载（消除硬编码，支持 --stage early|mid_late|endgame）；
  - Pillow 像素校验 fail-closed：缺失 Pillow 时执行模式（及未显式 --dry-run）直接报错中止，绝不静默跳过安全熔断；
  - --execute 未传 --confirm-xy 时停在二次确认弹窗等待人工核实；
  - 绝不触碰已穿戴、已锁定、+1~+15 强化装及异界传说装。
"""

import os
import re
import subprocess
import sys
import time
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gear_eval as ge

EXPECTED_RESOLUTION = (1280, 720)


def get_clean_defaults(stage: str = "mid_late", rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """从单一规则真源 gear_rules.json 读取指定账号阶段的安全清包默认参数（消除硬编码）。"""
    active_rules = rules if rules is not None else ge.load_gear_rules()
    stages_cfg = active_rules["account_stages"]["stages"]
    norm = stage if stage in stages_cfg else "mid_late"
    aa = stages_cfg[norm]["auto_arrange"]
    return {
        "stage": norm,
        "action": str(aa.get("action", "extract")),
        "max_score": int(aa["max_score"]),
        "heroic_spd": int(aa["heroic_spd"]),
        "epic_spd": int(aa["epic_spd"]),
        "flat_right": bool(aa["flat_right"]),
        "skip_otherworld": bool(aa["skip_otherworld"]),
    }


_DEFAULT_CLEAN_CFG = get_clean_defaults("mid_late")
DEFAULT_CLEAN_MAX_SCORE = _DEFAULT_CLEAN_CFG["max_score"]
DEFAULT_CLEAN_HEROIC_SPD = _DEFAULT_CLEAN_CFG["heroic_spd"]
DEFAULT_CLEAN_EPIC_SPD = _DEFAULT_CLEAN_CFG["epic_spd"]
DEFAULT_CLEAN_FLAT_RIGHT = _DEFAULT_CLEAN_CFG["flat_right"]
DEFAULT_CLEAN_SKIP_OTHERWORLD = _DEFAULT_CLEAN_CFG["skip_otherworld"]

COORDS = {
    "lobby_bag_btn": (1065, 36),
    "bag_equip_tab": (55, 190),        # 左侧第 2 格：未穿戴装备页签（严禁误入 y=275 神器页）
    "bag_vault_tab": (55, 660),        # 左下角：装备保管箱（仓库）
    "equip_manage_btn": (1192, 108),
    "equip_arrange_btn": (1168, 170),
    "arrange_select_btn": (205, 108),
    "arrange_gear_btn": (310, 108),
    "arrange_sell_btn": (425, 108),
    "arrange_extract_btn": (575, 108),
    "arrange_reset_btn": (808, 108),
    "arrange_cancel_btn": (1192, 108),
    "vault_manage_btn": (630, 148),
    "vault_arrange_btn": (1192, 108),
    "vault_select_btn": (118, 108),
    "vault_gear_btn": (218, 108),
    "vault_sell_btn": (335, 108),
    "vault_extract_btn": (485, 108),
    "vault_close_btn": (1236, 36),
    "tab_quick_select": (860, 175),
    # 游戏原生「快速选择」装备分数滑块仅支持偶数刻度 [22, 24, 26, 28, 30, 32]（无 25 刻度）；
    # 红队 v2.1 默认取 24，严格 <= 文档 25 分保护线，确保 25+ 稀缺套与速度鞋不被误选。
    "score_slider": {
        22: (168, 323),
        24: (304, 323),
        26: (440, 323),
        28: (575, 323),
        30: (711, 323),
        32: (847, 323),
    },
    "chk_heroic_spd": (170, 458),
    "heroic_spd_slider": {2: (292, 458), 3: (370, 458), 4: (448, 458)},
    "chk_epic_spd": (576, 458),
    "epic_spd_slider": {2: (710, 458), 3: (766, 458), 4: (822, 458), 5: (878, 458)},
    "chk_flat_right": (170, 512),
    "chk_skip_otherworld": (170, 566),
    "back_btn": (40, 32),
}


def _resolve_adb(args) -> tuple[str, str]:
    adb = (getattr(args, "adb", None) or os.environ.get("E7_ADB_PATH", "").strip() or "adb")
    serial = (getattr(args, "serial", None) or os.environ.get("E7_ADB_SERIAL", "").strip())
    if not serial:
        print(
            "错误：未指定模拟器 ADB 设备序列号。\n"
            "请通过 --serial <host:port> 指定，或设置环境变量：\n"
            "  set E7_ADB_SERIAL=127.0.0.1:<adb-port>\n"
            "  set E7_ADB_PATH=<adb.exe 完整路径>  # 可选，若 adb 已在 PATH 可留空"
        )
        raise SystemExit(2)
    return adb, serial


def _run_adb(adb: str, serial: str, *cmd_args: str) -> str:
    cmd = [adb, "-s", serial, *cmd_args]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if res.returncode != 0:
        raise RuntimeError(f"ADB 命令失败 ({res.returncode}): {' '.join(cmd)}\n{res.stderr}")
    return res.stdout.strip()


def _tap(adb: str, serial: str, xy: tuple[int, int], wait_s: float = 0.6) -> None:
    _run_adb(adb, serial, "shell", "input", "tap", str(xy[0]), str(xy[1]))
    time.sleep(wait_s)


def _screencap(adb: str, serial: str, local_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
    remote = "/sdcard/e7_cleaner_tmp.png"
    _run_adb(adb, serial, "shell", "screencap", "-p", remote)
    _run_adb(adb, serial, "pull", remote, local_path)
    _run_adb(adb, serial, "shell", "rm", "-f", remote)
    return local_path


def _import_pil_image():
    from PIL import Image
    return Image


def _check_pillow(args, reason: str) -> bool:
    """
    校验 Pillow 可用性（fail-closed）：
    - Pillow 可用时返回 True；
    - Pillow 缺失时：
      - 仅在显式传 --dry-run 且未传 --execute 时打印显著警告并返回 False；
      - 执行模式（--execute）或未显式 --dry-run 时直接抛出 RuntimeError 中止，杜绝静默跳过安全熔断。
    """
    try:
        _import_pil_image()
        return True
    except ImportError:
        is_execute = bool(getattr(args, "execute", False))
        is_explicit_dry_run = bool(getattr(args, "dry_run", False)) and not is_execute
        if is_explicit_dry_run:
            print(
                f"警告：当前 Python 未安装 Pillow，--dry-run 预演将跳过「{reason}」。\n"
                "   严禁在缺失 Pillow 的环境下使用 --execute 执行清理！"
            )
            return False
        print(
            f"错误（fail-closed 安全熔断）：当前 Python 缺失 Pillow，无法执行「{reason}」，已中止。\n"
            "请先安装 Pillow（pip install Pillow）或切换至已装 Pillow 的 Python 虚拟环境；\n"
            "若仅做无像素校验的干跑预演，请显式传入 --dry-run（不可与 --execute 同用）。"
        )
        raise RuntimeError(f"Pillow missing: cannot run {reason}")


def _parse_wm_size(output: str) -> tuple[int, int] | None:
    """从 `adb shell wm size` 输出解析当前生效分辨率（优先 Override size，其次 Physical size）。"""
    override = re.search(r"Override\s+size:\s*(\d+)\s*x\s*(\d+)", output, re.IGNORECASE)
    if override:
        return int(override.group(1)), int(override.group(2))
    physical = re.search(r"Physical\s+size:\s*(\d+)\s*x\s*(\d+)", output, re.IGNORECASE)
    if physical:
        return int(physical.group(1)), int(physical.group(2))
    return None


def _verify_resolution_1280x720(adb: str, serial: str) -> tuple[bool, str]:
    """核验模拟器当前分辨率为 1280x720，防止坐标偏移导致误点。"""
    out = _run_adb(adb, serial, "shell", "wm", "size")
    size = _parse_wm_size(out)
    if size != EXPECTED_RESOLUTION:
        actual = f"{size[0]}x{size[1]}" if size else f"未知({out or '空输出'})"
        return False, actual
    return True, "1280x720"


def _is_game_in_foreground(dumpsys_output: str, package_prefix: str = "") -> bool:
    """精准校验 dumpsys window 中的 mCurrentFocus / mFocusedApp 行是否命中《第七史诗》（禁止全文泛匹配）。"""
    pkg = (package_prefix or os.environ.get("E7_PACKAGE_NAME", "").strip() or "com.stove.epic7").lower()
    focus_lines = [
        line.strip()
        for line in (dumpsys_output or "").splitlines()
        if re.search(r"\b(mCurrentFocus|mFocusedApp)\b", line)
    ]
    if not focus_lines:
        return False
    return any(pkg in line.lower() for line in focus_lines)


def _parse_confirm_xy(raw: str | None) -> tuple[int, int] | None:
    """校验 --confirm-xy 坐标格式（'x,y' 整数）与 0..1280 / 0..720 合法范围。"""
    if not raw or not str(raw).strip():
        return None
    parts = [p.strip() for p in str(raw).split(",")]
    if len(parts) != 2:
        raise ValueError(f"非法的 --confirm-xy 坐标 '{raw}'：必须为 'x,y' 两段整数格式")
    try:
        cx, cy = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"非法的 --confirm-xy 坐标 '{raw}'：x 与 y 必须为整数") from exc
    max_x, max_y = EXPECTED_RESOLUTION
    if not (0 <= cx <= max_x and 0 <= cy <= max_y):
        raise ValueError(
            f"非法的 --confirm-xy 坐标 ({cx}, {cy})：超出允许范围 0..{max_x} / 0..{max_y}"
        )
    return cx, cy


def _resolve_clean_params(args) -> tuple[int, int, int, bool, bool]:
    """合并 gear_rules.json 阶段默认参数与 CLI 显式覆盖参数。"""
    stage = getattr(args, "stage", None) or "mid_late"
    rules_path = getattr(args, "rules", None) or ""
    loaded_rules = ge.load_gear_rules(rules_path) if rules_path else None
    defaults = get_clean_defaults(stage, rules=loaded_rules)

    explicit = getattr(args, "_explicit_clean_args", None)

    def _pick(name: str):
        if explicit is not None:
            if name in explicit:
                return getattr(args, name)
            return defaults[name]
        val = getattr(args, name, None)
        return defaults[name] if val is None else val

    return (
        int(_pick("max_score")),
        int(_pick("heroic_spd")),
        int(_pick("epic_spd")),
        bool(_pick("flat_right")),
        bool(_pick("skip_otherworld")),
    )


def _is_tab_highlighted_blue(img_path: str, cx: int, cy: int) -> bool:
    Image = _import_pil_image()
    im = Image.open(img_path).convert("RGB")
    hits = 0
    for dx in range(-25, 26, 5):
        for dy in range(-18, 19, 6):
            r, g, b = im.getpixel((cx + dx, cy + dy))
            if b > 140 and b > r + 50:
                hits += 1
    return hits >= 5


def _is_vault_screen_open(img_path: str) -> bool:
    """进入装备保管箱后的基础视觉校验：核验 1280x720、非黑屏/纯色卡死、且已离开背包普通装备蓝光页签。"""
    Image = _import_pil_image()
    im = Image.open(img_path).convert("RGB")
    if im.size != EXPECTED_RESOLUTION:
        return False
    # 若仍命中左侧普通装备页签蓝光，说明未成功切入保管箱弹窗
    if _is_tab_highlighted_blue(img_path, COORDS["bag_equip_tab"][0], COORDS["bag_equip_tab"][1]):
        return False
    # 采样保管箱「管理」与右上角「关闭」按钮附近像素，排除黑屏/加载中/纯色异常页
    sample_points = []
    for key in ("vault_manage_btn", "vault_close_btn"):
        bx, by = COORDS[key]
        for dx in (-15, 0, 15):
            for dy in (-10, 0, 10):
                px = max(0, min(EXPECTED_RESOLUTION[0] - 1, bx + dx))
                py = max(0, min(EXPECTED_RESOLUTION[1] - 1, by + dy))
                sample_points.append(im.getpixel((px, py)))
    bright_cnt = sum(1 for r, g, b in sample_points if max(r, g, b) > 35)
    distinct_colors = len(set(sample_points))
    return bright_cnt >= 3 and distinct_colors >= 2


def _is_checkbox_checked(img_path: str, cx: int, cy: int) -> bool:
    Image = _import_pil_image()
    im = Image.open(img_path).convert("RGB")
    hits = 0
    for dx in range(-10, 11, 2):
        for dy in range(-10, 11, 2):
            r, g, b = im.getpixel((cx + dx, cy + dy))
            if g > 140 and g > r + 35 and g > b + 40:
                hits += 1
    return hits >= 6


def _ensure_checkbox(adb: str, serial: str, tmp_img: str, key: str, want: bool) -> None:
    """勾选/取消复选框并在点击后二次截屏回读确认状态已切换成功；失败立即报错中止。"""
    xy = COORDS[key]
    _screencap(adb, serial, tmp_img)
    if _is_checkbox_checked(tmp_img, xy[0], xy[1]) != want:
        _tap(adb, serial, xy, 0.4)
        _screencap(adb, serial, tmp_img)
        actual = _is_checkbox_checked(tmp_img, xy[0], xy[1])
        if actual != want:
            raise RuntimeError(
                f"安全熔断：复选框「{key}」点击后二次回读校验失败（期望={want}，实际={actual}），已立即中止防止误删。"
            )


def _apply_quick_select_params(
    adb: str,
    serial: str,
    tmp_img: str,
    args,
    has_pil: bool,
) -> tuple[int, int, int, bool, bool]:
    """统一配置并校验快速选择保护参数（背包与仓库共用，杜绝依赖未知历史状态）。"""
    max_score, heroic_spd, epic_spd, flat_right, skip_otherworld = _resolve_clean_params(args)

    _tap(adb, serial, COORDS["score_slider"][max_score], 0.4)
    if has_pil:
        _ensure_checkbox(adb, serial, tmp_img, "chk_heroic_spd", True)
        _ensure_checkbox(adb, serial, tmp_img, "chk_epic_spd", True)
        _ensure_checkbox(adb, serial, tmp_img, "chk_flat_right", flat_right)
        _ensure_checkbox(adb, serial, tmp_img, "chk_skip_otherworld", skip_otherworld)
    _tap(adb, serial, COORDS["heroic_spd_slider"][heroic_spd], 0.4)
    _tap(adb, serial, COORDS["epic_spd_slider"][epic_spd], 0.4)
    return max_score, heroic_spd, epic_spd, flat_right, skip_otherworld


def run_clean_bag(args) -> int:
    try:
        confirm_xy = _parse_confirm_xy(getattr(args, "confirm_xy", ""))
    except ValueError as exc:
        print(f"错误：{exc}")
        return 2

    adb, serial = _resolve_adb(args)
    out_dir = args.out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
    os.makedirs(out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    tmp_img = os.path.join(out_dir, f"tmp_{ts}.png")

    try:
        has_pil = _check_pillow(args, "左侧蓝光页签熔断与复选框像素校验")
    except RuntimeError:
        return 4

    print(f"[1/5] 检查设备前台与分辨率 {serial} ...")
    focus = _run_adb(adb, serial, "shell", "dumpsys", "window")
    if not _is_game_in_foreground(focus):
        print("错误：当前模拟器前台焦点（mCurrentFocus/mFocusedApp）不是《第七史诗》，已安全中止。")
        return 2
    res_ok, actual_res = _verify_resolution_1280x720(adb, serial)
    if not res_ok:
        print(f"错误（安全熔断）：模拟器分辨率为 {actual_res}，非预期 1280x720，已中止防止坐标偏移。")
        return 5

    if not args.already_in_arrange:
        print("[2/5] 导航至 背包 -> 装备 -> 管理 -> 整理 ...")
        _tap(adb, serial, COORDS["lobby_bag_btn"], 1.8)
        _tap(adb, serial, COORDS["bag_equip_tab"], 1.5)
        if has_pil:
            _screencap(adb, serial, tmp_img)
            if not _is_tab_highlighted_blue(tmp_img, COORDS["bag_equip_tab"][0], COORDS["bag_equip_tab"][1]):
                print("安全熔断：未命中左侧「装备」蓝色高亮页签（防误入神器/材料页），已中止。")
                return 3
        _tap(adb, serial, COORDS["equip_manage_btn"], 1.0)
        _tap(adb, serial, COORDS["equip_arrange_btn"], 1.2)
    else:
        _tap(adb, serial, COORDS["arrange_reset_btn"], 0.6)

    max_score, heroic_spd, epic_spd, flat_right, skip_otherworld = _resolve_clean_params(args)

    print(
        f"[3/5] 配置并校验快速选择: 分数<{max_score}（原生刻度）, 英雄留>={heroic_spd}速, "
        f"传说留>={epic_spd}速, 固值右三件={flat_right}, 保护异界传说={skip_otherworld}"
    )
    _tap(adb, serial, COORDS["arrange_gear_btn"], 0.8)
    _tap(adb, serial, COORDS["tab_quick_select"], 0.6)
    try:
        _apply_quick_select_params(adb, serial, tmp_img, args, has_pil)
    except RuntimeError as exc:
        print(f"错误：{exc}")
        if os.path.exists(tmp_img):
            os.remove(tmp_img)
        return 6

    cfg_shot = os.path.join(out_dir, f"bag_clean_cfg_{ts}.png")
    _screencap(adb, serial, cfg_shot)
    print(f"      规则截图: {cfg_shot}")

    _tap(adb, serial, COORDS["arrange_gear_btn"], 0.7)
    _tap(adb, serial, COORDS["arrange_select_btn"], 1.2)
    preview_shot = os.path.join(out_dir, f"bag_clean_preview_{ts}.png")
    _screencap(adb, serial, preview_shot)
    print(f"[4/5] 预选截图: {preview_shot}")

    if not args.execute:
        print("[5/5] --dry-run 模式：未删除任何装备，退出整理并返回大厅。")
        _tap(adb, serial, COORDS["arrange_cancel_btn"], 0.8)
        _tap(adb, serial, COORDS["back_btn"], 1.0)
        if os.path.exists(tmp_img):
            os.remove(tmp_img)
        return 0

    btn_key = "arrange_extract_btn" if args.action == "extract" else "arrange_sell_btn"
    _tap(adb, serial, COORDS[btn_key], 1.2)
    modal_shot = os.path.join(out_dir, f"bag_clean_modal_{ts}.png")
    _screencap(adb, serial, modal_shot)
    print(f"[5/5] 二次确认弹窗截图: {modal_shot}")
    if confirm_xy is not None:
        _tap(adb, serial, confirm_xy, 1.6)
        _tap(adb, serial, (640, 650), 0.7)
        after_shot = os.path.join(out_dir, f"bag_clean_after_{ts}.png")
        _screencap(adb, serial, after_shot)
        print(f"      已确认执行，完成后截图: {after_shot}")
    else:
        print("      未传 --confirm-xy，安全停在二次确认弹窗等待核对。")

    if os.path.exists(tmp_img):
        os.remove(tmp_img)
    return 0


def run_clean_vault(args) -> int:
    try:
        confirm_xy = _parse_confirm_xy(getattr(args, "confirm_xy", ""))
    except ValueError as exc:
        print(f"错误：{exc}")
        return 2

    adb, serial = _resolve_adb(args)
    out_dir = args.out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
    os.makedirs(out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    tmp_img = os.path.join(out_dir, f"vault_tmp_{ts}.png")

    try:
        has_pil = _check_pillow(args, "装备保管箱视觉与复选框像素校验")
    except RuntimeError:
        return 4

    print(f"[1/4] 检查设备前台与分辨率 {serial} ...")
    focus = _run_adb(adb, serial, "shell", "dumpsys", "window")
    if not _is_game_in_foreground(focus):
        print("错误：当前模拟器前台焦点（mCurrentFocus/mFocusedApp）不是《第七史诗》，已安全中止。")
        return 2
    res_ok, actual_res = _verify_resolution_1280x720(adb, serial)
    if not res_ok:
        print(f"错误（安全熔断）：模拟器分辨率为 {actual_res}，非预期 1280x720，已中止防止仓库清理坐标偏移。")
        return 5

    print("[2/4] 导航至 背包 -> 装备保管箱 -> 管理 -> 整理 ...")
    _tap(adb, serial, COORDS["lobby_bag_btn"], 1.5)
    _tap(adb, serial, COORDS["bag_vault_tab"], 1.3)
    if has_pil:
        _screencap(adb, serial, tmp_img)
        if not _is_vault_screen_open(tmp_img):
            print("安全熔断：进入装备保管箱视觉校验未通过（可能未切入保管箱或画面异常），已中止。")
            if os.path.exists(tmp_img):
                os.remove(tmp_img)
            return 3
    _tap(adb, serial, COORDS["vault_manage_btn"], 1.0)
    _tap(adb, serial, COORDS["vault_arrange_btn"], 1.0)

    max_score, heroic_spd, epic_spd, flat_right, skip_otherworld = _resolve_clean_params(args)

    print(
        f"[3/4] 显式校验并同步仓库快速选择保护参数（不盲目依赖上次状态）: "
        f"分数<{max_score}（原生刻度）, 英雄留>={heroic_spd}速, "
        f"传说留>={epic_spd}速, 固值右三件={flat_right}, 保护异界传说={skip_otherworld}"
    )
    _tap(adb, serial, COORDS["vault_gear_btn"], 0.7)
    _tap(adb, serial, COORDS["tab_quick_select"], 0.6)
    try:
        _apply_quick_select_params(adb, serial, tmp_img, args, has_pil)
    except RuntimeError as exc:
        print(f"错误：{exc}")
        if os.path.exists(tmp_img):
            os.remove(tmp_img)
        return 6

    cfg_shot = os.path.join(out_dir, f"vault_clean_cfg_{ts}.png")
    _screencap(adb, serial, cfg_shot)
    print(f"      仓库规则截图: {cfg_shot}")

    _tap(adb, serial, COORDS["vault_gear_btn"], 0.6)
    _tap(adb, serial, COORDS["vault_select_btn"], 1.0)
    preview_shot = os.path.join(out_dir, f"vault_clean_preview_{ts}.png")
    _screencap(adb, serial, preview_shot)
    print(f"      仓库预选截图: {preview_shot}")

    if not args.execute:
        print("[4/4] --dry-run 模式：退出整理并返回大厅。")
        _tap(adb, serial, COORDS["arrange_cancel_btn"], 0.6)
        _tap(adb, serial, COORDS["vault_close_btn"], 0.8)
        _tap(adb, serial, COORDS["back_btn"], 0.8)
        if os.path.exists(tmp_img):
            os.remove(tmp_img)
        return 0

    btn_key = "vault_extract_btn" if args.action == "extract" else "vault_sell_btn"
    _tap(adb, serial, COORDS[btn_key], 1.1)
    modal_shot = os.path.join(out_dir, f"vault_clean_modal_{ts}.png")
    _screencap(adb, serial, modal_shot)
    print(f"[4/4] 二次确认弹窗截图: {modal_shot}")
    if confirm_xy is not None:
        _tap(adb, serial, confirm_xy, 1.6)
        _tap(adb, serial, (640, 650), 0.7)
        after_shot = os.path.join(out_dir, f"vault_clean_after_{ts}.png")
        _screencap(adb, serial, after_shot)
        print(f"      已确认执行，完成后截图: {after_shot}")
    else:
        print("      未传 --confirm-xy，安全停在二次确认弹窗等待核对。")

    if os.path.exists(tmp_img):
        os.remove(tmp_img)
    return 0
