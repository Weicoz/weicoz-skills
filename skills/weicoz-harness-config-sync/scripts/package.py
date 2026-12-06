#!/usr/bin/env python3
"""生成仅含配置和插件源码的跨平台迁移包；不连接或修改目标机器。"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tomllib
try:
    import yaml
except ImportError:
    yaml = None


def unique_mapping(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('配置存在重复字段，已停止打包')
        result[key] = value
    return result


class JsExpr(str):
    """YAML !!js 标量占位，仅用于凭据静态扫描，不执行表达式。"""


if yaml is not None:
    class UniqueLoader(yaml.SafeLoader):
        pass

    def yaml_mapping(loader, node):
        loader.flatten_mapping(node)
        return unique_mapping(loader.construct_pairs(node))

    def yaml_js_scalar(loader, node):
        if not isinstance(node, yaml.ScalarNode):
            raise yaml.constructor.ConstructorError(None, None, '!!js 仅支持标量表达式', node.start_mark)
        return JsExpr(loader.construct_scalar(node))

    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, yaml_mapping)
    UniqueLoader.add_constructor('tag:yaml.org,2002:js', yaml_js_scalar)

def secret_name(name):
    if not isinstance(name, str):
        return False
    normalized = re.sub(r'[^a-z0-9]', '', name.lower())
    return normalized.endswith(('apikey', 'accesstoken', 'authtoken', 'refreshtoken',
                                'clientsecret', 'bottoken', 'bearertoken', 'devicekey',
                                'password', 'passwd', 'secret', 'authorization', 'privatekey')) or normalized == 'token'


def embedded_credentials(data, suffix):
    """只返回是否发现凭据，不把值带入异常或报告。"""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return False
    suffix = suffix.lower()
    if suffix not in {'.json', '.toml', '.yaml', '.yml'}:
        return False
    def literal(value):
        if value is None or value == '':
            return False
        if isinstance(value, JsExpr):
            return not re.fullmatch(
                r'\s*process\.env\.[A-Za-z_]\w*(?:\s*(?:\?\?|\|\|)\s*(?:undefined|\'\'|""|null))?\s*', value)
        return not isinstance(value, str) or not re.fullmatch(
            r'(?:Bearer\s+)?(?:\$\{[A-Za-z_]\w*\}|\$[A-Za-z_]\w*|env:[A-Za-z_]\w*)', value)
    seen = set()
    def walk(value):
        if isinstance(value, (dict, list)):
            if id(value) in seen:
                return False
            seen.add(id(value))
        if isinstance(value, dict):
            return any((secret_name(k) and literal(v)) or walk(v) for k, v in value.items())
        if isinstance(value, list):
            return any(walk(v) for v in value)
        return isinstance(value, str) and bool(re.search(r'https?://[^/\s:@]+:[^/\s@]+@', value))
    if suffix == '.json':
        return walk(json.loads(text, object_pairs_hook=unique_mapping))
    if suffix == '.toml':
        return walk(tomllib.loads(text))
    if yaml is None:
        raise ValueError('YAML 配置扫描需要 PyYAML；先安装本 Skill 的 scripts/requirements.txt')
    try:
        return walk(yaml.load(text, Loader=UniqueLoader))
    except yaml.YAMLError:
        raise ValueError('YAML 配置格式无效，已停止打包') from None

CONFIG_FILES = (
    '.codex/config.toml', '.codex/auth.json', '.codex/hooks.json',
    '.codex/keybindings.json', '.codex/herdr-agent-state.sh',
    '.dsh/cordis.patch.yml', '.dsh/.credentials.yaml',
    '.hindsight/coding-agent.json',
    '.gemini/config/config.json', '.gemini/config/hooks.json',
    '.gemini/config/mcp_config.json', '.gemini/antigravity-cli/settings.json',
    '.kimi-code/config.toml', '.kimi-code/mcp.json',
)
CONFIG_DIRS = (
    '.codex/hooks', '.codex/rules', '.codex/prompts', '.codex/agents',
    '.codex/model-catalog-overrides', '.codex/plugins/cache',
    '.dsh/.agent-presets', '.dsh/bin',
    '.hindsight/coding-agents', '.skills-manager/hooks', '.quicktui/bin',
    '.gemini/config/hooks', '.gemini/config/plugins', '.gemini/config/rules',
    '.kimi-code/hooks', '.kimi-code/agents',
)
AUTH_FILES = {'.codex/auth.json', '.dsh/.credentials.yaml'}
PRIVATE_PREFIXES = ('.kimi-code/oauth', '.kimi-code/credentials', '.kimi-code/logs',
                    '.config/harness-notify/config.json',
                    '.gemini/brain', '.gemini/conversations', '.gemini/log', '.gemini/cache',
                    '.gemini/antigravity-browser-profile', '.gemini/google_accounts.json',
                    '.gemini/oauth_creds.json', '.gemini/antigravity-cli/antigravity-oauth-token')
EXCLUDED_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'venv',
                 'sessions', 'memories', 'memories_v2', 'generated_images',
                 'attachments', 'backups', 'migration-backups', 'automations'}


def excluded(name):
    return (name in EXCLUDED_DIRS or name == '.DS_Store' or name.startswith('.env')
            or name.endswith(('.log', '.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm', '.pem', '.key'))
            or re.search(r'(?i)(\.bak(?:-|\.|$)|-backup|\.backup)', name))


def safe_relative(name):
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name:
        raise ValueError('目标路径必须位于用户目录内')
    parts = [part.casefold() for part in p.parts]
    if any(part in EXCLUDED_DIRS | {'.ssh'} for part in parts):
        raise ValueError('路径包含个人数据或密钥目录')
    lower = str(p).casefold()
    if any(lower == item or lower.startswith(item + '/') for item in PRIVATE_PREFIXES) or parts[-1:] == ['history.jsonl']:
        raise ValueError('路径包含个人运行数据或设备登录状态')
    if not p.parts or parts[0] == '.claude' or str(p) == '.':
        raise ValueError('路径不属于本次迁移范围')
    standard_roots = {'.codex', '.dsh', '.gemini', '.kimi-code', '.agents', '.local', '.config',
                      '.zshrc', '.zshenv', '.zprofile', '.p10k.zsh'}
    if parts[0] in standard_roots and p.parts[0] != parts[0]:
        raise ValueError('配置根入口必须使用标准大小写')
    if any(part.endswith(('.', ' ')) or re.search(r'[\x00-\x1f]', part) or
           re.fullmatch(r'(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', part) for part in p.parts):
        raise ValueError('路径含非跨平台文件名')
    return p


def rewrite(data, source, target, replacements):
    # 二进制原样保留；原生依赖由目标端安装，不由本脚本复制。
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return data
    # 源用户目录可能有两种写法（软链前后）；两种都要改写。
    sources = source if isinstance(source, (list, tuple, set)) else [source]
    mapping = {**{str(item): target for item in sources}, **replacements}
    pattern = re.compile('|'.join(re.escape(old) for old in sorted(mapping, key=len, reverse=True)))
    return pattern.sub(lambda match: mapping[match.group()], text).encode('utf-8')


def portable_codex(text, platform, source=None, target=None):
    config = tomllib.loads(text)
    unavailable = []
    edits = []
    if platform != 'darwin':
        notify_match = re.search(r'(?m)^notify\s*=\s*\[.*\]\s*$', text)
        if notify_match:
            notify_str = notify_match.group()
            if 'SkyComputerUseClient' in notify_str and '--previous-notify' in notify_str:
                try:
                    raw_val = notify_str.split('=', 1)[1].strip()
                    arr = json.loads(raw_val)
                    if '--previous-notify' in arr:
                        idx = arr.index('--previous-notify')
                        inner = json.loads(arr[idx + 1])
                        inner = ['node' if ('node' in p and '.hermes' in p) else p for p in inner]
                        if source and target:
                            s_variants = {str(source), str(Path(source).resolve())}
                            for s in list(s_variants):
                                if s.startswith('/private/'):
                                    s_variants.add(s[len('/private'):])
                            for s in sorted(s_variants, key=len, reverse=True):
                                inner = [p.replace(s, target) for p in inner]
                        text = text[:notify_match.start()] + 'notify = ' + json.dumps(inner) + text[notify_match.end():]
                except Exception:
                    pass
        sections = list(re.finditer(r'(?m)^\[[^\n]+\]\s*$', text))
        for i, section in enumerate(sections):
            try:
                table = tomllib.loads(section.group()).get('mcp_servers', {})
            except tomllib.TOMLDecodeError:
                continue
            if len(table) != 1:
                continue
            name = next(iter(table))
            if any(table[name]):  # 子表（如 .env）不是服务入口。
                continue
            command = config.get('mcp_servers', {}).get(name, {}).get('command', '')
            if '.app/' not in command:
                continue
            end = sections[i + 1].start() if i + 1 < len(sections) else len(text)
            block = text[section.end():end]
            block = re.sub(r'(?m)^enabled\s*=.*\n?', '', block)
            edits.append((section.end(), end, '\nenabled = false' + block))
            unavailable.append({'mcp': name, 'reason': 'source desktop application requires macOS'})
        for start, end, block in reversed(edits):
            text = text[:start] + block + text[end:]
    return text, unavailable


def build(source, target, platform, output, shell=False, config=True, extras=(), include_auth=False,
          exclude_dsh_official_deepseek=False, skip_skills=False, source_id='default',
          device_id='default', overlays=(), keep=(), versions=None, revision=None):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', source_id) or not re.fullmatch(r'[A-Za-z0-9_.-]+', device_id):
        raise ValueError('配置源与设备 ID 只能包含字母、数字、点、横线和下划线')
    if revision is not None and not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', revision):
        raise ValueError('配置版本只能包含字母、数字、点、横线和下划线，最长 80 字符')
    versions = versions or {}
    if not isinstance(versions, dict) or any(k not in {'codex', 'dsh', 'agy', 'kimi'} or
            not isinstance(v, str) or not re.fullmatch(r'\d+\.\d+\.\d+[\w.+-]*', v) for k, v in versions.items()):
        raise ValueError('CLI 版本必须是 codex/dsh/agy/kimi 的版本号映射')
    keep = [str(safe_relative(p)) for p in keep]
    def kept(rel):
        return any(rel == p or rel.startswith(p + '/') for p in keep)
    source_raw = source.absolute()
    source = source.resolve()
    # 目标机器的用户目录可能经由软链访问（如 macOS /var → /private/var）；两种写法都要认。
    source_variants = {source, Path(os.path.normpath(source_raw))}
    output = output.resolve()
    if output.exists():
        raise ValueError('输出目录已存在；选择新的私有目录')
    output.mkdir(parents=True, mode=0o700)
    stage = output / 'payload'
    stage.mkdir(mode=0o700)
    replacements = {}
    local_plugins = {}
    destinations = {}
    def check_case(rel):
        for i in range(1, len(PurePosixPath(rel).parts) + 1):
            prefix = '/'.join(PurePosixPath(rel).parts[:i])
            previous = destinations.setdefault(prefix.casefold(), prefix)
            if previous != prefix:
                raise ValueError('目标路径存在大小写别名冲突')
    overlay_files = {}
    for overlay in overlays:
        folder = Path(overlay).resolve(strict=True)
        if not folder.is_dir():
            raise ValueError('覆盖层必须是目录')
        for item in folder.rglob('*'):
            if item.is_file():
                rel = str(safe_relative(item.relative_to(folder).as_posix()))
                overlay_files[rel] = item
    if config:
        for profile in ('web', 'web-safe', 'headless', 'dsh-tui', 'desktop'):
            pkg = source / '.dsh/profiles' / profile / 'package.json'
            if not pkg.exists():
                continue
            for name, value in json.loads(pkg.read_text()).get('dependencies', {}).items():
                if value.startswith(('link:', 'file:')):
                    candidate = Path(value.split(':', 1)[1])
                    src = (candidate if candidate.is_absolute() else pkg.parent / candidate).resolve()
                    if not src.is_dir():
                        raise ValueError(f'本地插件不存在: {name}')
                    rel = '.local/share/harness-config-sync/plugins/' + name.replace('/', '__')
                    replacements[str(src)] = target + '/' + rel
                    local_plugins[rel] = src

    def copy(src, rel, active=()):
        if not src.exists() or excluded(src.name):
            return
        rel = str(safe_relative(rel))
        check_case(rel)
        if kept(rel):
            return
        if rel.casefold() in AUTH_FILES and not include_auth:
            return
        if rel in overlay_files and src != overlay_files[rel]:
            return
        real = src.resolve()
        if real in active:
            raise ValueError('配置软链形成循环')
        if src.is_dir():
            for child in sorted(src.iterdir()):
                copy(child, rel + '/' + child.name, active + (real,))
        elif src.is_file():
            data = src.read_bytes()
            header_pattern = rb'(?m)^-----' + rb'BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----\r?\n[A-Za-z0-9+/=]{32,}'
            if re.search(header_pattern, data):
                raise ValueError(f'拒绝私钥正文: {rel}')
            has_credentials = embedded_credentials(data, Path(rel).suffix)
            if not include_auth and has_credentials:
                raise ValueError(f'配置含内嵌凭据，已停止打包：{rel}；使用目标覆盖层、--keep 或已授权的 --include-auth')
            dst = stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(rewrite(data, source_variants, target, replacements))
            dst.chmod(src.stat().st_mode & 0o777)

    links = {}
    unavailable = []
    if config:
        for rel in CONFIG_FILES + CONFIG_DIRS:
            if rel in AUTH_FILES and not include_auth:
                continue
            copy(source / rel, rel)
        for rel, src in local_plugins.items():
            copy(src, rel)
        # 每个 Harness 入口指向同一技能源；插件缓存软链在包内物化。
        # 目标机已有独立技能库时跳过技能正文，避免穿过目标端软链改写其技能仓。
        for root in () if skip_skills else ('.agents/skills', '.codex/skills', '.dsh/skills', '.kimi-code/skills'):
            folder = source / root
            if not folder.is_dir():
                continue
            for item in sorted(folder.iterdir()):
                if item.name.startswith('.') and item.name != '.system':
                    continue
                if not (item / 'SKILL.md').is_file() and item.name != '.system':
                    continue
                canonical = '.agents/skills/' + item.name
                if not (stage / canonical).exists():
                    copy(item, canonical)
                if root != '.agents/skills':
                    links[root + '/' + item.name] = canonical
        # Antigravity CLI 技能入口指向同一技能源；源端缺失的技能记录为不可用。
        agy_skills = source / '.gemini/config/skills'
        if agy_skills.is_dir():
            for item in sorted(agy_skills.iterdir()):
                canonical = '.agents/skills/' + item.name
                if (source / '.agents/skills' / item.name).is_dir() or (stage / canonical).exists():
                    links['.gemini/config/skills/' + item.name] = canonical
                else:
                    unavailable.append({'skill': item.name, 'harness': 'agy',
                                         'reason': '源端 .agents/skills 缺少该技能'})
        agy_local_skills = source / '.gemini/antigravity-cli/skills'
        if agy_local_skills.is_dir():
            for item in sorted(agy_local_skills.iterdir()):
                # 用未解析的链接目标判断：指向用户目录内的入口可按同一相对路径在目标重建。
                raw = os.readlink(item) if item.is_symlink() else None
                candidate = Path(os.path.normpath(item.parent / raw)) if raw else item
                matched = next((variant for variant in source_variants
                                if candidate == variant or variant in candidate.parents), None)
                if matched is None:
                    unavailable.append({'skill': item.name, 'harness': 'agy',
                                        'reason': '技能源不在用户目录内，需目标端自行安装'})
                    continue
                links['.gemini/antigravity-cli/skills/' + item.name] = str(candidate.relative_to(matched))
        for profile in ('web', 'web-safe', 'headless', 'dsh-tui', 'desktop'):
            for name in ('package.json', 'pnpm-lock.yaml', 'pnpm-workspace.yaml', 'cordis.yml', 'cordis.patch.yml'):
                rel = f'.dsh/profiles/{profile}/{name}'
                copy(source / rel, rel)
        # 全局 AGENTS 正文只有一个源；迁移后保留入口关系。
        for root in ('.agents', '.codex', '.dsh', '.gemini', '.kimi-code'):
            src = source / root / 'AGENTS.md'
            if src.exists():
                if not (stage / '.agents/AGENTS.md').exists():
                    copy(src, '.agents/AGENTS.md')
                if root != '.agents':
                    links[root + '/AGENTS.md'] = '.agents/AGENTS.md'
        cp = stage / '.codex/config.toml'
        if cp.exists():
            text, codex_unavailable = portable_codex(cp.read_text(), platform, source=source, target=target)
            unavailable.extend(codex_unavailable)
            cp.write_text(text)
            tomllib.loads(text)
        if exclude_dsh_official_deepseek:
            cred = stage / '.dsh/.credentials.yaml'
            if cred.exists():
                lines = [l for l in cred.read_text().splitlines() if not re.match(r'^\s*DEEPSEEK_API_KEY\s*:', l)]
                cred.write_text('\n'.join(lines) + '\n')
            for patch_file in (stage / '.dsh').rglob('*.patch.yml'):
                t = patch_file.read_text()
                if 'deepseek-official' in t:
                    t = re.sub(r'(?m)^\s*provider:\s*deepseek-official\s*$', '    provider: newapi', t)
                    patch_file.write_text(t)
        web_pkg = stage / '.dsh/profiles/web/package.json'
        if web_pkg.exists() and platform == 'linux':
            try:
                pkg_data = json.loads(web_pkg.read_text())
                vendor_names = [
                    '@smalltailqwq/dsh-client-ui-skin-maid-atelier',
                    'dsh-at-file',
                    'dsh-deep-whale',
                    'dsh-models-dev-reasoning',
                    'dsh-skin-manager',
                    'dsh-usage-stats',
                    'dsh-web'
                ]
                deps = pkg_data.get('dependencies', {})
                for vname in vendor_names:
                    if vname in deps and not deps[vname].startswith(('link:', 'file:')):
                        deps[vname] = f'link:{target}/.dsh/profiles/web/vendor/{vname}'
                web_pkg.write_text(json.dumps(pkg_data, ensure_ascii=False, indent=2) + '\n')
            except Exception:
                pass
        agy_config = stage / '.gemini/config/config.json'
        if agy_config.exists():
            data = json.loads(agy_config.read_text())
            user_settings = data.get('userSettings')
            if isinstance(user_settings, dict) and 'remoteControlHostname' in user_settings:
                user_settings.pop('remoteControlHostname')
                unavailable.append({'config': 'userSettings.remoteControlHostname',
                                    'reason': '远程控制主机名绑定源机器，目标使用自身主机名'})
            agy_config.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    for spec in extras:
        src, rel = spec.split('=', 1)
        copy(Path(src).expanduser(), rel)
    # shortcut: 覆盖层按整文件合并；同文件字段差异大量增加时再引入格式专用合并器。
    for rel, item in sorted(overlay_files.items()):
        copy(item, rel)
    if shell:
        allowed = {'PATH', 'ZSH', 'ZSH_CUSTOM', 'ZSH_THEME', 'EDITOR', 'VISUAL', 'LANG',
                   'MANPATH', 'HISTFILE', 'HISTSIZE', 'SAVEHIST', 'BUN_INSTALL', 'PNPM_HOME', 'HEADROOM_SH_DIR'}
        secret = re.compile(r'(?i)(API_?KEY|ACCESS_TOKEN|AUTH_TOKEN|SECRET|PASSWORD|PASSWD|PRIVATE_KEY|SSH_KEY|AUTHORIZATION|claude-env\.sh)')
        for name in ('.zshenv', '.zprofile', '.zshrc', '.p10k.zsh'):
            if kept(name):
                continue
            src = overlay_files.get(name, source / name)
            if not src.exists():
                continue
            result = []
            for line in src.read_text().splitlines():
                assignment = re.match(r'\s*export\s+(\w+)\s*=', line)
                if secret.search(line) or (assignment and assignment[1] not in allowed and not assignment[1].startswith('LC_')):
                    continue
                if '/opt/homebrew/' in line or '/Applications/' in line or '.x-cmd.root/X' in line:
                    continue
                result.append(line.replace(str(source), target))
            (stage / name).write_text('\n'.join(result) + '\n')
        for rel in ('.oh-my-zsh', '.autojump', '.zsh/completions', '.bun/_bun', 'File/sh'):
            copy(source / rel, rel)
        ze = stage / '.zshenv'
        data = ze.read_text() if ze.exists() else ''
        if not kept('.zshenv') and '.local/bin' not in data:
            ze.write_text(data + '\nexport PATH="$HOME/.local/bin:$PATH"\n')
    links = {p: v for p, v in links.items() if not kept(p)}
    if skip_skills:
        for root in ('.codex/skills', '.dsh/skills', '.kimi-code/skills'):
            folder = source / root
            if folder.is_dir():
                for item in sorted(folder.iterdir()):
                    if not kept(root + '/' + item.name):
                        links[root + '/' + item.name] = '.agents/skills/' + item.name
    for rel in links:
        check_case(rel)
        check_case(links[rel])
        if (stage / rel).is_file():
            raise ValueError(f'覆盖层与链接入口冲突：{rel}')
    manifest = {}
    for file in sorted(stage.rglob('*')):
        if file.is_file():
            rel = str(file.relative_to(stage))
            safe_relative(rel)
            manifest[rel] = {'sha256': hashlib.sha256(file.read_bytes()).hexdigest(), 'mode': file.stat().st_mode & 0o777}
    payload_id = hashlib.sha256(json.dumps({'files': manifest, 'links': links, 'keep': keep,
                                          'versions': versions or {}}, sort_keys=True).encode()).hexdigest()
    metadata = {'schema': 2, 'source_id': source_id, 'device_id': device_id, 'revision': revision or payload_id,
                'payload_id': payload_id,
                'versions': versions or {}, 'keep': keep,
                'files': manifest, 'links': links, 'platform': platform, 'target_home': target,
                'unavailable': unavailable, 'includes_personal_history': False,
                'includes_login_files': bool(config and include_auth)}
    (output / 'manifest.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
    (output / 'manifest.json').chmod(0o600)
    with tarfile.open(output / 'payload.tgz', 'w:gz') as archive:
        archive.add(stage, arcname='payload')
    (output / 'payload.tgz').chmod(0o600)
    for name in ('install.mjs', 'fixup-agy.mjs', 'check_links.py'):
        shutil.copyfile(Path(__file__).with_name(name), output / name)
    print(json.dumps({'files': len(manifest), 'links': len(links), 'unavailable': unavailable}))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-home', type=Path, default=Path.home())
    p.add_argument('--target-home', required=True)
    p.add_argument('--platform', choices=('linux', 'darwin', 'win32'), required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--source-id', required=True, help='唯一配置源 ID；后续同步保持不变')
    p.add_argument('--revision', required=True, help='公共配置版本；同批设备使用同一版本')
    p.add_argument('--device-id', required=True, help='目标设备 ID')
    p.add_argument('--overlay', action='append', default=[], help='按顺序覆盖的配置目录，后者优先')
    p.add_argument('--keep', action='append', default=[], help='保留目标相对路径及其子路径，不打包源文件')
    p.add_argument('--versions', type=Path, help='已盘点 CLI 版本 JSON：codex/dsh/agy/kimi')
    p.add_argument('--shell', action='store_true')
    p.add_argument('--shell-only', action='store_true')
    p.add_argument('--include-auth', action='store_true', help='用户已要求同步登录及模型凭据时使用')
    p.add_argument('--exclude-dsh-official-deepseek', action='store_true',
                   help='用户要求不同步 DSH 官方 DeepSeek 模型凭据与配置时使用')
    p.add_argument('--skip-skills', action='store_true',
                   help='目标机已有独立技能库时只同步配置，不复制技能正文')
    p.add_argument('--extra', action='append', default=[], metavar='SOURCE=HOME_RELATIVE_DEST')
    a = p.parse_args()
    try:
        build(a.source_home, a.target_home.replace('\\', '/').rstrip('/'), a.platform,
              a.output, a.shell or a.shell_only, not a.shell_only, a.extra, a.include_auth,
              a.exclude_dsh_official_deepseek, a.skip_skills, a.source_id, a.device_id,
              a.overlay, a.keep, json.loads(a.versions.read_text()) if a.versions else None, a.revision)
    except (ValueError, OSError) as error:
        p.exit(1, f'错误：{error}\n')


if __name__ == '__main__':
    main()

