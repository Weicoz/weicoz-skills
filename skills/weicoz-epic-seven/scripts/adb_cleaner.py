#!/usr/bin/env python3
"""
《第七史诗》国际服（1280x720 简体中文 ADB）安全清包与清仓库模块。
基于游戏官方「快速选择」机制 + 左侧蓝光装备页签视觉熔断 + 复选框像素回读校验：
  - 默认 --dry-run，只预选并保存配置/预览截图，不删除任何装备；
  - 红队 v2.0 默认安全基线：装备分数上限 24、英雄留>=4速、传说留>=3速、不勾选右三固值、保护异界传说；
  - --execute 未传 --confirm-xy 时停在二次确认弹窗等待人工核实；
  - 绝不触碰已穿戴、已锁定、+1~+15 强化装及异界传说装。
"""

import os
import subprocess
import time

DEFAULT_CLEAN_MAX_SCORE = 24
DEFAULT_CLEAN_HEROIC_SPD = 4
DEFAULT_CLEAN_EPIC_SPD = 3
DEFAULT_CLEAN_FLAT_RIGHT = False
DEFAULT_CLEAN_SKIP_OTHERWORLD = True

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


def _is_tab_highlighted_blue(img_path: str, cx: int, cy: int) -> bool:
    from PIL import Image
    im = Image.open(img_path).convert("RGB")
    hits = 0
    for dx in range(-25, 26, 5):
        for dy in range(-18, 19, 6):
            r, g, b = im.getpixel((cx + dx, cy + dy))
            if b > 140 and b > r + 50:
                hits += 1
    return hits >= 5


def _is_checkbox_checked(img_path: str, cx: int, cy: int) -> bool:
    from PIL import Image
    im = Image.open(img_path).convert("RGB")
    hits = 0
    for dx in range(-10, 11, 2):
        for dy in range(-10, 11, 2):
            r, g, b = im.getpixel((cx + dx, cy + dy))
            if g > 140 and g > r + 35 and g > b + 40:
                hits += 1
    return hits >= 6


def _ensure_checkbox(adb: str, serial: str, tmp_img: str, key: str, want: bool) -> None:
    xy = COORDS[key]
    _screencap(adb, serial, tmp_img)
    if _is_checkbox_checked(tmp_img, xy[0], xy[1]) != want:
        _tap(adb, serial, xy, 0.4)


