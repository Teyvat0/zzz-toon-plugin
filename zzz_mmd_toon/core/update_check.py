# SPDX-License-Identifier: GPL-3.0-or-later
"""Non-blocking GitHub release update checker with mirror fallback."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import threading
import tomllib
import urllib.error
import urllib.request

REPO = 'Teyvat0/zzz-toon-plugin'
RELEASES_URL = f'https://github.com/{REPO}/releases'
GITHUB_LATEST_API = f'https://api.github.com/repos/{REPO}/releases/latest'
MIRROR_PACKAGES_API = f'https://data.jsdelivr.com/v1/packages/gh/{REPO}'
REQUEST_TIMEOUT = 4.0
STARTUP_DELAY = 1.5

_SEMVER_RE = re.compile(r'^[vV]?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$')
_ALLOWED_URL_PREFIX = f'https://github.com/{REPO}/releases'

_lock = threading.Lock()
_generation = 0
_timer_fn = None
_poll_timer_fn = None
_state = {
    'status': 'idle',  # idle | checking | up_to_date | update_available | offline | error
    'current': '',
    'latest': '',
    'url': RELEASES_URL,
    'source': '',
    'message': '',
    'dismissed': False,
}


def parse_stable_version(text):
    """接受三段正式版本和四段热修版本，忽略预发布标签。"""
    if not isinstance(text, str):
        return None
    match = _SEMVER_RE.fullmatch(text.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def format_version(version):
    if isinstance(version, (tuple, list)):
        return '.'.join(str(int(part)) for part in version)
    return str(version or '')


def safe_release_url(url, tag=''):
    """Only permit opening official GitHub release URLs for this repository."""
    if isinstance(url, str) and url.startswith(_ALLOWED_URL_PREFIX):
        return url
    if isinstance(tag, str) and parse_stable_version(tag):
        clean = tag.strip()
        if not clean.lower().startswith('v'):
            clean = 'v' + clean
        return f'{RELEASES_URL}/tag/{clean}'
    return f'{RELEASES_URL}/latest'


def _addon_package():
    return (__package__ or 'zzz_mmd_toon.core').rpartition('.')[0] or 'zzz_mmd_toon'


_UNSET = object()
_MANIFEST_VER_CACHE = _UNSET


def _manifest_version():
    global _MANIFEST_VER_CACHE
    if _MANIFEST_VER_CACHE is not _UNSET:
        return _MANIFEST_VER_CACHE
    manifest = Path(__file__).resolve().parents[1] / 'blender_manifest.toml'
    if not manifest.is_file():
        _MANIFEST_VER_CACHE = None
        return None
    try:
        data = tomllib.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    # Blender 扩展清单只允许三段主版本，第四段用 +N 表示。
    version = data.get('version')
    if isinstance(version, str):
        version = re.sub(r'\+(\d+)$', r'.\1', version)
    _MANIFEST_VER_CACHE = parse_stable_version(version)
    return _MANIFEST_VER_CACHE


def current_version():
    pkg = _addon_package()
    info = getattr(sys.modules.get(pkg), 'bl_info', None) or {}
    version = info.get('version')
    if isinstance(version, (tuple, list)) and len(version) in (3, 4):
        return tuple(int(x) for x in version)
    manifest_ver = _manifest_version()
    if manifest_ver is not None:
        return manifest_ver
    return (0, 0, 0)


def _fetch_json(url, timeout=REQUEST_TIMEOUT, *, user_agent='zzz-mmd-toon-updater'):
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': user_agent,
            'Accept': 'application/json',
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(256 * 1024)
    return json.loads(raw.decode('utf-8'))


def _query_github(timeout=REQUEST_TIMEOUT, *, fetcher=_fetch_json):
    data = fetcher(GITHUB_LATEST_API, timeout)
    if not isinstance(data, dict):
        raise ValueError('GitHub 返回格式无效')
    if data.get('draft') or data.get('prerelease'):
        raise ValueError('GitHub 最新条目不是正式版本')
    tag = str(data.get('tag_name') or '').strip()
    parsed = parse_stable_version(tag)
    if parsed is None:
        raise ValueError(f'无法解析版本号: {tag}')
    return {
        'version': parsed,
        'tag': tag,
        'url': safe_release_url(data.get('html_url'), tag),
        'source': 'GitHub',
    }


def _query_mirror(timeout=REQUEST_TIMEOUT, *, fetcher=_fetch_json):
    data = fetcher(MIRROR_PACKAGES_API, timeout)
    if not isinstance(data, dict) or not isinstance(data.get('versions'), list):
        raise ValueError('镜像源返回格式无效')
    best = None
    for item in data['versions']:
        ver_str = item.get('version') if isinstance(item, dict) else item
        parsed = parse_stable_version(ver_str)
        if parsed is not None and (best is None or parsed > best[0]):
            best = (parsed, str(ver_str).strip())
    if best is None:
        raise ValueError('镜像源未包含可解析的正式版本')
    parsed, tag = best
    return {
        'version': parsed,
        'tag': tag if tag.lower().startswith('v') else 'v' + tag,
        'url': safe_release_url('', tag),
        'source': '镜像源',
    }


def check_latest(local_version=None, *, timeout=REQUEST_TIMEOUT, fetcher=_fetch_json):
    """Query GitHub first; fall back to mirror on error/timeout; return status dict."""
    local = tuple(int(x) for x in (local_version or current_version()))
    if local <= (0, 0, 0):
        return {
            'status': 'error',
            'current': format_version(local),
            'latest': '',
            'url': RELEASES_URL,
            'source': '',
            'message': '无法读取当前插件版本号，已跳过更新检查',
        }
    local_text = format_version(local)
    errors = []
    remote = None
    for label, fn in (('GitHub', _query_github), ('镜像源', _query_mirror)):
        try:
            remote = fn(timeout, fetcher=fetcher)
            break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f'{label}: {exc}')
    if remote is None:
        return {
            'status': 'error',
            'current': local_text,
            'latest': '',
            'url': RELEASES_URL,
            'source': '',
            'message': '检查更新失败（GitHub 与镜像源均无法连接）',
            'detail': '；'.join(errors),
        }
    latest_text = format_version(remote['version'])
    if remote['version'] > local:
        return {
            'status': 'update_available',
            'current': local_text,
            'latest': latest_text,
            'url': remote['url'],
            'source': remote['source'],
            'message': f'发现新版本 v{latest_text}（当前 v{local_text}，经由{remote["source"]}）',
        }
    return {
        'status': 'up_to_date',
        'current': local_text,
        'latest': latest_text,
        'url': remote['url'],
        'source': remote['source'],
        'message': f'已是最新版本 v{local_text}（经由{remote["source"]}）',
    }


def get_state():
    with _lock:
        return dict(_state)


def dismiss():
    with _lock:
        _state['dismissed'] = True


def _tag_redraw():
    try:
        import bpy
    except ImportError:
        return None
    try:
        wm = getattr(bpy.context, 'window_manager', None)
        if wm is not None:
            for window in wm.windows:
                screen = getattr(window, 'screen', None)
                if screen is None:
                    continue
                for area in screen.areas:
                    if area.type in ('VIEW_3D', 'PREFERENCES'):
                        area.tag_redraw()
    except (AttributeError, ReferenceError, RuntimeError):
        pass
    return None


def _allow_online():
    try:
        import bpy
    except ImportError:
        return True
    return bool(getattr(bpy.app, 'online_access', True))


def _auto_check_enabled():
    try:
        import bpy
    except ImportError:
        return False
    pkg = _addon_package()
    addons = getattr(getattr(bpy.context, 'preferences', None), 'addons', None)
    addon = addons.get(pkg) if addons is not None else None
    prefs = getattr(addon, 'preferences', None) if addon is not None else None
    return bool(getattr(prefs, 'auto_check_updates', True))


def start_check(*, manual=False, timeout=REQUEST_TIMEOUT, fetcher=_fetch_json):
    """Launch an asynchronous background check; never blocks Blender UI."""
    if not _allow_online():
        with _lock:
            _state.update(
                status='offline',
                current=format_version(current_version()),
                latest='',
                url=RELEASES_URL,
                source='',
                message='Blender 已关闭「允许在线访问」，未联网检查更新',
                dismissed=False if manual else _state['dismissed'],
            )
        return False

    with _lock:
        if _state['status'] == 'checking':
            return False
        gen = _generation
        local = current_version()
        _state.update(
            status='checking',
            current=format_version(local),
            message='正在检查更新…',
            dismissed=False if manual else _state['dismissed'],
        )

    def _worker():
        try:
            result = check_latest(local, timeout=timeout, fetcher=fetcher)
        except Exception as exc:
            local_text = format_version(local)
            result = {
                'status': 'error',
                'current': local_text,
                'latest': '',
                'url': RELEASES_URL,
                'source': '',
                'message': f'检查更新失败（{type(exc).__name__}: {exc}）',
            }
        with _lock:
            if gen != _generation:
                return
            _state.update(
                status=result['status'],
                current=result['current'],
                latest=result['latest'],
                url=result['url'],
                source=result['source'],
                message=result['message'],
            )
            if manual:
                _state['dismissed'] = False

    _schedule_poll_redraw(gen)
    thread = threading.Thread(target=_worker, name='zzz-update-check', daemon=True)
    thread.start()
    return True


def _schedule_poll_redraw(gen):
    """仅在主线程注册短命轮询定时器，避免后台线程直接调用 bpy.app.timers。"""
    global _poll_timer_fn
    if threading.current_thread() is not threading.main_thread():
        return
    try:
        import bpy
    except ImportError:
        return
    timers = getattr(getattr(bpy, 'app', None), 'timers', None)
    if timers is None or getattr(bpy.app, 'background', False):
        return

    with _lock:
        previous = _poll_timer_fn

        def _poll():
            global _poll_timer_fn
            with _lock:
                if gen != _generation:
                    if _poll_timer_fn is _poll:
                        _poll_timer_fn = None
                    return None
                done = _state['status'] != 'checking'
                if done and _poll_timer_fn is _poll:
                    _poll_timer_fn = None
            if done:
                _tag_redraw()
                return None
            return 0.25

        _poll_timer_fn = _poll

    if previous is not None:
        try:
            if timers.is_registered(previous):
                timers.unregister(previous)
        except Exception:
            pass
    try:
        timers.register(_poll, first_interval=0.25)
    except Exception:
        with _lock:
            if _poll_timer_fn is _poll:
                _poll_timer_fn = None


def schedule_startup_check():
    """Schedule a one-shot delayed background check on GUI add-on startup."""
    global _timer_fn
    try:
        import bpy
    except ImportError:
        return False
    if getattr(bpy.app, 'background', False):
        return False

    with _lock:
        previous = _timer_fn
        gen = _generation

        def _fire():
            global _timer_fn
            with _lock:
                _timer_fn = None
                if gen != _generation:
                    return None
            if _auto_check_enabled() and _allow_online():
                start_check(manual=False)
            return None

        _timer_fn = _fire
    if previous is not None:
        try:
            if bpy.app.timers.is_registered(previous):
                bpy.app.timers.unregister(previous)
        except Exception:
            pass
    bpy.app.timers.register(_fire, first_interval=STARTUP_DELAY)
    return True


def reset():
    """Cancel pending timer and invalidate in-flight workers on unregister."""
    global _generation, _timer_fn, _poll_timer_fn
    with _lock:
        _generation += 1
        pending = _timer_fn
        pending_poll = _poll_timer_fn
        _timer_fn = None
        _poll_timer_fn = None
        _state.update(
            status='idle',
            current='',
            latest='',
            url=RELEASES_URL,
            source='',
            message='',
            dismissed=False,
        )
    for fn in (pending, pending_poll):
        if fn is not None:
            try:
                import bpy
                if bpy.app.timers.is_registered(fn):
                    bpy.app.timers.unregister(fn)
            except Exception:
                pass
