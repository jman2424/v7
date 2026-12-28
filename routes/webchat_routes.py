"""Public website chat: the /chat_ui iframe page, /widget.js embed script, /chat_api and voice transcription."""
from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
import hashlib
import inspect
import json
import logging
import os
import re
import secrets
from threading import Lock
import time
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from flask import Blueprint, Response, abort, current_app, g, jsonify, make_response, render_template, request, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from connectors.web_widget import parse_inbound, send_reply
from routes import get_container
from service.rate_limit import RateLimiter
from service.speech_transcription import SpeechTranscriptionError, transcribe_audio

# DB-backed analytics (same DB used by dashboard)
from service.analytics_db import log_error, log_message, log_navigation_click, upsert_lead_session

logger = logging.getLogger("WEB.Chat")
bp = Blueprint("webchat", __name__)


@bp.before_request
def _chat_request_started():
    if request.endpoint == 'webchat.chat_api':
        g.chat_started = g.get('request_started', time.monotonic())


@bp.after_request
def _chat_request_finished(response):
    if hasattr(g, 'chat_started'):
        from service.chat_diagnostics import emit
        emit('chat_http_finished', status_code=response.status_code,
             elapsed_ms=round((time.monotonic()-g.chat_started)*1000, 2))
    return response


_WIDGET_STYLES = {"midnight", "daylight", "minimal", "editorial", "neon", "warm", "glass", "studio", "soft", "bold"}
_WIDGET_CUSTOM_COLORS = ("background_color", "surface_color", "text_color", "bubble_color")
_WEB_AUDIO_BYTES = 4 * 1024 * 1024
_transcription_limit = RateLimiter(capacity=3, refill_per_sec=3 / 60)


def _public_widget_color(value: Any, default: str = "") -> str:
    return value.strip().upper() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()) else default


def _widget_foreground(background: str, preferred: str = "") -> str:
    """Keep launcher text readable for arbitrary brand colours."""
    def luminance(color: str) -> float:
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        channels = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return sum(value * weight for value, weight in zip(channels, (0.2126, 0.7152, 0.0722)))

    background_luminance = luminance(background)

    def contrast(color: str) -> float:
        foreground_luminance = luminance(color)
        return (max(background_luminance, foreground_luminance) + 0.05) / (min(background_luminance, foreground_luminance) + 0.05)

    if preferred and contrast(preferred) >= 4.5:
        return preferred
    return max(("#000000", "#FFFFFF"), key=contrast)


def _default_dynamic_theme(tenant: str) -> bool:
    if not tenant:
        return False
    from service import subscriptions
    return bool(subscriptions.internal_business(tenant))


def _same_brand_asset(first: str, second: str) -> bool:
    if not first or not second:
        return False
    p1 = urlsplit(first).path.rstrip("/").lower()
    p2 = urlsplit(second).path.rstrip("/").lower()
    if p1 == p2:
        return True
    v7_marks = {"/static/img/logo.svg", "/static/img/v7-icon.svg", "/static/img/v7-logo.svg", "/static/img/v7-mark.svg"}
    return p1 in v7_marks and p2 in v7_marks


def _public_widget_branding(branding: Dict[str, Any], tenant: str = "") -> Dict[str, Any]:
    """Keep tenant-managed widget values bounded before public rendering."""
    public = dict(branding)
    widget = branding.get("widget")
    widget = dict(widget) if isinstance(widget, dict) else {}
    title = widget.get("chat_title")
    title = title.strip() if isinstance(title, str) and len(title) <= 80 and not any(ord(character) < 32 for character in title) else "Sales Assistant"
    name = widget.get("assistant_name") or title
    name = name.strip() if isinstance(name, str) and len(name) <= 80 and not any(ord(character) < 32 for character in name) else "Sales Assistant"
    logo = widget.get("company_logo_url")
    if isinstance(logo, str) and len(logo) <= 500 and not any(
        character.isspace() or ord(character) < 32 for character in logo
    ) and "\\" not in logo:
        if logo.startswith("/"):
            logo = logo if not logo.startswith("//") else ""
        elif logo:
            try:
                parsed = urlsplit(logo)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.port == 0 or parsed.fragment:
                    logo = ""
            except ValueError:
                logo = ""
    else:
        logo = ""
    widget["chat_title"] = title or "Sales Assistant"
    widget["assistant_name"] = name or "Sales Assistant"
    widget["company_logo_url"] = logo
    avatar_val = str(widget.get("avatar") or "").strip()
    widget["show_header_brand_logo"] = bool(avatar_val and logo and not _same_brand_asset(avatar_val, logo))
    stored_style = widget.get("style")
    widget["style"] = stored_style if isinstance(stored_style, str) and stored_style in _WIDGET_STYLES else "midnight"
    widget["accent_color"] = _public_widget_color(widget.get("accent_color"), "#3EEA8C")
    raw_dyn = widget.get("dynamic_theme")
    widget["dynamic_theme"] = raw_dyn if isinstance(raw_dyn, bool) else _default_dynamic_theme(tenant)
    for field in _WIDGET_CUSTOM_COLORS:
        widget[field] = _public_widget_color(widget.get(field))
    public["widget"] = widget
    return public


