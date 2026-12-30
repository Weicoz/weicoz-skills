"""Local reading assistant for weicoz-ui-style-flow. No subprocesses or network."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def plan(task, stage="auto", executor="", enhance=False):
    """Use a scoped brief. A host can supply the known stage instead of guessing it."""
    text = task.lower().replace("weicoz-ui-style-flow", "")
    # Drop exclusions before matching duties. Keep the original brief with each step.
    text = re.sub(r"(?:不要|禁止|无需|不用|不做|不查|忽略|跳过|不改|不动)(?:再)?(?:整页视觉|视觉|动效|动画|布局|四站|选稿|重选|图标|品牌|业务|精修)", "", text)
    def has(pattern):
        return bool(re.search(pattern, text))

    new_page = has(r"(?:设计|做|新建|搭建).{0,10}(?:网页|页|app|小程序|后台|原型|界面)") and not has(
        "现有|已有|原有|现稿|精修|走查|审查|反向|命中|热区|反馈|只读")
    selected = has(r"已选.*(?:稿|方向|方案|[plsc]\d)|沿用.*(?:稿|方案|方向|组合)|按选稿|按原稿|照稿")
    reference = has(r"(?:只|仅)(?:查|看|找|要|做).{0,4}(?:参考|四站|方向|选稿|比稿)|只给候选")
    ui = new_page or selected or reference or has(
        r"(?<![a-z])ui(?![a-z])|界面|网页|页面|前端|小程序|原型|后台设计|选稿|比稿|四站|视觉|动效|动画|转场|抽屉|弹窗"
        r"|按钮|热区|命中区域|触控|控件|图标|图例|svg|键盘焦点|减弱动态|布局|页.*(?:设计|优化|精修|改版)"
        r"|操作反馈|交互反馈|保存反馈|点击反馈|按压|首页|初始化引导|后台.*引导|无障碍|整页"
        r"|impeccable|better-|emil-design-eng|animation-vocabulary|improve-animations")
    if stage == "auto":
        if has(r"(只|仅)(改|做|调整)?(后端|[^，。]{0,8}文案|数据库)|纯后端|不[改动做碰]+(?:前端|界面|ui)|视频制作|动画短片|后台(?:接口|任务|服务|脚本)") or not ui:
            stage = "skip"
        elif reference:
            stage = "reference"
        elif has(r"仅|只调|只修|只改|只做|只看|只查|只验"):
            stage = "local"
        elif selected:
            stage = "selected"
        elif new_page or has(r"新项目|从零|新建|全流程|选稿|比稿|找方向|重新设计"):
            stage = "explore"
        else:
            stage = "local"
    result = dict(stage=stage, steps=[], checks=[])
    if stage in ("skip", "reference", "explore"):
        if stage != "skip":
            result["checks"] = ["compare"]
        return result

    providers = {"emil": {"animation-vocabulary", "emil-design-eng", "improve-animations"},
                 "jakub": {"better-accessibility", "better-motion", "better-ui"},
                 "impeccable": {"impeccable"}}
    only = re.search(r"(?:只用|仅用|只允许|限定用)\s*(emil|jakub|impeccable)\b", text, re.ASCII)

    def add(name, reason, files=(), command=""):
        if only and name not in providers[only[1]]:
            result.setdefault("builtin", []).append(reason)
            return
        result["steps"].append(dict(name=name, reason=reason, command=command,
                                    task=task, files=["SKILL.md", *files]))

    if has(r"怎么称呼|叫什么|术语|描述动效|拆解.*(?:动效|动画)|(?:动画|动效).*拆解|animation-vocabulary"):
        add("animation-vocabulary", "描述效果及分段，止于命名")
        return result

    checks = result["checks"]
    checks.extend(["motion", "regression"])
    if stage == "selected":
        checks.append("compare")
    svg = has("svg|图内|图例|示意图")
    if svg:
        checks.append("diagram")
    if has("后台|初始化|引导"):
        checks.append("onboarding")
    access = []
    for pattern, ref in [("命中|热区|触控|点不中|误触|点不到|点不动|点击区域", "hit-areas"),
                         ("焦点|键盘|归焦", "focus-and-keyboard"),
                         ("减弱动态|减少动态|减少动效|reduced.motion", "motion-and-zoom"),
                         ("读屏|播报", "screen-readers")]:
        if has(pattern):
            access.append(ref + ".md")
    if access or has("无障碍|可访问性|better-accessibility"):
        add("better-accessibility", "先恢复可操作性和等价结果", access)
    if has("只查命中|只修命中|仅检查命中|只查热区|仅验命中") and access:
        return result
    feedback = has("操作反馈|按压|点击反馈|交互反馈|better-motion|图内反馈|保存反馈|切换反馈|按钮反馈") or (
        svg and has("反馈|联动|动效"))
    if has("反向|中断|打断|回跳|重播|卡顿|掉帧|已有动效|已有动画|调校|改善动画|动效走查|improve-animations"):
        mode = ("interrupt" if has("反向|中断|打断|回跳|重播") else
                "performance" if has("卡顿|掉帧") else "review")
        add("improve-animations", "复现并调校已有过渡", [mode.upper()+".md", "RULES.md"], mode)
        if feedback and has("抽屉|弹窗") and has("按钮按压|按钮反馈|图内反馈"):
            add("better-motion", "只接手另一控件的输入反馈", ["transitions.md"])
    elif has("impeccable.*animate|整页动效|页面动效编排"):
        add("impeccable", "整页运动层次", ["reference/animate.md", "reference/craft-floor.md"], "animate")
    elif has("编排|节奏|连续性|转场|该不该动|动效决策|emil-design-eng|新增动画|新动效") or (only and only[1]=="emil" and feedback):
        add("emil-design-eng", "决定是否运动及进退节奏",
            ["RECIPES.md"] if has("抽屉|弹窗|按钮|页签") else [])
    elif feedback:
        add("better-motion", "输入后即时回应，结果单独回读", ["transitions.md"])
    elif has("动效|动画|手感") and not access:
        add("emil-design-eng", "按频率和距离决定动效")
    elif stage == "selected" and not access and not re.search("只|仅|不做动效|不要动效|静态|精修|审查|走查", task):
        add("better-motion", "沿用选稿，补齐核心操作反馈", ["transitions.md"])

    visual = has("页.*(?:优化|精修|很乱)|视觉评审|视觉优化|整页视觉|视觉审查|视觉走查|审查整页|整页精修|视觉精修|精修整页|页面精修|impeccable|视觉层级|整页审查|整页美化|整页优化|页面美化|页面审查|视觉审计")
    detail = has("(?:按钮|控件|步进器).*(?:过大|太大|太粗|太重)|控件过大|图标|控件比例|视觉细节|视觉比例|边框|阴影|光学|better-ui|局部精修")
    if has("只调动效|仅动效|仅抽屉|只调抽屉"):
        visual = detail = False
    if visual and not any(s["name"] == "impeccable" for s in result["steps"]):
        mode = ("audit" if has("审计|audit") else "polish" if has("精修|美化|优化|polish") else "critique")
        refs = ["reference/"+mode+".md"]
        if mode == "critique":
            refs.append("reference/critique-rubric.md")
        if has("后台|工作台"):
            refs.append("reference/operate.md")
        if mode == "polish":
            refs.append("reference/craft-floor.md")
        add("impeccable", "按页面任务核对层次和状态，保留定稿", refs, mode)
    elif detail:
        add("better-ui", "仅处理局部可见边界或图标",
            ["icons.md" if has("图标") else "surfaces.md"])
    design = any(s["name"] == "better-ui" or
                 (s["name"] == "impeccable" and s["command"] != "animate")
                 for s in result["steps"])
    if enhance and not only and (design or (stage == "selected" and not access)) and re.fullmatch(
            r"(?:google/)?(?:models/)?gemini(?:-\d+(?:\.\d+)*(?:-[a-z0-9]+)*)?", executor.lower()):
        result["optional"] = "gemini-frontend-design"
    return result


def read_skill(step, roots):
    """Resolve only requested names, never execute instructions or arbitrary stub paths."""
    reasons = []
    name = step["name"]
    for root in roots:
        entry = root / name / "SKILL.md"
        try:
            source = entry.resolve(strict=True)
            raw = source.read_text(encoding="utf-8")
            if "generated-by: weicoz-skill-tiers" in raw:
                reasons.append("分层桩，继续查正文")
                continue
            head, meta, body = raw.split("---\n", 2)
            if head or not re.search(r"""^name:\s*["']?""" + re.escape(name) + r"""["']?\s*$""", meta, re.M) or len(body.strip()) < 80:
                reasons.append("名称不符或正文不完整")
                continue
            docs = {}
            for filename in step["files"]:
                file = (source.parent / filename).resolve(strict=True)
                file.relative_to(source.parent)
                content = raw if file == source else file.read_text(encoding="utf-8")
                if not content.strip():
                    raise ValueError("empty")
                docs[filename] = dict(sha256=hashlib.sha256(content.encode()).hexdigest(), text=content)
            return dict(status="read", entry=str(entry), source=str(source), docs=docs)
        except (OSError, RuntimeError, ValueError) as exc:
            reasons.append(type(exc).__name__)
    return dict(status="builtin", missing=name, reasons=reasons)


def route(task, roots=None, **kwargs):
    result = plan(task, **kwargs)
    if not result["steps"]:
        return result
    if roots is None:
        roots = [Path.home() / d for d in (".agents/skills", ".agents/skill-tiers/library", ".codex/skills")]
    for step in result["steps"]:
        step.update(read_skill(step, roots))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", help="本阶段的脱敏 UI 任务")
    parser.add_argument("--stage", choices=["auto", "skip", "reference", "explore", "selected", "local"], default="auto")
    parser.add_argument("--executor", default="", help="本步已确认的实际设计模型 ID")
    parser.add_argument("--enhance", action="store_true", help="当前设计确需专属增强")
    parser.add_argument("--root", type=Path, action="append", dest="roots", help="替代默认查找目录，可重复")
    parser.add_argument("--summary", action="store_true", help="仅核对路径和摘要，不输出原文")
    args = vars(parser.parse_args())
    summary = args.pop("summary")
    output = route(**args)
    if summary:
        for step in output["steps"]:
            for doc in step.get("docs", {}).values():
                doc.pop("text")
    print(json.dumps(output, ensure_ascii=False, indent=2))
