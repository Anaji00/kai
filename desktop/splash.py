"""Luxury branded splash screen and diagnostic error HTML for the native desktop window."""

from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import Optional


def _logo_data_uri(logo_png_path: Optional[Path]) -> str:
    if logo_png_path and logo_png_path.is_file():
        encoded = base64.b64encode(logo_png_path.read_bytes()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    return ""


def render_splash_html(logo_png_path: Optional[Path] = None) -> str:
    logo_uri = _logo_data_uri(logo_png_path)
    logo_block = (
        f'<img src="{logo_uri}" alt="KAI Wellness Retreats" class="logo" />'
        if logo_uri
        else '<div class="monogram">KAI</div>'
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>KAI Sanctuary CRM</title>
<style>
  :root {{
    --linen: #FAF7F2;
    --sand: #F2ECE4;
    --sand-border: #E5DDD0;
    --sage: #2D3E35;
    --olive: #5C6B5E;
    --terracotta: #C07D63;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    height: 100%;
    width: 100%;
    background: radial-gradient(circle at 50% 35%, #FCFBF9 0%, #FAF7F2 60%, #F2ECE4 100%);
    color: var(--sage);
    font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    user-select: none;
  }}
  .card {{
    text-align: center;
    padding: 48px 56px;
    border-radius: 28px;
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid var(--sand-border);
    box-shadow: 0 24px 64px rgba(45, 62, 53, 0.08);
    max-width: 460px;
    width: 90%;
  }}
  .crest {{
    width: 84px;
    height: 84px;
    margin: 0 auto 22px;
    border-radius: 50%;
    background: #FFFFFF;
    border: 1px solid var(--sand-border);
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 8px 24px rgba(45, 62, 53, 0.08);
    animation: breathe 3.6s ease-in-out infinite;
  }}
  .logo {{
    width: 66px;
    height: 66px;
    object-fit: contain;
  }}
  .monogram {{
    font-family: Georgia, serif;
    font-size: 24px;
    letter-spacing: 0.25em;
    color: var(--sage);
  }}
  h1 {{
    font-family: Georgia, "Times New Roman", serif;
    font-weight: 400;
    font-size: 28px;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--sage);
    margin-bottom: 6px;
  }}
  .subtitle {{
    font-size: 11px;
    letter-spacing: 0.24em;
    text-transform: uppercase;
    color: var(--olive);
    margin-bottom: 28px;
  }}
  .progress-track {{
    width: 100%;
    height: 4px;
    border-radius: 999px;
    background: var(--sand);
    overflow: hidden;
    margin-bottom: 16px;
  }}
  .progress-bar {{
    height: 100%;
    width: 42%;
    border-radius: 999px;
    background: linear-gradient(90deg, var(--sage), var(--terracotta));
    animation: slide 1.6s ease-in-out infinite;
  }}
  .status {{
    font-size: 12.5px;
    color: var(--olive);
    min-height: 18px;
  }}
  .footer-note {{
    margin-top: 26px;
    font-size: 10.5px;
    color: rgba(45, 62, 53, 0.55);
    letter-spacing: 0.06em;
  }}
  @keyframes breathe {{
    0%, 100% {{ transform: scale(1); box-shadow: 0 8px 24px rgba(45, 62, 53, 0.08); }}
    50% {{ transform: scale(1.04); box-shadow: 0 12px 32px rgba(192, 125, 99, 0.18); }}
  }}
  @keyframes slide {{
    0% {{ transform: translateX(-110%); }}
    100% {{ transform: translateX(260%); }}
  }}
</style>
</head>
<body>
  <div class="card">
    <div class="crest">{logo_block}</div>
    <h1>KAI Sanctuary</h1>
    <div class="subtitle">Sovereign Travel CRM &bull; Desktop Edition</div>
    <div class="progress-track"><div class="progress-bar"></div></div>
    <div class="status" id="status-text">Initializing encrypted local CRM engine&hellip;</div>
    <div class="footer-note">Powered by Grand Travel &amp; Cruise</div>
  </div>
</body>
</html>"""


def render_error_html(message: str, log_path: Path) -> str:
    safe_msg = html.escape(message)
    safe_log = html.escape(str(log_path))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>KAI Sanctuary CRM — Startup Error</title>
<style>
  body {{
    font-family: "Segoe UI", sans-serif;
    background: #FAF7F2;
    color: #2D3E35;
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    margin: 0;
    padding: 24px;
  }}
  .box {{
    max-width: 580px;
    background: #FFFFFF;
    border: 1px solid #E5DDD0;
    border-radius: 20px;
    padding: 36px 40px;
    box-shadow: 0 16px 48px rgba(45, 62, 53, 0.08);
  }}
  h1 {{ font-family: Georgia, serif; font-size: 24px; margin: 0 0 12px; }}
  p {{ font-size: 13.5px; line-height: 1.6; color: #435A4E; margin: 0 0 16px; }}
  pre {{
    background: #F2ECE4;
    border: 1px solid #E5DDD0;
    border-radius: 10px;
    padding: 14px;
    font-size: 12px;
    white-space: pre-wrap;
    word-break: break-word;
    color: #1F2C25;
  }}
  .log {{ font-size: 12px; color: #5C6B5E; margin-top: 16px; }}
</style>
</head>
<body>
  <div class="box">
    <h1>Unable to Start KAI Sanctuary CRM</h1>
    <p>The local desktop engine encountered an issue during initialization:</p>
    <pre>{safe_msg}</pre>
    <p class="log">Diagnostics log: <code>{safe_log}</code><br/>
    Use <strong>Tools &rarr; Open Diagnostics Log</strong> from the top menu to inspect full details.</p>
  </div>
</body>
</html>"""
