"""Local reading assistant for weicoz-ui-style-flow. No subprocesses or network."""
import argparse
import hashlib
import json
import re
from pathlib import Path


# Separate requests before matching duties. A comma can also introduce a
# qualifier or a courtesy phrase, so it is never evidence of a second duty.
_BIE_COMPOUND = re.compile(
    r"(?<![这那此该])类别|识别|(?<!层)级别|辨别|(?<![这那每哪一两三四五六七八九十几多\d])个别"
    r"|(?<!部)分别|特别|(?<![热盲选])区别|差别|判别|鉴别|甄别"
    r"|(?<![用问致读续])性别|派别|国别|职别|班别|科别|(?<![钮件签标])组别|语别"
    r"|告别|离别|送别|辞别|诀别|临别|阔别|永别|久别"
    r"|别人|别的|别处|别样|别致|别称|别名|别号|别扭|别离|别馆|别墅|别册|别针|别具"
)
# After compounds are masked, either an object marker or a verb can
# introduce the veto. Never scan across the object looking for a verb.
_BIE_MODIFIERS = r"\s*(?:(?:再|重新|重|乱|瞎|先|去|随便|轻易|盲目|继续|额外|顺便|同时|一起|全|都)\s*)*"
_OBJECT_MARKER = r"[把给让对向将帮替为]"
_OBJECT_VETO = re.compile("别" + _BIE_MODIFIERS + _OBJECT_MARKER)
_BIE_NEG = (
    r"别(?=" + _BIE_MODIFIERS + r"(?:" + _OBJECT_MARKER
    + r"|做|改|修|查|检|调|动|碰|加|补|搞|弄|写|换|管|理|走|开|用|选|测|验|审|看|处理|考虑|涉及"
    r"|精修|优化|美化|审查|走查|审计|切换|增加|添加|新增|删除|移除|去掉|取消|开启|关闭|启用|禁用|保留"
    r"|设计|编排|实现|对接|联调|接入|触碰))"
)
_NEGATIVE = (
    r"不要|" + _BIE_NEG + r"|勿|禁止|无需|不需要|不用|不必|不做|不查|不改|(?<!点)不动|不修|不调|不碰"
    r"|不走|不再|不重|不涉及|不处理|不考虑|忽略|跳过|排除|免去|避免|免了|除外"
    r"|无(?=(?:操作|交互|点击|切换|按压|按钮|保存|图内)?(?:反馈|动效|动画))"
)
_DONE = r"(?:已经?|早就)(?:修好|修复|解决|处理完|完成|搞定)|(?:修复|处理)完毕|(?:已是|是|作为)背景"
_NON_NARROW_HEAD = (
    r"保留|保持|维持|沿用|在|于|影响|出现|复现|发生|存在|支持|触发|表现|生效|展示|显示|作用于"
)
_LIMIT = r"(?<!不)(?:只|仅)(?!用|允许|读|要|能|好|是|" + _NON_NARROW_HEAD + r")"
# A closed request ("只要…就行") has the same scope as "只…". Leave
# open conditions ("只要…就触发…") and reference requests intact.
_CLOSED_REQUEST = re.compile(
    r"(?<!不)([只仅])要([^。；;！？!?\n]*?)(?=(?:就行|就好|即可|就够|就可以)了?\s*(?:[，,。；;！？!?\n]|$))"
)
_FORWARD_LIST_LIMIT = re.compile(
    r"^[只仅]\s*(?:.{0,6}(?:以下|如下|下面|下列)"
    r"|(?:修复?|处理|解决|检查|查|调整?|改|做|验证|看)?\s*这?\s*[一二两三四五六七八九十几\d]+\s*"
    r"(?:项|处|个|点|件)(?:问题|任务|事项|事|内容|需求)?\s*[:：]?$)"
)
_ADDITION = r"同时|顺便|并且|另外|还要"
_BOUNDARY = re.compile(
    r"[，,。；;！？!?\n]+|(?<!别)(?=" + _ADDITION + r")|(?:但(?:是)?|改为)"
    r"|(?:和|与|以及|并|、)(?=\s*(?:补|加|修|查|做|改|处理|" + _NEGATIVE + r"))"
    r"|(?=" + _LIMIT + r")"
)
# In unpunctuated briefs, distinguish a new excluded object from a trailing
# veto ("反馈不用做"). Keep the latter attached to the object it cancels.
_TRAILING_ACTION = r"\s*(?:给我)?(?:再|重新)?(?:做|补|改|修复?|调整|处理|检查|优化|动|碰|加|换|管)?了?\s*$"
_VETO_START = re.compile(r"(?=(?:" + _NEGATIVE + r")(?!" + _TRAILING_ACTION + r"))")
_TRANSITION = re.compile(r"(?<=布局|选稿|精修|反馈|反向|热区|命中)(?=修(?!复完毕)|查|补|对接|联调|接入)")
_KEEP_TARGET = (
    r"(?:整页视觉|视觉|页面布局|布局|样式|配色|色彩|字体|风格"
    r"|(?:浅色|深色|亮色|暗色)?(?:主题|模式)|结构|排版|动效|动画|图标|品牌色|品牌|业务)"
)
_KEEP_RE = re.compile(
    r"(?:只|仅)?(?:保留|保持|维持)(?:现有|原有|当前|前端|界面|页面|网页|ui|的|\s)*" + _KEEP_TARGET
    + r"(?:(?:和|与|及|、)(?:现有|原有|当前|的|\s)*" + _KEEP_TARGET + r")*(?:不变|不动)?"
)
_INTERRUPT = r"反向|中断|打断|回跳|重播"
_PERFORMANCE = r"卡顿|掉帧"
_REVIEW = r"已有动效|已有动画|调校|改善动画|动效走查|improve-animations"
_MOTION_ISSUE = re.compile("|".join((_INTERRUPT, _PERFORMANCE, _REVIEW)))
_DIAGRAM = r"svg|图内|图例|示意图"
_FEEDBACK = r"操作反馈|按压|点击反馈|交互反馈|better-motion|图内反馈|保存反馈|切换反馈|按钮反馈|提交反馈"
_VOCAB_PAT = r"怎么称呼|叫什么|术语|描述动效|拆解.*(?:动效|动画)|(?:动画|动效).*拆解|animation-vocabulary"
_ACCESS_REFS = [
    ("命中|热区|触控|点不中|误触|点不到|点不动|点击区域", "hit-areas"),
    ("焦点|键盘|归焦", "focus-and-keyboard"),
    ("减弱动态|减少动态|减少动效|reduced.motion", "motion-and-zoom"),
    ("读屏|播报", "screen-readers"),
]
_ACCESS_PAT = "|".join([*(p for p, _ in _ACCESS_REFS), "无障碍|可访问性|better-accessibility"])
_ANIMATE_PAT = r"impeccable.*animate|整页动效|页面动效编排"
_EMIL_PAT = r"编排|节奏|连续性|转场|该不该动|动效决策|emil-design-eng|新增动画|新动效"