def _embed_javascript(tenant: str, branding: Dict[str, Any]) -> str:
    stored_widget = branding.get("widget")
    stored_accent = _public_widget_color(stored_widget.get("accent_color")) if isinstance(stored_widget, dict) else ""
    branding = _public_widget_branding(branding, tenant=tenant)
    widget = branding.get("widget") if isinstance(branding, dict) else {}
    widget = widget if isinstance(widget, dict) else {}
    title = str(widget.get("assistant_name") or "Sales Assistant")
    logo = str(widget.get("company_logo_url") or "")
    style = str(widget.get("style") or "midnight")
    theme = branding.get("theme")
    theme = theme if isinstance(theme, dict) else {}
    primary = stored_accent or _public_widget_color(theme.get("primary_color"), "#0F9D58")
    on_primary = _widget_foreground(primary, "#102019")
    launcher_background = widget.get("surface_color") or {
        "daylight": "#FFFFFF", "minimal": "#FFFFFF", "editorial": "#F8F2E8",
        "neon": "#101322", "warm": "#493228", "glass": "#182634",
        "studio": "#FFFFFF", "soft": "#F1F8F5",
    }.get(style, primary)
    default_text = {
        "daylight": "#172033", "minimal": "#172033", "editorial": "#302B26",
        "neon": primary, "warm": "#FFFFFF", "glass": "#FFFFFF",
        "studio": "#172B26", "soft": "#172B26",
    }.get(style, on_primary)
    launcher_text = _widget_foreground(launcher_background, widget.get("text_color") or default_text)
    dynamic_theme = bool(widget.get("dynamic_theme", False))
    dark_launcher_bg = {
        "warm": "#2A1F1B", "editorial": "#25211A", "neon": "#101322", "glass": "#182634",
    }.get(style, "#16201C")
    dark_launcher_text = _widget_foreground(dark_launcher_bg, "#F1F6F3")
    dark_bg = {"warm": "#181311", "editorial": "#17140F", "neon": "#080C16", "glass": "#132844"}.get(style, "#0E1311")
    light_launcher_bg = {
        "warm": "#FFF8F1", "editorial": "#FFFDF7", "soft": "#F1F8F5",
    }.get(style, "#FFFFFF")
    light_launcher_text = _widget_foreground(light_launcher_bg, "#172B26")
    light_bg = {"warm": "#F7EEE6", "editorial": "#F5F0E6", "soft": "#EEF5F1"}.get(style, "#F4F6F5")
    config = json.dumps({"tenant": tenant, "title": title, "logo": logo, "style": style,
                         "primary": primary, "onPrimary": on_primary,
                         "launcherBackground": launcher_background, "launcherText": launcher_text,
                         "background": widget.get("background_color") or ("#0E1016" if style in {"midnight", "neon", "glass"} else "#FFFFFF"),
                         "dynamicTheme": dynamic_theme,
                         "darkLauncherBackground": dark_launcher_bg, "darkLauncherText": dark_launcher_text, "darkBackground": dark_bg,
                         "lightLauncherBackground": light_launcher_bg, "lightLauncherText": light_launcher_text, "lightBackground": light_bg})

    return f"""(function () {{
  var config = {config};
  var current = document.currentScript;
  var rootId = 'v7-widget-' + encodeURIComponent(config.tenant) + '-root';
  if (document.getElementById(rootId)) return;
  var host = new URL(current.src, window.location.href).origin;
  var mount = current.dataset.target ? document.querySelector(current.dataset.target) : null;
  var root = document.createElement('div');
  var launcher = document.createElement('button');
  var frame = document.createElement('iframe');
  var loadingPane = document.createElement('div');
  var loadingText = document.createElement('p');
  var retryButton = document.createElement('button');
  var ready = false;
  var loadId = 0;
  var loadingTimer = null;
  var preloadTimer = null;
  var frameId = 'v7-widget-' + Math.random().toString(36).slice(2);

  var darkPresets = {{midnight:true,neon:true,glass:true}};
  function hexIsDark(value) {{
    if (typeof value !== 'string' || !/^#[0-9a-fA-F]{{6}}$/.test(value)) return null;
    var r = parseInt(value.slice(1, 3), 16) / 255;
    var g = parseInt(value.slice(3, 5), 16) / 255;
    var b = parseInt(value.slice(5, 7), 16) / 255;
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) < 0.45;
  }}
  var bgDark = hexIsDark(config.background);
  var baseScheme = (bgDark === null ? Boolean(darkPresets[config.style || 'midnight']) : bgDark) ? 'dark' : 'light';
  var hostMedia = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function detectHostTheme() {{
    var docEl = document.documentElement;
    var bodyEl = document.body;
    var attrs = ['data-theme', 'data-bs-theme', 'data-color-mode'];
    for (var i = 0; i < attrs.length; i++) {{
      var v = (docEl && docEl.getAttribute(attrs[i])) || (bodyEl && bodyEl.getAttribute(attrs[i])) || '';
      v = String(v).toLowerCase();
      if (v === 'dark' || v === 'light') return v;
    }}
    var cls = ((docEl && docEl.className) || '') + ' ' + ((bodyEl && bodyEl.className) || '');
    if (/\\b(?:dark|theme-dark|dark-mode)\\b/i.test(cls)) return 'dark';
    if (/\\b(?:light|theme-light|light-mode)\\b/i.test(cls)) return 'light';
    return hostMedia && hostMedia.matches ? 'dark' : 'light';
  }}
  var widgetScheme = config.dynamicTheme ? detectHostTheme() : baseScheme;

  root.id = rootId;
  root.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:2147483000;font-family:system-ui,-apple-system,Segoe UI,sans-serif;color-scheme:' + widgetScheme + ';';
  launcher.type = 'button';
  launcher.setAttribute('aria-expanded', 'false');
  launcher.setAttribute('aria-controls', frameId);
  var launcherStyles = {{
    midnight: 'border-radius:14px;box-shadow:0 12px 32px rgba(15,23,42,.32);',
    daylight: 'border-radius:12px;background:#fff;color:#172033;border:2px solid ' + config.primary + ';box-shadow:0 8px 24px rgba(15,23,42,.14);',
    minimal: 'border-radius:3px;background:#fff;color:#172033;border:1px solid #9aa6b2;box-shadow:none;',
    editorial: 'border-radius:2px;background:#f8f2e8;color:#302b26;border:1px solid #c9bba5;font-family:Georgia,serif;box-shadow:0 6px 20px rgba(48,43,38,.18);',
    neon: 'border-radius:16px;background:#101322;color:' + config.primary + ';border:1px solid ' + config.primary + ';box-shadow:0 0 20px ' + config.primary + ';',
    warm: 'border-radius:28px;background:#493228;color:#fff;border:1px solid #a88161;box-shadow:0 8px 24px rgba(73,50,40,.25);',
    glass: 'border-radius:18px;background:rgba(24,38,52,.82);color:#fff;border:1px solid rgba(255,255,255,.48);backdrop-filter:blur(14px);box-shadow:0 12px 32px rgba(15,23,42,.24);',
    studio: 'border-radius:12px;border:1px solid ' + config.primary + ';box-shadow:0 8px 24px rgba(15,23,42,.12);',
    soft: 'border-radius:24px;border:1px solid ' + config.primary + ';box-shadow:0 8px 24px rgba(15,23,42,.10);',
    bold: 'border-radius:10px;border:2px solid ' + config.primary + ';box-shadow:4px 4px 0 rgba(15,23,42,.20);'
  }};
  launcher.style.cssText = 'display:inline-flex;align-items:center;gap:9px;border:0;background:' + config.primary + ';color:' + config.onPrimary + ';min-height:44px;padding:0 16px;font:600 14px system-ui,-apple-system,Segoe UI,sans-serif;cursor:pointer;color-scheme:' + widgetScheme + ';transition:background-color .22s ease,color .2s ease,border-color .2s ease;' + (launcherStyles[config.style] || launcherStyles.midnight);
  launcher.style.background = config.launcherBackground;
  launcher.style.color = config.launcherText;
  var launcherLogo = null;
  if (config.logo) {{
    var logo = document.createElement('img');
    logo.src = new URL(config.logo, host).href;
    logo.alt = '';
    logo.style.cssText = 'width:22px;height:22px;object-fit:contain;flex:none;border-radius:5px;box-sizing:border-box;';
    launcherLogo = logo;
    launcher.appendChild(logo);
  }}
  var launcherLabel = document.createElement('span');
  launcherLabel.textContent = config.title;
  launcher.appendChild(launcherLabel);
  launcher.style.touchAction = 'none';
  launcher.style.userSelect = 'none';
  launcher.title = 'Drag to move. Alt + arrow keys also move the widget.';
  launcher.setAttribute('aria-description', launcher.title);
  var drag = null;
  var suppressClick = false;
  var moved = false;
  function placeWidget(x, y) {{
    var bounds = root.getBoundingClientRect();
    var width = document.documentElement.clientWidth;
    var height = window.innerHeight;
    root.style.left = Math.max(0, Math.min(x, width - bounds.width)) + 'px';
    root.style.top = Math.max(0, Math.min(y, height - bounds.height)) + 'px';
    root.style.right = 'auto';
    root.style.bottom = 'auto';
    moved = true;
    sizeFrame();
  }}
  launcher.addEventListener('pointerdown', function (event) {{
    if (!event.isPrimary || event.button !== 0) return;
    var bounds = root.getBoundingClientRect();
    suppressClick = false;
    drag = {{id:event.pointerId, x:event.clientX, y:event.clientY, left:bounds.left, top:bounds.top, active:false}};
    launcher.setPointerCapture(event.pointerId);
  }});
  launcher.addEventListener('pointermove', function (event) {{
    if (!drag || event.pointerId !== drag.id) return;
    var dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!drag.active && Math.hypot(dx, dy) < 6) return;
    drag.active = true;
    frame.style.pointerEvents = 'none';
    placeWidget(drag.left + dx, drag.top + dy);
  }});
  function finishDrag(event) {{
    if (!drag || event.pointerId !== drag.id) return;
    suppressClick = drag.active;
    drag = null;
    frame.style.pointerEvents = '';
    if (launcher.hasPointerCapture(event.pointerId)) launcher.releasePointerCapture(event.pointerId);
  }}
  launcher.addEventListener('pointerup', finishDrag);
  launcher.addEventListener('pointercancel', finishDrag);
  launcher.addEventListener('lostpointercapture', finishDrag);
  launcher.addEventListener('keydown', function (event) {{
    var directions = {{ArrowLeft:[-24,0],ArrowRight:[24,0],ArrowUp:[0,-24],ArrowDown:[0,24]}};
    if (!event.altKey || !directions[event.key]) return;
    event.preventDefault();
    var bounds = root.getBoundingClientRect(), delta = directions[event.key];
    placeWidget(bounds.left + delta[0], bounds.top + delta[1]);
  }});
  frame.id = frameId;
  frame.title = config.title;
  frame.loading = 'lazy';
  frame.referrerPolicy = 'strict-origin-when-cross-origin';
  frame.setAttribute('sandbox', 'allow-scripts allow-forms allow-same-origin allow-popups allow-popups-to-escape-sandbox');
  frame.setAttribute('allow', 'microphone');
  var frameUrl = host + '/chat_ui?tenant=' + encodeURIComponent(config.tenant) + '&embed=1&preload=1';
  function prepareFrame() {{
    clearTimeout(preloadTimer);
    if (frame.hasAttribute('src')) return;
    frame.loading = 'eager';
    var themeParam = config.dynamicTheme ? ('&host_theme=' + encodeURIComponent(detectHostTheme())) : '';
    frame.src = frameUrl + themeParam + '&v7_load=' + (++loadId);
  }}
  function preloadFrame() {{
    if (document.hidden || current.dataset.preload === 'false'
        || (window.navigator && window.navigator.connection && window.navigator.connection.saveData)) return;
    prepareFrame();
  }}
  launcher.addEventListener('pointerenter', preloadFrame);
  launcher.addEventListener('focus', preloadFrame);
  launcher.addEventListener('touchstart', preloadFrame, {{passive:true}});
  var frameRadius = {{midnight:'16px',daylight:'12px',minimal:'3px',editorial:'2px',neon:'16px',warm:'24px',glass:'18px',studio:'12px',soft:'24px',bold:'10px'}};
  frame.style.cssText = 'display:none;position:absolute;right:0;bottom:56px;height:min(620px,calc(100vh - 104px));border:0;border-radius:' + (frameRadius[config.style] || '16px') + ';box-shadow:0 16px 42px rgba(15,23,42,.28);background:' + config.background + ';overflow:hidden;color-scheme:' + widgetScheme + ';';
  frame.style.visibility = 'hidden';
  loadingPane.style.cssText = 'display:none;position:absolute;right:0;bottom:56px;height:min(620px,calc(100vh - 104px));border-radius:' + (frameRadius[config.style] || '16px') + ';box-shadow:0 16px 42px rgba(15,23,42,.28);box-sizing:border-box;padding:24px;align-items:center;justify-content:center;flex-direction:column;gap:12px;text-align:center;background:' + config.launcherBackground + ';color:' + config.launcherText + ';color-scheme:' + widgetScheme + ';';
  loadingPane.setAttribute('role', 'status');
  loadingPane.setAttribute('aria-live', 'polite');
  var loadingTitle = document.createElement('strong');
  loadingTitle.textContent = config.title;
  loadingText.textContent = 'Loading chat…';
  loadingText.style.margin = '0';
  retryButton.type = 'button';
  retryButton.textContent = 'Try again';
  retryButton.hidden = true;
  retryButton.style.cssText = 'font:inherit;padding:10px 16px;border:1px solid currentColor;border-radius:8px;background:transparent;color:inherit;cursor:pointer;';
  loadingPane.appendChild(loadingTitle);
  loadingPane.appendChild(loadingText);
  loadingPane.appendChild(retryButton);
  function loadingFailed() {{
    if (ready || frame.style.display === 'none') return;
    clearTimeout(loadingTimer);
    loadingPane.setAttribute('aria-busy', 'false');
    loadingText.textContent = 'Chat is taking longer to open. Please try again.';
    retryButton.hidden = false;
  }}
  function showLoading() {{
    frame.style.visibility = 'hidden';
    loadingPane.style.display = 'flex';
    loadingPane.setAttribute('aria-busy', 'true');
    loadingText.textContent = 'Loading chat…';
    retryButton.hidden = true;
    clearTimeout(loadingTimer);
    loadingTimer = setTimeout(loadingFailed, 20000);
  }}
  retryButton.addEventListener('click', function () {{
    if (frame.style.display === 'none') return;
    showLoading();
    var themeParam = config.dynamicTheme ? ('&host_theme=' + encodeURIComponent(detectHostTheme())) : '';
    frame.src = frameUrl + themeParam + '&v7_load=' + (++loadId);
  }});
  frame.addEventListener('error', loadingFailed);
  function sizeFrame() {{
    // clientWidth excludes the scrollbar; leave the root's 20px gutter on both sides.
    frame.style.width = Math.max(0, Math.min(380, document.documentElement.clientWidth - 40)) + 'px';
    if (moved) {{
      var bounds = root.getBoundingClientRect();
      var width = parseFloat(frame.style.width);
      frame.style.right = 'auto';
      frame.style.left = Math.max(-bounds.left, Math.min(0, document.documentElement.clientWidth - bounds.left - width)) + 'px';
      var above = bounds.top - 12;
      var below = window.innerHeight - bounds.bottom - 12;
      var useAbove = above >= below;
      frame.style.bottom = useAbove ? (bounds.height + 12) + 'px' : 'auto';
      frame.style.top = useAbove ? 'auto' : (bounds.height + 12) + 'px';
      frame.style.height = Math.max(0, Math.min(620, useAbove ? above : below)) + 'px';
    }}
    ['width', 'height', 'left', 'right', 'top', 'bottom'].forEach(function (key) {{
      if (frame.style[key] !== undefined) loadingPane.style[key] = frame.style[key];
    }});
  }}
  sizeFrame();
  window.addEventListener('resize', function () {{
    if (!moved) {{ sizeFrame(); return; }}
    var bounds = root.getBoundingClientRect();
    placeWidget(bounds.left, bounds.top);
  }});
  var openKey = 'v7-widget-open:' + host + ':' + config.tenant;
  function rememberOpen(open) {{
    try {{
      if (open) sessionStorage.setItem(openKey, JSON.stringify({{open:true,expires:Date.now()+86400000}}));
      else sessionStorage.removeItem(openKey);
    }} catch (_) {{}}
  }}
  function openChat() {{
    sizeFrame();
    // Hidden lazy frames can remain on about:blank after becoming visible.
    // Opening before background preparation starts navigation immediately.
    frame.loading = 'eager';
    if (!ready) showLoading();
    prepareFrame();
    frame.style.display = 'block';
    if (ready && frame.contentWindow) frame.contentWindow.postMessage({{type:'V7_WIDGET_SHOW'}}, host);
    launcher.setAttribute('aria-expanded', 'true');
    rememberOpen(true);
  }}
  launcher.addEventListener('click', function () {{
    if (suppressClick) {{ suppressClick = false; return; }}
    if (frame.style.display !== 'none') closeChat();
    else openChat();
  }});
  function closeChat(focus) {{
    if (frame.contentWindow) frame.contentWindow.postMessage({{type: 'V7_WIDGET_HIDE'}}, host);
    clearTimeout(loadingTimer);
    frame.style.display = 'none';
    loadingPane.style.display = 'none';
    launcher.setAttribute('aria-expanded', 'false');
    rememberOpen(false);
    if (focus !== false) launcher.focus();
  }}
  root.addEventListener('keydown', function (event) {{
    if (event.key === 'Escape') closeChat();
  }});
  function syncHostTheme() {{
    if (!config.dynamicTheme) return;
    var active = detectHostTheme();
    widgetScheme = active;
    var matchesBase = active === baseScheme;
    var lBg = matchesBase ? config.launcherBackground : (active === 'dark' ? config.darkLauncherBackground : config.lightLauncherBackground);
    var lText = matchesBase ? config.launcherText : (active === 'dark' ? config.darkLauncherText : config.lightLauncherText);
    var fBg = matchesBase ? config.background : (active === 'dark' ? config.darkBackground : config.lightBackground);
    root.style.colorScheme = active;
    launcher.style.colorScheme = active;
    launcher.style.background = lBg;
    launcher.style.color = lText;
    launcher.style.borderColor = matchesBase ? config.primary : (active === 'dark' ? '#2c5545' : config.primary);
    if (launcherLogo) {{
      launcherLogo.style.background = active === 'dark' ? '#ffffff' : 'transparent';
      launcherLogo.style.padding = active === 'dark' ? '2px' : '0';
    }}
    frame.style.colorScheme = active;
    frame.style.background = fBg;
    frame.style.border = active === 'dark' ? '1px solid #263932' : '0';
    loadingPane.style.colorScheme = active;
    loadingPane.style.background = lBg;
    loadingPane.style.color = lText;
    if (ready && frame.contentWindow) {{
      frame.contentWindow.postMessage({{type: 'V7_HOST_THEME', theme: active}}, host);
    }}
  }}
  if (config.dynamicTheme) {{
    syncHostTheme();
    if (typeof MutationObserver === 'function') {{
      var themeObserver = new MutationObserver(syncHostTheme);
      var watchOpts = {{attributes: true, attributeFilter: ['data-theme', 'data-bs-theme', 'data-color-mode', 'class']}};
      themeObserver.observe(document.documentElement, watchOpts);
      if (document.body) themeObserver.observe(document.body, watchOpts);
    }}
    if (hostMedia && hostMedia.addEventListener) hostMedia.addEventListener('change', syncHostTheme);
  }}
  window.addEventListener('message', function (event) {{
    if (event.origin !== host || event.source !== frame.contentWindow || !event.data) return;
    if (event.data.type === 'V7_WIDGET_READY' && frame.hasAttribute('src') && event.data.loadId === String(loadId)) {{
      ready = true;
      clearTimeout(loadingTimer);
      frame.style.visibility = 'visible';
      loadingPane.style.display = 'none';
      loadingPane.setAttribute('aria-busy', 'false');
      syncHostTheme();
      retryButton.hidden = true;
      if (frame.style.display !== 'none') frame.contentWindow.postMessage({{type:'V7_WIDGET_SHOW'}}, host);
    }} else if (event.data.type === 'V7_WIDGET_CLOSE') closeChat();
  }});
  root.appendChild(frame);
  root.appendChild(launcher);
  root.appendChild(loadingPane);
  (mount || document.body).appendChild(root);
  // Warm only the interface, never a model call or business action. Give the
  // host page a head start, and leave background/data-saving visitors alone.
  preloadTimer = setTimeout(preloadFrame, 1200);
  function restoreOpenState() {{
    try {{
      var savedOpen = JSON.parse(sessionStorage.getItem(openKey) || 'null');
      if (savedOpen && savedOpen.open === true && savedOpen.expires > Date.now()
          && savedOpen.expires <= Date.now()+86400000) openChat();
      else if (frame.style.display !== 'none') closeChat(false);
    }} catch (_) {{}}
  }}
  restoreOpenState();
  window.addEventListener('pageshow', function (event) {{ if (event.persisted) restoreOpenState(); }});
}})();
"""



