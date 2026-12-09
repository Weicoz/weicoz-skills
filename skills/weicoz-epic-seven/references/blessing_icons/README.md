# 星座的祝福纯图标模板库（`blessing_icons`）

本目录存放《第七史诗》「星座的祝福（6 座 × 5 槽 = 30 槽）」属性与职业约束图标的灰度 ZNCC 模板，由 `scripts/screen_inspector.py` 中的 `BlessingIconMatcher` 动态加载。

- 默认目录：`skills/weicoz-epic-seven/references/blessing_icons/`
- 环境变量覆盖：`E7_BLESSING_ICONS_DIR`（优先于默认目录）
- 严禁脑补（Fail-Closed）：若本目录为空或缺少对应模板，或最佳匹配置信度低于阈值，`BlessingIconMatcher` 严格返回 `None` 并在槽位记录 `icon_match_status` 为 `"MISSING_TEMPLATE"` 或 `"LOW_CONFIDENCE"`，绝不猜测或伪造属性/职业。

---

## 1. 文件命名规范与收录状态（共 11 张，已实拍收录 11/11，待补 0 张）

> 全部 11 张模板均从 `1280×720` 国际服简体中文客户端原生截图的空槽/未解锁槽（无英雄立绘干扰、无账号昵称/私密像素）紧裁提取为 `20×20` px 8-bit 灰度无损 PNG，`BlessingIconMatcher().summary()["ready"] == True`。

### 1.1 属性图标（5 张，前缀 `attr_` — 全部已实拍收录）

| 文件名 | 模板键 (`icon_key`) | 中文属性名 | Check #12 标准输出值 (`required_attribute`) | 尺寸 | 收录状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `attr_fire.png` | `fire` | 火属性 | `fire` | `20×20` | 已实拍收录 |
| `attr_ice.png` | `ice` | 寒气（水属性） | `ice` | `20×20` | 已实拍收录 |
| `attr_earth.png` | `earth` | 自然（木属性） | `wind` | `20×20` | 已实拍收录 |
| `attr_light.png` | `light` | 光明属性 | `light` | `20×20` | 已实拍收录 |
| `attr_dark.png` | `dark` | 黑暗属性 | `dark` | `20×20` | 已实拍收录 |

### 1.2 职业图标（6 张，前缀 `role_` — 全部已实拍收录）

| 文件名 | 模板键 (`icon_key`) | 中文职业名 | Check #12 标准输出值 (`required_role`) | 尺寸 | 收录状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `role_knight.png` | `knight` | 骑士 | `knight` | `20×20` | 已实拍收录 |
| `role_warrior.png` | `warrior` | 战士 | `warrior` | `20×20` | 已实拍收录 |
| `role_thief.png` | `thief` | 盗贼 | `assassin` | `20×20` | 已实拍收录 |
| `role_ranger.png` | `ranger` | 射手 | `ranger` | `20×20` | 已实拍收录 |
| `role_mage.png` | `mage` | 魔导士 | `mage` | `20×20` | 已实拍收录 |
| `role_soul_weaver.png` | `soul_weaver` | 精灵师 | `manauser` | `20×20` | 已实拍收录 |

### 1.3 待补图标清单

- 当前待补数量：**0 张**（5 属性 + 6 职业共 11 张全部已实拍收录；若未来游戏改版或新增职业/属性，按第 3 节流程重新标定替换）。

---

## 2. 裁剪尺寸与图像质量要求