def _parts(masked):
    for clause in _BOUNDARY.split(masked):
        for phrase in _VETO_START.split(clause):
            # In "别给…补…" the verb completes the veto, even when the
            # object ends in a word that normally starts a new request.
            if _OBJECT_VETO.match(phrase):
                yield phrase
            else:
                yield from _TRANSITION.split(phrase)


def _scope(raw):
    """Retain active requests and remember exclusions that veto defaults."""
    def normalize_request(match):
        prefix, body = match.groups()
        if _has_duty([body]) and not re.match(r".{0,4}(?:参考|四站|方向|选稿|比稿)", body):
            return prefix + body.lstrip()
        return match.group()

    raw = _CLOSED_REQUEST.sub(normalize_request, raw)
    active = []
    suppress_default = False
    sentinel = "\ue000"
    while sentinel in raw:
        sentinel = chr(ord(sentinel) + 1)
    masked = _BIE_COMPOUND.sub(lambda m: m.group(0).replace("别", sentinel), raw)
    for part in _parts(masked):
        part = _KEEP_RE.sub("", part.strip()).strip()
        if not part:
            continue
        # A blanket UI exclusion is a stage constraint. A protected property
        # such as the layout only takes that property out of scope.
        if re.fullmatch(r"不[改动做碰]+\s*(?:前端|界面|ui)", part):
            active.append(part.replace(sentinel, "别"))
        elif re.search(_NEGATIVE + "|" + _DONE, part):
            if re.search("动效|动画|反馈|按压", part):
                suppress_default = True
        else:
            active.append(part.replace(sentinel, "别"))
    return active, suppress_default