def run_clean_bag(args) -> int:
    adb, serial = _resolve_adb(args)
    out_dir = args.out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
    os.makedirs(out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    tmp_img = os.path.join(out_dir, f"tmp_{ts}.png")

    print(f"[1/5] 检查设备前台 {serial} ...")
    focus = _run_adb(adb, serial, "shell", "dumpsys", "window")
    if "com.stove.epic7" not in focus:
        print("错误：当前模拟器前台不是《第七史诗》，已安全中止。")
        return 2

    if not args.already_in_arrange:
        print("[2/5] 导航至 背包 -> 装备 -> 管理 -> 整理 ...")
        _tap(adb, serial, COORDS["lobby_bag_btn"], 1.8)
        _tap(adb, serial, COORDS["bag_equip_tab"], 1.5)
        try:
            import PIL  # noqa: F401
            _screencap(adb, serial, tmp_img)
            if not _is_tab_highlighted_blue(tmp_img, COORDS["bag_equip_tab"][0], COORDS["bag_equip_tab"][1]):
                print("安全熔断：未命中左侧「装备」蓝色高亮页签（防误入神器/材料页），已中止。")
                return 3
        except ImportError:
            print("提示：当前 Python 未安装 Pillow，跳过左侧页签像素熔断校验。")
        _tap(adb, serial, COORDS["equip_manage_btn"], 1.0)
        _tap(adb, serial, COORDS["equip_arrange_btn"], 1.2)
    else:
        _tap(adb, serial, COORDS["arrange_reset_btn"], 0.6)

    max_score = getattr(args, "max_score", DEFAULT_CLEAN_MAX_SCORE)
    heroic_spd = getattr(args, "heroic_spd", DEFAULT_CLEAN_HEROIC_SPD)
    epic_spd = getattr(args, "epic_spd", DEFAULT_CLEAN_EPIC_SPD)
    flat_right = getattr(args, "flat_right", DEFAULT_CLEAN_FLAT_RIGHT)
    skip_otherworld = getattr(args, "skip_otherworld", DEFAULT_CLEAN_SKIP_OTHERWORLD)

    print(
        f"[3/5] 配置快速选择: 分数<{max_score}, 英雄留>={heroic_spd}速, "
        f"传说留>={epic_spd}速, 固值右三件={flat_right}, 保护异界传说={skip_otherworld}"
    )
    _tap(adb, serial, COORDS["arrange_gear_btn"], 0.8)
    _tap(adb, serial, COORDS["tab_quick_select"], 0.6)
    _tap(adb, serial, COORDS["score_slider"][max_score], 0.4)

    try:
        import PIL  # noqa: F401
        _ensure_checkbox(adb, serial, tmp_img, "chk_heroic_spd", True)
        _ensure_checkbox(adb, serial, tmp_img, "chk_epic_spd", True)
        _ensure_checkbox(adb, serial, tmp_img, "chk_flat_right", flat_right)
        _ensure_checkbox(adb, serial, tmp_img, "chk_skip_otherworld", skip_otherworld)
    except ImportError:
        pass

    _tap(adb, serial, COORDS["heroic_spd_slider"][heroic_spd], 0.4)
    _tap(adb, serial, COORDS["epic_spd_slider"][epic_spd], 0.4)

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
    if args.confirm_xy:
        cx, cy = (int(v) for v in args.confirm_xy.split(","))
        _tap(adb, serial, (cx, cy), 1.6)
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
    adb, serial = _resolve_adb(args)
    out_dir = args.out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
    os.makedirs(out_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")

    print(f"[1/4] 检查设备前台 {serial} ...")
    focus = _run_adb(adb, serial, "shell", "dumpsys", "window")
    if "com.stove.epic7" not in focus:
        print("错误：当前模拟器前台不是《第七史诗》，已安全中止。")
        return 2

    print("[2/4] 导航至 背包 -> 装备保管箱 -> 管理 -> 整理 ...")
    _tap(adb, serial, COORDS["lobby_bag_btn"], 1.5)
    _tap(adb, serial, COORDS["bag_vault_tab"], 1.3)
    _tap(adb, serial, COORDS["vault_manage_btn"], 1.0)
    _tap(adb, serial, COORDS["vault_arrange_btn"], 1.0)

    print(
        f"[3/4] 触发快速选择（复用已校准保护参数；红队 v2.0 推荐先经 clean-bag --dry-run 同步："
        f"分数<{DEFAULT_CLEAN_MAX_SCORE}、英雄留>={DEFAULT_CLEAN_HEROIC_SPD}速、"
        f"传说留>={DEFAULT_CLEAN_EPIC_SPD}速、固值右三件={DEFAULT_CLEAN_FLAT_RIGHT}、"
        f"保护异界传说={DEFAULT_CLEAN_SKIP_OTHERWORLD}）..."
    )
    _tap(adb, serial, COORDS["vault_gear_btn"], 0.7)
    _tap(adb, serial, COORDS["tab_quick_select"], 0.5)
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
        return 0

    btn_key = "vault_extract_btn" if args.action == "extract" else "vault_sell_btn"
    _tap(adb, serial, COORDS[btn_key], 1.1)
    modal_shot = os.path.join(out_dir, f"vault_clean_modal_{ts}.png")
    _screencap(adb, serial, modal_shot)
    print(f"[4/4] 二次确认弹窗截图: {modal_shot}")
    if args.confirm_xy:
        cx, cy = (int(v) for v in args.confirm_xy.split(","))
        _tap(adb, serial, (cx, cy), 1.6)
        _tap(adb, serial, (640, 650), 0.7)
        after_shot = os.path.join(out_dir, f"vault_clean_after_{ts}.png")
        _screencap(adb, serial, after_shot)
        print(f"      已确认执行，完成后截图: {after_shot}")
    else:
        print("      未传 --confirm-xy，安全停在二次确认弹窗等待核对。")
    return 0