def _public_agent_payload(result: Dict[str, Any]) -> Dict[str, list[str]]:
    """Expose only bounded UI suggestions, never handler facts or customer data."""
    agent = result.get("agent") if isinstance(result.get("agent"), dict) else {}
    ui = result.get("ui") if isinstance(result.get("ui"), dict) else {}
    candidates = agent.get("suggested_replies") or ui.get("suggested_replies") or []
    if not isinstance(candidates, list):
        return {}

    suggestions: list[str] = []
    for item in candidates:
        value = str(item or "").strip()
        if value and len(value) <= 120 and value not in suggestions:
            suggestions.append(value)
        if len(suggestions) == 3:
            break
    return {"suggested_replies": suggestions} if suggestions else {}


def _sign_navigation_actions(actions: list[dict[str, str]], *, tenant: str = "", session_id: str = "",
                             message_id: str = "") -> list[dict[str, str]]:
    if not (tenant and session_id and message_id):
        return actions
    signed: list[dict[str, str]] = []
    for index, item in enumerate(actions):
        if item.get('type') == 'navigate' and 'click_token' not in item and item.get('url') and item.get('label'):
            copy = dict(item)
            copy['click_token'] = _navigation_signer().dumps({
                'tenant': tenant, 'session_id': session_id, 'label': item['label'], 'url': item['url'],
                'event_id': f'{message_id}:navigation:{index}',
            })
            signed.append(copy)
        else:
            signed.append(item)
    return signed