def _requests_feedback(item):
    if re.search(_FEEDBACK, item):
        return True
    return bool(re.search(_DIAGRAM, item) and
                re.search("反馈|联动|动效|切换|状态变化|内部状态", item))


def _selected(item):
    # Technical designs and migration plans do not establish a UI selection.
    context = re.split(r"数据库|数据表|索引|接口|api|后端|后台服务|服务端|架构", item)[0]
    return re.search(
        r"已选.{0,12}(?:稿|方向|方案|[plsc]\d)"
        r"|沿用.{0,12}(?:稿|方案|方向|组合|设计|页)"
        r"|按选稿|按原稿|照稿", context)


_VISUAL_PAT = (
    r"页.*(?:优化|精修|很乱)|视觉评审|视觉优化|整页视觉|视觉审查|视觉走查|审查整页"
    r"|整页精修|视觉精修|精修整页|页面精修|impeccable|视觉层级|整页审查|整页美化"
    r"|整页优化|页面美化|页面审查|视觉审计"
)
_DETAIL_PAT = (
    r"(?:按钮|控件|步进器).*(?:过大|太大|太粗|太重)|控件过大|图标|控件比例"
    r"|视觉细节|视觉比例|边框|阴影|光学|better-ui|局部精修"
)


def _has_duty(parts):
    """Return True when the given clauses name at least one dispatchable UI duty."""
    joined = "，".join(parts)
    if not joined:
        return False
    if re.search(_VOCAB_PAT, joined) or re.search(_ACCESS_PAT, joined) or _MOTION_ISSUE.search(joined):
        return True
    if re.search(_ANIMATE_PAT, joined) or re.search(_EMIL_PAT, joined) or re.search("动效|动画|手感", joined):
        return True
    if re.search(_VISUAL_PAT, joined) or re.search(_DETAIL_PAT, joined):
        return True
    items = [item for part in parts for item in re.split(r"以及|和|与|、|并|及", part)]
    return any(_requests_feedback(item) for item in items)


def _duty_scope(clauses):
    """Keep a full list together. Counts without a list can refer back."""
    for i, part in enumerate(clauses):
        if not re.match(_LIMIT, part):
            continue
        if _has_duty([part]):
            return clauses[i:]
        if _FORWARD_LIST_LIMIT.match(part):
            # An aside ("顺便…") adds a duty to the preceding list and
            # cannot itself supply the list promised by a count.
            for following in clauses[i + 1:]:
                if re.match(_ADDITION, following):
                    break
                if _has_duty([following]):
                    return clauses[i + 1:]
    return clauses


