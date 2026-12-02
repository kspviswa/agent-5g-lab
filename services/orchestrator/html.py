"""Shared HTML shell for the operator UI. No frontend build."""

from html import escape


def page(title: str, body: str, notice: str = "") -> str:
    notice_html = f"<p class='notice'>{escape(notice)}</p>" if notice else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)}</title>
  <style>
    body {{ font-family: sans-serif; margin: 0; background: #f6f7f9; color: #1c1c1c; }}
    header {{ background: #102033; color: #fff; padding: 0.8rem 1.2rem; }}
    header a {{ color: #fff; margin-right: 1rem; }}
    main {{ max-width: 52rem; margin: 0 auto; padding: 1.2rem; }}
    h1 {{ font-size: 1.4rem; }}
    form, .card {{ background: #fff; border: 1px solid #ddd; padding: 1rem; margin: 1rem 0; }}
    label {{ display: block; margin-top: 0.8rem; font-weight: 600; }}
    input, textarea {{ width: 100%; padding: 0.45rem; box-sizing: border-box; }}
    button {{ margin: 0.4rem 0.4rem 0 0; padding: 0.4rem 0.8rem; }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; }}
    th, td {{ text-align: left; border-bottom: 1px solid #e5e5e5; padding: 0.35rem; font-size: 0.92rem; }}
    .notice {{ background: #e7f5ea; padding: 0.5rem 0.75rem; }}
    .error {{ background: #fde8e8; padding: 0.5rem 0.75rem; }}
    .banner {{ color: #5c4a12; background: #fff6d8; padding: 0.45rem 0.7rem; }}
    .phase {{ font-weight: 700; }}
    code {{ background: #eef; padding: 0.1rem 0.3rem; }}
  </style>
</head>
<body>
  <header>
    <a href="/">Labs</a>
    <a href="/settings">Model</a>
    <strong>5G lab</strong>
  </header>
  <main>
    <h1>{escape(title)}</h1>
    <p class="banner">No login. Anyone who can reach this port can run labs and approve changes.</p>
    {notice_html}
    {body}
  </main>
</body>
</html>
"""