1. **基准分辨率**：`1280×720`（国际服简体中文客户端无缩放原生截图）。
2. **模板尺寸**：紧密裁切图标主体，实屏标定为 `20×20` px（宽、高均小于等于对应槽位搜索 ROI 的 `32×32` px，留出 `±6px` 滑动窗口容差以抵抗微弱 UI 偏移，且与相邻槽位图标零重叠）。
3. **槽位图标位置**：5 个圆形槽位位于左上区（圆心 `x = 48 + i*76, y = 196`，间距 `76px`）；**职业图标位于圆槽左上角**（中心 `23 + i*76, 172`，相对偏移 `(0, 2, 32, 34)`），**属性图标位于圆槽右上角**（中心 `74 + i*76, 172`，相对偏移 `(48, 2, 80, 34)`）。前 3 槽（1×）仅单侧带限制图标（另一侧无图标表示该维度不限 `any`），后 2 槽（`X2`）双侧均带图标。
4. **图像格式**：8-bit 灰度无损 PNG（OpenCV 与纯标准库 PNG 解码矩阵逐像素一致）。严禁经由 JPEG 有损压缩或缩放插值转存。
5. **背景隔离**：全部从空槽/锁定槽采集，避免把英雄立绘、发光外圈或文字裁入模板。
6. **默认 ZNCC 门禁阈值**：
   - `min_score >= 0.78`（最高归一化互相关系数；实拍 6 座 30 槽最低真阳性 `0.8367`）
   - `min_margin >= 0.06`（最高分与次高分之差；实拍最低间隔 `0.0878`）
   - `no_icon_max_score < 0.55`（全 11 模板就绪且同槽另一侧已高分命中时，无图标侧最高误检仅 `0.4008`，安全判定为单侧无限制 `any`）
   - 缺失任意模板或置信度落在灰区（`0.55..0.78`）一律 Fail-Closed 返回 `None` 并标记 `MISSING_TEMPLATE` / `LOW_CONFIDENCE`。

---

## 3. 单线程真机采集与建库流程

### 步骤 A：从单张 1280×720 星座祝福截图导出原始槽位 ROI

使用只读截屏获取单张星座的祝福页面截图后，调用纯函数 `export_blessing_icon_crops(frame, out_dir)` 一次性切出 5 个槽位的属性与职业原始搜索 ROI（`slot_1_attr.png`..`slot_5_role.png`）：

```bash
python -c "
import sys
sys.path.insert(0, 'skills/weicoz-epic-seven/scripts')
import e7_fast_driver as fd
import screen_inspector as si

frame = fd.load_bgr_from_file('<path/to/blessing_1280x720.png>')
res = si.export_blessing_icon_crops(frame, './tmp_blessing_crops', prefix='c1_')
print(res['count'], 'crops exported to', res['out_dir'])
"
```

### 步骤 B：人工审核与紧裁入库

1. 打开 `./tmp_blessing_crops/` 中的 `c1_slot_1_attr.png`..`c1_slot_5_role.png`，核对图标位置是否落在 `32×32` 搜索 ROI 内（若 UI 改版偏移，同步调整 `BLESSING_SLOT_ICON_OFFSETS`）。
2. 将清晰无遮挡的图标主体紧裁为 `20×20` px 8-bit 灰度无损 PNG。
3. 按第 1 节命名规范（`attr_<key>.png` / `role_<key>.png`）复制至本目录（或自定义目录并设置 `E7_BLESSING_ICONS_DIR`）。

### 步骤 C：离线模板加载与校验命令

```bash
# 1. 检查 11 张模板是否全部就绪（0 加载错误、0 缺失键）
python -c "
import json, sys
sys.path.insert(0, 'skills/weicoz-epic-seven/scripts')
import screen_inspector as si

matcher = si.BlessingIconMatcher()
print(json.dumps(matcher.summary(), ensure_ascii=False, indent=2))
"

# 2. 对已采集的 1280x720 截图运行离线 5 槽图标 ZNCC 匹配核验
python -c "
import json, sys
sys.path.insert(0, 'skills/weicoz-epic-seven/scripts')
import e7_fast_driver as fd
import screen_inspector as si

frame = fd.load_bgr_from_file('<path/to/blessing_1280x720.png>')
matcher = si.BlessingIconMatcher()
for idx in range(5):
    print(idx + 1, json.dumps(matcher.match_slot(frame, idx), ensure_ascii=False))
"

# 3. 运行离线单元测试回归
cd skills/weicoz-epic-seven/scripts
python -m unittest -v test_screen_inspector
```