def plan(task, stage="auto", executor="", enhance=False):
    """Use a scoped brief. A host can supply the known stage instead of guessing it."""
    raw = task.lower().replace("weicoz-ui-style-flow", "")
    clauses, suppress_default = _scope(raw)
    text = "，".join(clauses)

    def has(pattern):
        return bool(re.search(pattern, text))

    new_page = has(
        r"(?:设计|做|新建|搭建).{0,10}(?:网页|页|app|小程序|后台(?!接口|任务|服务|脚本|api|逻辑|数据|索引|进程)|原型|界面)"
    ) and not has("现有|已有|原有|现稿|精修|走查|审查|反向|命中|热区|反馈|只读")
    selected = any(_selected(part) for part in clauses)
    reference = has(r"(?:只|仅)(?:查|看|找|要|做).{0,4}(?:参考|四站|方向|选稿|比稿)|只给候选")
    ui = new_page or selected or reference or has(
        r"(?<![a-z])ui(?![a-z])|界面|网页|页面|前端|小程序|原型|后台设计|选稿|比稿|四站|视觉|动效|动画|转场|抽屉|弹窗"
        r"|按钮|热区|命中区域|(?:按钮|控件|点击|触控)命中|触控|点不中|误触|点不到|点不动|点击区域|控件|图标|图例|svg|键盘焦点|减弱动态|减少动态|减少动效|布局|页.*(?:设计|优化|精修|改版)"
        r"|操作反馈|交互反馈|保存反馈|点击反馈|切换反馈|图内反馈|按钮反馈|提交反馈|按压|首页|初始化引导|后台[^，。；;]{0,6}引导|无障碍|可访问性|整页"
        r"|impeccable|better-|emil-design-eng|animation-vocabulary|improve-animations")
    if stage == "auto":
        explicit_skip = has(
            r"(?:只|仅)(?:改|做|调整|修|写|优化)?(?:后端|后台(?:接口|任务|服务|脚本)|[^，。；;]{0,8}文案|数据库)"
            r"|纯后端|不[改动做碰]+\s*(?:前端|界面|(?<![a-z])ui(?![a-z]))|视频制作|动画短片"
        )
        if explicit_skip or not ui:
            stage = "skip"
        elif reference:
            stage = "reference"
        elif has(
            r"(?<!不)仅(?!" + _NON_NARROW_HEAD + r"|用|允许|读|要|能|好|是)"
            r"|(?<!不)只(?:调|修|改|做|看|查|验|处理|检查|验证)"
        ):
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

    # Stage and provider constraints use the whole brief.
    clauses = _duty_scope(clauses)
    text = "，".join(clauses)

    if has(_VOCAB_PAT):
        add("animation-vocabulary", "描述效果及分段，止于命名")
        return result

    checks = result["checks"]
    checks.extend(["motion", "regression"])
    if stage == "selected":
        checks.append("compare")
    svg = has(_DIAGRAM)
    if svg:
        checks.append("diagram")
    if has(r"后台(?!接口|任务|服务|脚本|api|逻辑|数据|索引|进程)|初始化|引导"):
        checks.append("onboarding")
    access = []
    for pattern, ref in _ACCESS_REFS:
        if has(pattern):
            access.append(ref + ".md")
    if access or has("无障碍|可访问性|better-accessibility"):
        add("better-accessibility", "先恢复可操作性和等价结果", access)
    items = [item for part in clauses for item in re.split(r"以及|和|与|、|并|及", part)]
    feedback = any(_requests_feedback(item) and not _MOTION_ISSUE.search(item) for item in items)
    if _MOTION_ISSUE.search(text):
        mode = "interrupt" if has(_INTERRUPT) else "performance" if has(_PERFORMANCE) else "review"
        add("improve-animations", "复现并调校已有过渡", [mode.upper()+".md", "RULES.md"], mode)
        if feedback:
            add("better-motion", "只接手另一控件的输入反馈", ["transitions.md"])
    elif has(_ANIMATE_PAT):
        add("impeccable", "整页运动层次", ["reference/animate.md", "reference/craft-floor.md"], "animate")
    elif has(_EMIL_PAT) or (only and only[1]=="emil" and feedback):
        add("emil-design-eng", "决定是否运动及进退节奏",
            ["RECIPES.md"] if has("抽屉|弹窗|按钮|页签") else [])
    elif feedback:
        add("better-motion", "输入后即时回应，结果单独回读", ["transitions.md"])
    elif has("动效|动画|手感") and not access:
        add("emil-design-eng", "按频率和距离决定动效")
    elif stage == "selected" and not access and not suppress_default and not has(_LIMIT + r"|静态|精修|审查|走查"):
        add("better-motion", "沿用选稿，补齐核心操作反馈", ["transitions.md"])

    visual = has(_VISUAL_PAT)
    detail = has(_DETAIL_PAT)
    if visual and not any(s["name"] == "impeccable" for s in result["steps"]):
        mode = ("audit" if has("审计|audit") else "polish" if has("精修|美化|优化|polish") else "critique")
        refs = ["reference/"+mode+".md"]
        if mode == "critique":
            refs.append("reference/critique-rubric.md")
        if has(r"后台(?!接口|任务|服务|脚本|api|逻辑|数据|索引|进程)|工作台"):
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
    exec_id = executor.strip().lower()
    valid_executor = (
        bool(exec_id)
        and exec_id not in {"unknown", "none", "null", "auto", "default"}
        and "frontend-design" not in exec_id
        and "style-flow" not in exec_id
        and bool(re.fullmatch(r"[a-z0-9][a-z0-9._:/-]{1,79}", exec_id))
    )
    if enhance and not only and (design or (stage == "selected" and not access)) and valid_executor:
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
    parser.add_argument("--enhance", action="store_true", help="当前设计确需视觉增强")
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