def _public_action_payload(result: Dict[str, Any], *, tenant: str = "", session_id: str = "",
                           message_id: str = "") -> list[dict[str, str]]:
    actions = result.get("actions")
    if not isinstance(actions, list):
        return []
    labels = {"consultation": "Book consultation", "quote": "Request quote", "callback": "Request callback"}
    selected: list[dict[str, str]] = []
    for action in actions[:3]:
        action_type = action.get("type") if isinstance(action, dict) else None
        if action_type == 'navigate':
            from service.website_destinations import validate
            try:
                row = validate([{'id': 'navigation', 'label': action.get('label'), 'url': action.get('url')}])[0]
            except ValueError:
                continue
            public = {'type': 'navigate', 'label': row['label'], 'url': row['url']}
            if tenant and session_id and message_id:
                public['click_token'] = _navigation_signer().dumps({
                    'tenant': tenant, 'session_id': session_id, 'label': row['label'], 'url': row['url'],
                    'event_id': f'{message_id}:navigation:{len(selected)}',
                })
            selected.append(public)
            continue
        if action_type in labels and not any(item["type"] == action_type for item in selected):
            selected.append({"type": action_type, "label": labels[action_type]})
    return selected



def _web_booking_actions(storage, tenant, result, actions, question=''):
    """Offer the configured booking page without claiming that a booking was made."""
    from service.channel_intelligence import wants_booking
    from service.conversion_actions import booking_url

    if not wants_booking(result, question):
        return actions
    url = booking_url(storage, tenant)
    if not url or any(item.get('url') == url for item in actions):
        return actions
    return ([{'type': 'navigate', 'label': 'Book here', 'url': url}] + list(actions))[:3]


def _web_team_actions(storage, tenant, result, actions):
    """Add the configured team route without submitting anything for the visitor."""
    from service.channel_intelligence import needs_team
    from service.conversion_actions import ActionError, team_support_url

    if not needs_team(result):
        return actions
    url = team_support_url(storage, tenant)
    if url:
        return ([{'type': 'navigate', 'label': 'Contact the team', 'url': url}]
                + [item for item in actions if item.get('url') != url])[:3]
    if any(item['type'] == 'callback' for item in actions):
        return actions
    from service.agent_modules import effective_actions
    try:
        enabled = effective_actions(storage, tenant)['callback']['enabled']
    except ActionError:
        enabled = False
    return ([{'type': 'callback', 'label': 'Request callback'}] + actions)[:3] if enabled else actions


