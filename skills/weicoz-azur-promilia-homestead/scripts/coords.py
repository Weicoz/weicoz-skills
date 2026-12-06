"""Verified 1920x1080 UI coordinates and scaling helpers for AzurPromilia Homestead."""

from __future__ import annotations

BASE_WIDTH = 1920
BASE_HEIGHT = 1080

# Static UI targets in 1920x1080 window-local coordinates
UI = {
    # ESC main menu
    "esc_homestead_hub": (576, 988),
    # Homestead Hub (家园中枢)
    "hub_buildings": (211, 729),
    "hub_farming": (1290, 966),
    "hub_dining": (1415, 966),
    "hub_orders": (1540, 966),
    "hub_ranch": (1666, 966),
    "hub_labor": (1791, 966),
    # Universal top-right back / close
    "back": (1868, 48),
    "modal_close": (1693, 168),
    # Building Management (建筑管理)
    "bld_scroll_pt": (800, 500),
    "bld_tab_farming": (1680, 340),
    # Ranch (奇波牧场)
    "ranch_manage": (1583, 960),
    # Labor & Ranch Management shared cabin controls
    "cabin_prev": (26, 540),
    "cabin_next": (622, 540),
    "cabin_scroll_pt": (300, 500),
    "handbook_scroll_pt": (1465, 550),
}

# Left cabin grid (4 cols x up to 7 rows, 28 slots max per cabin)
CABIN_COL_CENTER_X = {1: 108, 2: 250, 3: 394, 4: 534}
CABIN_COL_MINUS_X = {1: 58, 2: 195, 3: 338, 4: 484}

# Top view (unscrolled, rows 1..5 visible)
CABIN_TOP_ROW_CENTER_Y = {1: 200, 2: 367, 3: 535, 4: 702, 5: 869}
CABIN_TOP_ROW_MINUS_Y = {r: y - 65 for r, y in CABIN_TOP_ROW_CENTER_Y.items()}

# Bottom view (after scroll --pages 10 on a 7-row full cabin, rows 6..7 at bottom)
CABIN_BOT_ROW_CENTER_Y = {6: 693, 7: 860}
CABIN_BOT_ROW_MINUS_Y = {6: 628, 7: 795}

# Right-panel handbook 3-column `-` button X positions
LABOR_HANDBOOK_MINUS_X = {1: 1321, 2: 1465, 3: 1609}
RANCH_HANDBOOK_MINUS_X = {1: 1417, 2: 1561, 3: 1705}

# Fixed NUM bar work-type order (top to bottom)
WORK_TYPES = (
    "fire",       # 燃火
    "handcraft",  # 手工
    "lumber",     # 伐木
    "element",    # 元素
    "farming",    # 耕作
    "watering",   # 浇水
    "mining",     # 采矿
    "care",       # 照料
    "forging",    # 锻造
)

WORK_LABELS_ZH = {
    "fire": "燃火",
    "handcraft": "手工",
    "lumber": "伐木",
    "element": "元素",
    "farming": "耕作",
    "watering": "浇水",
    "mining": "采矿",
    "care": "照料",
    "forging": "锻造",
}


def scale_point(pt: tuple[int, int], width: int, height: int) -> tuple[int, int]:
    """Scale a 1920x1080 window-local point to the actual window geometry."""
    if width == BASE_WIDTH and height == BASE_HEIGHT:
        return pt
    return (round(pt[0] * width / BASE_WIDTH), round(pt[1] * height / BASE_HEIGHT))


def cabin_slot_target(
    row: int,
    col: int,
    *,
    action: str = "add",
    cabin_total_rows: int = 7,
) -> tuple[str, tuple[int, int]]:
    """Return (scroll_state, (x, y)) for a 1-based (row, col) in a cabin.

    scroll_state is 'top' for rows 1..5, or 'bot' for rows 6..7 (requires scroll down).
    action='add' clicks card center; action='remove' clicks the top-left `-` badge.
    """
    if col not in CABIN_COL_CENTER_X:
        raise ValueError(f"Invalid cabin col: {col} (expected 1..4)")
    if row < 1 or row > 7:
        raise ValueError(f"Invalid cabin row: {row} (expected 1..7)")

    use_minus = action == "remove"
    x = CABIN_COL_MINUS_X[col] if use_minus else CABIN_COL_CENTER_X[col]

    if row <= 5:
        y = CABIN_TOP_ROW_MINUS_Y[row] if use_minus else CABIN_TOP_ROW_CENTER_Y[row]
        return ("top", (x, y))

    if cabin_total_rows <= 5:
        raise ValueError(f"Row {row} exceeds cabin_total_rows={cabin_total_rows}")

    # For 6-row cabins (21..24 Qibos), scroll-to-bottom places row 6 at the bottom slot.
    effective_row = 7 if (cabin_total_rows == 6 and row == 6) else row
    y = CABIN_BOT_ROW_MINUS_Y[effective_row] if use_minus else CABIN_BOT_ROW_CENTER_Y[effective_row]
    return ("bot", (x, y))