def _unavailable_notice(tenant, container=None):
    """The contact wording for an existing business whose assistant is off, else None."""
    from service.tenant_access import activation, unavailable_notice
    if container is None:
        try:
            container = get_container().for_tenant(tenant)
        except (ValueError, FileNotFoundError):
            return None
    from service.service_controls import blocked
    if activation(container.settings.BUSINESS_KEY)['active'] and not blocked(container.settings.BUSINESS_KEY, 'web'):
        return None
    return unavailable_notice(container.business_profile)


def _tenant_container(tenant):
    try:
        container = get_container().for_tenant(tenant)
        notice = _unavailable_notice(tenant, container)
        if notice:
            response = jsonify(error="business_awaiting_activation", message=notice)
            response.status_code = 403
            abort(response)
        return container
    except (ValueError, FileNotFoundError):
        response = jsonify(error="unknown_tenant")
        response.status_code = 404
        abort(response)


def _branding(c):
    try:
        data = c.storage.read_json(c.settings.BUSINESS_KEY, "branding.json")
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _check_origin(c):
    origin = request.headers.get("Origin")
    if origin is None:
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            response = jsonify(error="origin_forbidden")
            response.status_code = 403
            abort(response)
        return
    from connectors.web_widget import allowed_origins_from_branding
    branding = _branding(c)
    allowed = allowed_origins_from_branding(branding)
    if isinstance(branding.get("allowed_origins"), list):
        allowed = list(set(allowed + [origin for origin in branding["allowed_origins"] if isinstance(origin, str)]))
    if not isinstance(allowed, list):
        allowed = []
    # The public origin is configuration, not a caller-controlled Host header.
    configured_url = urlsplit(c.settings.BASE_URL)
    same_origin = f"{configured_url.scheme}://{configured_url.netloc}"
    request_url = urlsplit(request.host_url)
    loopback_names = {"localhost", "127.0.0.1", "::1"}
    local_preview_origin = (
        configured_url.hostname in loopback_names
        and request_url.hostname in loopback_names
        and origin == request.host_url.rstrip("/")
    )
    if origin != same_origin and not local_preview_origin and origin not in allowed:
        response = jsonify(error="origin_forbidden")
        response.status_code = 403
        abort(response)


def _cors(resp):
    origin = request.headers.get("Origin")
    if origin:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="web-conversation-v1")


def _transcription_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="web-transcription-v1")


def _navigation_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="web-navigation-click-v1")


@bp.route("/chat/navigation-click", methods=["POST", "OPTIONS"])
def navigation_click():
    """Record a browser-reported click on an issued button, without an AI call."""
    data = request.get_json(silent=True) if request.method == "POST" else request.args
    if not isinstance(data, dict) and request.method == "POST":
        return jsonify(error="json_object_required"), 400
    tenant = data.get("tenant") or get_container().settings.BUSINESS_KEY
    if not isinstance(tenant, str):
        return jsonify(error="invalid_tenant"), 400
    c = _tenant_container(tenant)
    tenant = c.settings.BUSINESS_KEY
    _check_origin(c)
    if request.method == "OPTIONS":
        return _cors(make_response("", 204))
    token, proof = data.get("conversation_token"), data.get("click_token")
    if not isinstance(token, str) or not token or len(token) > 2048:
        return _cors(jsonify(error="invalid_conversation")), 403
    if not isinstance(proof, str) or not proof or len(proof) > 8192:
        return _cors(jsonify(error="invalid_navigation_click")), 403
    try:
        identity = _signer().loads(token, max_age=86400)
        issued = _navigation_signer().loads(proof, max_age=86400)
    except (BadSignature, SignatureExpired):
        return _cors(jsonify(error="navigation_click_expired")), 403
    if (not isinstance(identity, dict) or not isinstance(issued, dict)
            or identity.get("tenant") != tenant or issued.get("tenant") != tenant
            or not isinstance(identity.get("id"), str)
            or issued.get("session_id") != identity["id"]
            or not isinstance(issued.get("event_id"), str)
            or not 1 <= len(issued["event_id"]) <= 300):
        return _cors(jsonify(error="invalid_navigation_click")), 403
    from service.website_destinations import validate
    try:
        destination = validate([{'id': 'clicked', 'label': issued.get('label'), 'url': issued.get('url')}])[0]
    except ValueError:
        return _cors(jsonify(error="invalid_navigation_click")), 403
    try:
        log_navigation_click(tenant=tenant, session_id=identity["id"], label=destination["label"],
                             url=destination["url"], event_id=issued["event_id"])
    except Exception:
        logger.warning("WEB: navigation click storage unavailable")
        return _cors(jsonify(error="click_tracking_unavailable")), 503
    return _cors(jsonify(ok=True))


# ---------------------------------------------------------------------
# Handler access
# ---------------------------------------------------------------------
def _get_handler(container):
    """
    We only use a handler that is already correctly wired into your container.
    If container.handler is missing, that is a deployment/wiring problem and should be fixed there,
    not hidden here.
    """
    h = getattr(container, "handler", None) or getattr(container, "message_handler", None)
    if h is None:
        logger.error("WEB: container.handler missing (no MessageHandler wired).")
    return h


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------
def _lead_id_from_session(session_id: str) -> str:
    sid = (session_id or "web_unknown").strip() or "web_unknown"
    return f"web:{sid}"


def _extract_store_from_result(result: dict) -> Optional[str]:
    if not isinstance(result, dict):
        return None

    store = result.get("store")
    if isinstance(store, str) and store.strip():
        return store.strip()

    entities = result.get("entities") or {}
    if isinstance(entities, dict):
        for k in ("store", "branch", "location", "nearest_store", "nearest_branch"):
            v = entities.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, dict):
                name = v.get("name") or v.get("title")
                if isinstance(name, str) and name.strip():
                    return name.strip()

    meta = result.get("meta") or {}
    if isinstance(meta, dict):
        v = meta.get("store") or meta.get("branch") or meta.get("location")
        if isinstance(v, str) and v.strip():
            return v.strip()

    return None


def _is_fallback_result(result: dict, intent: str) -> bool:
    if not isinstance(result, dict):
        return False

    for k in ("is_fallback", "fallback", "did_fallback"):
        if result.get(k) is True:
            return True

    bad_intents = {
        "unknown",
        "fallback",
        "default",
        "clarify",
        "needs_clarification",
        "no_match",
        "system_fallback",
    }
    if (intent or "").strip().lower() in bad_intents:
        return True

    conf = result.get("confidence")
    try:
        if conf is not None and float(conf) < 0.35:
            return True
    except Exception:
        pass

    return False


def _extract_message_id(ev: dict) -> str:
    """
    Stable id per user message so analytics can dedupe retried POSTs.
    Accepts widget variants.
    """
    if not isinstance(ev, dict):
        return ""
    meta = ev.get("metadata") or {}
    if not isinstance(meta, dict):
        meta = {}

    for k in ("message_id", "client_message_id", "id", "mid"):
        v = ev.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        v = meta.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()

    return ""


# ---------------------------------------------------------------------
# Analytics safe-call (NO silent drop)
# - If analytics_db doesn't support message_id yet, we auto-drop the kwarg.
# - If it fails, we LOG the failure so you can actually fix it.
# ---------------------------------------------------------------------
_EMBED_SCRIPT_CACHE: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()
_EMBED_ACTIVITY_SEEN: OrderedDict[tuple[str, str, int], bool] = OrderedDict()
_EMBED_CACHE_LOCK = Lock()
_MAX_EMBED_CACHE = 64
_MAX_EMBED_SEEN = 512


def _cached_embed_javascript(tenant: str, branding: Dict[str, Any]) -> tuple[str, str]:
    """Memoize rendered widget bootstrap JS and strong ETag by tenant + branding digest."""
    digest = hashlib.sha256(json.dumps(branding, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:24]
    key = (tenant, digest)
    with _EMBED_CACHE_LOCK:
        hit = _EMBED_SCRIPT_CACHE.get(key)
        if hit is not None:
            _EMBED_SCRIPT_CACHE.move_to_end(key)
            return hit
    script = _embed_javascript(tenant, branding)
    etag = '"' + hashlib.sha256(script.encode("utf-8")).hexdigest()[:24] + '"'
    with _EMBED_CACHE_LOCK:
        _EMBED_SCRIPT_CACHE[key] = (script, etag)
        _EMBED_SCRIPT_CACHE.move_to_end(key)
        while len(_EMBED_SCRIPT_CACHE) > _MAX_EMBED_CACHE:
            _EMBED_SCRIPT_CACHE.popitem(last=False)
    return script, etag


def _should_record_embed_hit(storage_root: str, tenant: str, hour_bucket: int) -> bool:
    """Write the hourly script_requested DB milestone once per tenant/hour per process."""
    key = (storage_root, tenant, hour_bucket)
    with _EMBED_CACHE_LOCK:
        if key in _EMBED_ACTIVITY_SEEN:
            _EMBED_ACTIVITY_SEEN.move_to_end(key)
            return False
        _EMBED_ACTIVITY_SEEN[key] = True
        while len(_EMBED_ACTIVITY_SEEN) > _MAX_EMBED_SEEN:
            _EMBED_ACTIVITY_SEEN.popitem(last=False)
        return True


@lru_cache(maxsize=32)
def _callable_params(fn) -> frozenset[str] | None:
    try:
        return frozenset(inspect.signature(fn).parameters.keys())
    except Exception:
        return None


def _call_compat(fn, kwargs: dict) -> None:
    allowed = _callable_params(fn)
    cleaned = {k: v for k, v in kwargs.items() if k in allowed} if allowed is not None else kwargs
    fn(**cleaned)


def _safe_log_message(**kwargs) -> None:
    try:
        _call_compat(log_message, kwargs)
    except Exception as e:
        from service.chat_diagnostics import emit
        emit('chat_optional_failure', phase='message_audit', error_type=type(e).__name__)


def _safe_log_error(**kwargs) -> None:
    try:
        _call_compat(log_error, kwargs)
    except Exception as e:
        from service.chat_diagnostics import emit
        emit('chat_optional_failure', phase='error_audit', error_type=type(e).__name__)


# ---------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------
def _widget_control(c):
    from service.channel_controls import read
    return read(c.storage, c.settings.BUSINESS_KEY, 'web')


def _widget_block(state):
    return _cors(jsonify(error='widget_unavailable', **{k: state[k] for k in ('mode','email') if k in state})), 403


def _team_updates(tenant):
    """Only plans with staff takeover need the open chat to check for a person's replies."""
    from service.staff_takeover import included
    try:
        return included(tenant)
    except Exception as exc:
        from service.chat_diagnostics import emit
        emit('chat_optional_failure', phase='team_updates', error_type=type(exc).__name__)
        return False


@bp.get("/chat_ui")
def chat_ui():
    tenant = request.args.get("tenant") or get_container().settings.BUSINESS_KEY
    notice = _unavailable_notice(tenant)
    if notice:
        from markupsafe import escape
        page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">'
                '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Assistant unavailable</title>'
                '</head><body><p role="status">' + str(escape(notice)) + '</p></body></html>')
        return Response(page, status=403, mimetype="text/html")
    c = _tenant_container(tenant)
    tenant = c.settings.BUSINESS_KEY
    from urllib.parse import urlsplit
    from connectors.web_widget import allowed_origins_from_branding
    branding = _branding(c)
    origins = allowed_origins_from_branding(branding)
    if isinstance(branding.get("allowed_origins"), list):
        origins = list(set(origins + [origin for origin in branding["allowed_origins"] if isinstance(origin, str)]))
    g.chat_origins = []
    if isinstance(origins, list):
        for origin in origins:
            if isinstance(origin, str) and not any(ch in origin for ch in (";", "'", " ", "\r", "\n")):
                parsed = urlsplit(origin)
                if parsed.scheme in {"http", "https"} and parsed.netloc and not parsed.path and not parsed.username:
                    g.chat_origins.append(origin)
    state = _widget_control(c)
    if state['mode'] == 'shutdown':
        return Response('', status=204, headers={'Cache-Control':'no-store'})
    if state['mode'] == 'temporary':
        return Response(render_template('chat_paused.html', email=state['email']), headers={'Cache-Control':'no-store'})
    business_privacy_url = None
    try:
        from service import privacy_settings
        if not privacy_settings.status(c.storage, tenant)["draft"]:
            business_privacy_url = url_for("privacy_pages.privacy_page", tenant=tenant)
    except Exception as exc:
        # An optional business notice must not prevent access to the chat or
        # the platform's always-available explanation of its own processing.
        from service.chat_diagnostics import emit
        emit("chat_optional_failure", phase="privacy_notice", error_type=type(exc).__name__)
    from service.conversion_actions import booking_url, team_support_url
    preview = request.args.get("preview") == "1" and request.args.get("embed") == "panel"
    return render_template(
        "chatbot.html", tenant=tenant, branding=_public_widget_branding(branding, tenant=tenant),
        business_privacy_url=business_privacy_url,
        team_support_url="" if preview else team_support_url(c.storage, tenant),
        booking_url="" if preview else booking_url(c.storage, tenant),
        embedded=request.args.get("embed") in {"1", "panel"},
        closable=request.args.get("embed") == "1",
        defer_actions=request.args.get("preload") == "1" and request.args.get("embed") == "1",
        # Appearance preview for the owner console: an inert widget that sends nothing.
        preview=preview,
        team_updates=not preview and _team_updates(tenant),
        transcription_enabled=bool(os.getenv("OPENAI_API_KEY", "").strip()),
        transcription_token=_transcription_signer().dumps({"tenant": tenant}),
    )


@bp.get("/widget.js")
def widget_embed():
    tenant = request.args.get("tenant") or get_container().settings.BUSINESS_KEY
    try:
        c = get_container().for_tenant(tenant)
    except (ValueError, FileNotFoundError):
        response = jsonify(error="unknown_tenant")
        response.status_code = 404
        abort(response)
    if _unavailable_notice(tenant, c) or _widget_control(c)['mode'] == 'shutdown':
        # An unpaid or unapproved business shows no widget and no script error
        # on its own website.
        response = Response("/* V7 assistant unavailable */\n", mimetype="application/javascript")
        response.headers["Cache-Control"] = "no-cache, max-age=0"
        return response
    tenant = c.settings.BUSINESS_KEY
    hour_bucket = int(time.time() // 3600)
    storage_root = str(getattr(c.storage, "business_root", ""))
    if _should_record_embed_hit(storage_root, tenant, hour_bucket):
        from service.channel_activity import record
        record(tenant, 'web', 'embed:' + str(hour_bucket), 'script_requested', account=tenant)
    script, etag = _cached_embed_javascript(tenant, _branding(c))
    if request.if_none_match.contains_weak(etag.strip('"')):
        response = Response(status=304)
        response.headers["ETag"] = etag
        response.headers["Cache-Control"] = "no-cache, max-age=0"
        return response
    response = Response(script, mimetype="application/javascript")
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-cache, max-age=0"
    return response


@bp.route("/chat_api", methods=["OPTIONS"])
def chat_api_options():
    tenant = request.args.get("tenant") or get_container().settings.BUSINESS_KEY
    _check_origin(_tenant_container(tenant))
    return _cors(make_response("", 204))


@bp.post("/chat/transcribe")
def transcribe_api():
    """Return only text for a short widget recording; the visitor chooses when to send it."""
    tenant = request.args.get("tenant") or get_container().settings.BUSINESS_KEY
    c = _tenant_container(tenant)
    tenant = c.settings.BUSINESS_KEY
    _check_origin(c)
    state = _widget_control(c)
    if state['mode'] != 'enabled':
        return _widget_block(state)
    signed = request.headers.get("X-V7-Transcription-Token", "")
    if not signed or len(signed) > 2048:
        return _cors(jsonify(error="invalid_transcription_token")), 403
    try:
        identity = _transcription_signer().loads(signed, max_age=86400)
    except (BadSignature, SignatureExpired):
        return _cors(jsonify(error="invalid_transcription_token")), 403
    if not isinstance(identity, dict) or identity.get("tenant") != tenant:
        return _cors(jsonify(error="invalid_transcription_token")), 403
    from service.tester_limits import enforce
    limited = enforce(tenant, consume=False)
    if limited is not None:
        return _cors(limited)
    if not _transcription_limit.allow(f"{tenant}:{request.remote_addr or 'unknown'}"):
        return _cors(jsonify(error="rate_limited")), 429
    # The app's default request cap stays at 1 MB for all other routes.
    request.max_content_length = _WEB_AUDIO_BYTES + 64 * 1024
    upload = request.files.get("audio")
    if upload is None:
        return _cors(jsonify(error="audio_required")), 400
    audio = upload.stream.read(_WEB_AUDIO_BYTES + 1)
    if len(audio) > _WEB_AUDIO_BYTES:
        return _cors(jsonify(error="audio_too_large")), 413
    try:
        transcript = transcribe_audio(audio, upload.mimetype, tenant=tenant, channel="web")
    except SpeechTranscriptionError as exc:
        status = {
            "audio_too_large": 413, "unsupported_audio": 415,
            "invalid_audio": 400, "no_speech_detected": 422,
            "transcript_too_long": 422, "transcription_unavailable": 503,
            "ai_allowance_paused": 429, "audio_duration_unverified": 422,
            "audio_decoder_unavailable": 503, "audio_decode_failed": 422, "audio_decode_timeout": 422,
        }.get(exc.code, 502)
        return _cors(jsonify(error=exc.code)), status
    return _cors(jsonify(text=transcript))


@bp.route("/chat_api", methods=["POST"])
def chat_api():
    from service.chat_diagnostics import emit, phase
    authentication_started = time.monotonic()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="json_object_required"), 400
    tenant = data.get("tenant") or get_container().settings.BUSINESS_KEY
    if not isinstance(tenant, str):
        return jsonify(error="invalid_tenant"), 400
    c = _tenant_container(tenant)
    tenant = c.settings.BUSINESS_KEY
    g.chat_tenant = tenant
    from service.channel_activity import record
    from flask import after_this_request
    started = time.time()
    stop = 'origin_rejected'
    message_id = ''
    completed = False

    @after_this_request
    def trace_widget(response):
        if not completed:
            # Bound unauthenticated failures to one event per reason per minute.
            record(tenant, 'web', message_id or stop+str(int(started//60)), 'received','blocked',
                   account=tenant, reason=stop, started=started)
        return response

    _check_origin(c)
    stop = 'channel_disabled'
    state = _widget_control(c)
    if state['mode'] != 'enabled':
        return _widget_block(state)
    stop = 'invalid_session'
    text = data.get("message", data.get("text", ""))
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        return _cors(jsonify(error="message_must_be_1_to_4000_characters")), 400
    text = text.strip()
    token = data.get("conversation_token")
    if token:
        if not isinstance(token, str) or len(token) > 2048:
            return _cors(jsonify(error="invalid_conversation")), 403
        try:
            identity = _signer().loads(token, max_age=86400)
        except (BadSignature, SignatureExpired):
            return _cors(jsonify(error="conversation_expired")), 403
        if not isinstance(identity, dict) or identity.get("tenant") != tenant:
            return _cors(jsonify(error="invalid_conversation")), 403
        session_id = identity["id"]
    else:
        session_id = "web_" + secrets.token_urlsafe(24)
        token = _signer().dumps({"tenant": tenant, "id": session_id})
    channel = "web"
    metadata = {"source": "widget", "request_id": g.get('request_id', '')}
    # Ignore caller identities/metadata: they must not select another conversation.
    message_id = data.get("message_id") or secrets.token_hex(16)
    if not isinstance(message_id, str) or len(message_id) > 128:
        return _cors(jsonify(error="invalid_message_id")), 400
    message_id = session_id + ":" + message_id
    emit("chat_phase", phase="authentication", outcome="completed",
         elapsed_ms=round((time.monotonic()-authentication_started)*1000, 2))

    stop = 'allowance_paused'
    with phase('request_limits'):
        from service import customer_message_limits as message_limits
        visitor = [(message_limits.subject('session', session_id), 1),
                   (message_limits.subject('ip', request.remote_addr or 'unknown'), message_limits.CONNECTION_VISITORS)]
        if not message_limits.allow(tenant, 'web', visitor):
            # Checked before any AI or plan allowance is used.
            return _cors(jsonify(error="message_limit_reached", conversation_token=token,
                                reply=message_limits.limit_reached_notice(c.business_profile))), 429
        from service.tester_limits import enforce
        limited = enforce(tenant)
        if limited is not None:
            return _cors(limited)

        from service.plan_usage import use_resource
        if not use_resource(tenant, "website_conversations", session_id):
            return _cors(jsonify(error="website_allowance_paused",
                                reply="Chat is temporarily unavailable. Please contact the business directly.")), 429

    lead_id = _lead_id_from_session(session_id)

    with phase('transport_inbound'):
        # Lead table helpers (non-fatal; included in HTTP duration measurements).
        try:
            upsert_lead_session(tenant=tenant, lead_id=lead_id, session_id=session_id)
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='lead_audit', error_type=type(exc).__name__)

        # ✅ KPI inbound row (dedup if retried)
        _safe_log_message(
            tenant=tenant,
            channel=channel,
            direction="inbound",
            session_id=session_id,
            intent="unknown",
            text=text,
            lead_id=lead_id,
            store=None,
            fallback=False,
            error=False,  # legacy marker only
            error_code="",
            error_type="",
            message_id=message_id,
        )

    handler = _get_handler(c)
    from service import staff_takeover
    ticket = staff_takeover.snapshot(tenant, channel, session_id)

    def team_response(held):
        """The customer's message is saved; no AI reply is sent."""
        nonlocal completed
        staff_takeover.remember(getattr(handler, 'memory', None), channel, session_id, 'user', text)
        record(tenant, 'web', message_id, 'received', 'origin_checked', 'routed', 'handoff', account=tenant, started=started)
        completed = True
        return _cors(jsonify(
            reply=staff_takeover.WEB_NOTICE if held.held else staff_takeover.WEB_RETURNED,
            conversation_token=token, session_id=session_id, error=None, agent=_public_agent_payload({}), actions=[],
            handover={'mode': 'team' if held.held else 'ai', 'turn': int(held.started)}))

    if ticket.held:
        return team_response(ticket)
    metadata['takeover'] = ticket

    is_error = False
    error_code = ""
    error_type = ""

    if handler is None:
        is_error = True
        error_code = "web_no_handler"
        error_type = "RuntimeError"
        result: Dict[str, Any] = {"reply": "Sorry—bot not configured.", "intent": "system_error", "entities": {}}
    else:
        try:
            # IMPORTANT: your MessageHandler expects metadata=...
            result = handler.handle(
                text,
                tenant=tenant,
                session_id=session_id,
                channel=channel,
                metadata=metadata,
            ) or {}
        except Exception as exc:
            is_error = True
            error_code = "web_handler_crash"
            error_type = type(exc).__name__
            from service.chat_diagnostics import emit
            emit('chat_failed', phase='handler', error_type=type(exc).__name__)
            result = {"reply": "Sorry—server error.", "intent": "system_error", "entities": {}}

    # Last check before anything is saved or shown: a person may have stepped in.
    if staff_takeover.interrupted(tenant, channel, session_id, ticket):
        if isinstance(result, dict) and result.get('reply'):
            staff_takeover.forget_exchange(getattr(handler, 'memory', None), channel, session_id, text)
        return team_response(staff_takeover.snapshot(tenant, channel, session_id))

    if not isinstance(result, dict):
        result = {"reply": "Sorry, please try again.", "intent": "system_error"}
        is_error, error_code, error_type = True, "invalid_agent_response", "InvalidResponse"
    reply = str(result.get("reply") or "Please rephrase your question.").strip()
    intent = (result.get("intent") or "unknown").strip()
    if intent == "system_error":
        is_error, error_code, error_type = True, "agent_failure", "AgentError"
    store = _extract_store_from_result(result)
    is_fallback = _is_fallback_result(result, intent)

    logger.info(
        "WEB OUT: tenant=%s intent=%s fallback=%s error=%s reply_len=%s",
        tenant,
        intent,
        is_fallback,
        is_error,
        len(reply),
    )

    with phase('transport_outbound'):
        # outbound id derived from inbound id (dedupe retries)
        out_message_id = f"{message_id}:reply" if message_id else ""

        # ✅ KPI outbound row (dedup if retried)
        from service.product_metrics import matched_products
        from service.offer_metrics import shown_offers
        _safe_log_message(
            tenant=tenant,
            channel=channel,
            direction="outbound",
            session_id=session_id,
            intent=intent,
            text=reply,
            lead_id=lead_id,
            store=store,
            fallback=is_fallback,
            error=False,  # KPI errors stored as separate rows
            error_code="",
            error_type="",
            message_id=out_message_id,
            products=matched_products(result),
            offers=shown_offers(result),
        )

        # ✅ error row (separate event_type='error' in analytics_db)
        if is_error:
            _safe_log_error(
                tenant=tenant,
                channel=channel,
                session_id=session_id,
                lead_id=lead_id,
                error_code=error_code,
                error_type=error_type,
                meta={"where": "webchat_routes.chat_api"},
                message_id=f"{message_id}:error" if message_id else "",
            )

    from service.ai_disclosure import AI_LABEL, WEB_NOTICE
    actions = _public_action_payload(result, tenant=tenant, session_id=session_id, message_id=out_message_id)
    if not is_error:
        actions = _web_booking_actions(c.storage, tenant, result, actions, text)
        actions = _web_team_actions(c.storage, tenant, result, actions)
        actions = _sign_navigation_actions(actions, tenant=tenant, session_id=session_id, message_id=out_message_id)
    from service.channel_intelligence import needs_team
    wants_human = not is_error and needs_team(result) and (
        result.get('intent') in {'human_handoff', 'handoff', 'complaint'}
        or (isinstance(result.get('agent'), dict) and result['agent'].get('next_action') == 'request_handoff')
    )
    if wants_human:
        try:
            from service import live_ring
            live_ring.ring(
                tenant,
                channel='web',
                caller='Website visitor',
                summary=(text or '')[:160],
                dial_state='dashboard_only',
                action_section='conversations',
                reference=session_id or message_id,
            )
        except Exception:
            pass
    stages = ['failed'] if is_error else ['drafted', 'handoff' if needs_team(result) else 'response_returned']
    record(tenant, 'web', message_id, 'received','origin_checked','routed',*stages,account=tenant,
           reason='generation_failed' if is_error else '', started=started)
    completed = True
    payload = dict(reply=reply, conversation_token=token, session_id=session_id,
                   ai_disclosure={'label': AI_LABEL, 'notice': WEB_NOTICE},
                   error=error_code or None, agent=_public_agent_payload(result),
                   actions=actions)
    if not is_error and request.accept_mimetypes.best == 'text/event-stream':
        from service.validated_stream import events
        response = Response(events(payload), mimetype='text/event-stream',
                            headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
        return _cors(response)
    return _cors(jsonify(payload)), 503 if is_error else 200


@bp.route('/chat/updates', methods=['POST', 'OPTIONS'])
def chat_updates():
    """Staff replies for an open web chat, and whether a person or the AI is answering."""
    data = request.get_json(silent=True) if request.method == 'POST' else request.args
    if not isinstance(data, dict):
        return jsonify(error='json_object_required'), 400
    tenant = data.get('tenant')
    if not isinstance(tenant, str):
        return jsonify(error='invalid_tenant'), 400
    c = _tenant_container(tenant)
    tenant = c.settings.BUSINESS_KEY
    _check_origin(c)
    if request.method == 'OPTIONS':
        return _cors(make_response('', 204))
    state = _widget_control(c)
    if state['mode'] != 'enabled':
        return _widget_block(state)
    token, after = data.get('conversation_token'), data.get('after', 0)
    if not isinstance(token, str) or not 0 < len(token) <= 2048 or type(after) is not int or not 0 <= after < 2 ** 31:
        return _cors(jsonify(error='invalid_conversation')), 403
    try:
        identity = _signer().loads(token, max_age=86400)
    except (BadSignature, SignatureExpired):
        return _cors(jsonify(error='conversation_expired')), 403
    if not isinstance(identity, dict) or identity.get('tenant') != tenant or not isinstance(identity.get('id'), str):
        return _cors(jsonify(error='invalid_conversation')), 403
    from service import staff_takeover
    hold, messages = staff_takeover.visitor_updates(tenant, identity['id'], after)
    # The visitor learns that a person is replying, never which member of staff.
    return _cors(jsonify(
        mode='team' if hold.held else 'ai', turn=int(hold.started),
        messages=[{'id': row['seq'], 'text': row['body']} for row in messages]))


_timing_limit = RateLimiter(capacity=60, refill_per_sec=1)


@bp.post('/chat/performance')
def chat_performance():
    """Only numeric browser paint timings bound to an issued conversation."""
    import math
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) - {'tenant', 'conversation_token', 'first_visible_ms', 'total_ms'}:
        return jsonify(error='invalid_timing'), 400
    tenant = data.get('tenant')
    if not isinstance(tenant, str):
        return jsonify(error='invalid_tenant'), 400
    c = _tenant_container(tenant)
    tenant = c.settings.BUSINESS_KEY
    _check_origin(c)
    token = data.get('conversation_token')
    if not isinstance(token, str) or len(token) > 2048:
        return _cors(jsonify(error='invalid_conversation')), 403
    try:
        identity = _signer().loads(token, max_age=86400)
    except (BadSignature, SignatureExpired):
        return _cors(jsonify(error='invalid_conversation')), 403
    if not isinstance(identity, dict) or identity.get('tenant') != tenant:
        return _cors(jsonify(error='invalid_conversation')), 403
    values = {key: data.get(key) for key in ('first_visible_ms', 'total_ms')}
    if any(type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 120000
           for value in values.values()):
        return _cors(jsonify(error='invalid_timing')), 400
    if _timing_limit.allow('browser-timings'):
        from service.performance_metrics import record
        record(tenant, 'browser_first_visible_ms', values['first_visible_ms'])
        record(tenant, 'browser_total_ms', values['total_ms'])
    return _cors(make_response('', 204))
