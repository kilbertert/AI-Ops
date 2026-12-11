"""周期报告的单文件阅读器；只内嵌当前报告及其界面语言。"""

import json

from aiops_diagnostics.operator.periodic_report_i18n_packs import preview_locale, ui_i18n_pack


def _script_json(value):
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        .replace("</", r"<\/")
        .replace("<!--", r"\u003c!--")
        .replace("\u2028", r"\u2028")
        .replace("\u2029", r"\u2029")
    )


def render_periodic_preview_html(data, language):
    locale = preview_locale(language)
    return (
        _HEAD
        + "<script>\nwindow.REPORT_DATA="
        + _script_json(data)
        + ";\nwindow.REPORT_I18N="
        + _script_json({locale: ui_i18n_pack(language)})
        + ";\nwindow.REPORT_LOCALE="
        + _script_json(locale)
        + ";\n"
        + _READER
        + "\n</script></body></html>"
    ).encode("utf-8")


_HEAD = r"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title></title>
  <style>
    :root {
      --bg-canvas: #F5F5F7;
      --bg-card: #FFFFFF;
      --bg-subtle: #F3F3F6;
      --bg-hover: #FAFAFC;
      --text-primary: #1D1D1F;
      --text-secondary: #424245;
      --text-muted: #86868B;
      --border-hairline: rgba(0, 0, 0, 0.06);
      --border-strong: rgba(0, 0, 0, 0.11);
      --shadow-card: 0 10px 30px -16px rgba(0, 0, 0, 0.07), 0 1px 2px rgba(0, 0, 0, 0.03);
      --shadow-float: 0 14px 36px -10px rgba(0, 0, 0, 0.14), 0 2px 6px rgba(0, 0, 0, 0.05);
      --accent-blue: #0071E3;
      --accent-blue-soft: rgba(0, 113, 227, 0.09);
      --status-red: #E11D48;
      --status-red-bg: rgba(225, 29, 72, 0.07);
      --status-amber: #D97706;
      --status-amber-bg: rgba(217, 119, 6, 0.09);
      --status-green: #16A34A;
      --status-green-bg: rgba(22, 163, 74, 0.08);
      --radius-xl: 24px;
      --radius-lg: 16px;
      --radius-md: 12px;
      --font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Inter", "Segoe UI", Roboto, "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif;
      --font-mono: "SF Mono", ui-monospace, Menlo, Monaco, Consolas, monospace;
      --ease-out: cubic-bezier(0.16, 1, 0.3, 1);
      --kv-col: 78px;
    }

    html[data-locale="en"] { --kv-col: 112px; }
    html[data-locale="de"] { --kv-col: 134px; }

    * {
      box-sizing: border-box;
      -webkit-tap-highlight-color: transparent;
    }

    html {
      scroll-behavior: smooth;
    }

    html, body {
      margin: 0;
      padding: 0;
      min-height: 100%;
      background-color: var(--bg-canvas);
      color: var(--text-primary);
      font-family: var(--font-sans);
      font-size: 15px;
      line-height: 1.6;
      overflow-x: clip;
      -webkit-font-smoothing: antialiased;
      -moz-osx-font-smoothing: grayscale;
    }

    button, input {
      font-family: inherit;
    }

    button {
      border: none;
      background: none;
      padding: 0;
      color: inherit;
      cursor: pointer;
    }

    a {
      color: inherit;
      text-decoration: none;
    }

    .tabular {
      font-variant-numeric: tabular-nums;
    }

    .mono-code {
      font-family: var(--font-mono);
      font-size: 11.5px;
      color: var(--text-muted);
    }

    .tone-green { color: var(--status-green); }
    .tone-amber { color: var(--status-amber); }
    .tone-red { color: var(--status-red); }
    .tone-blue { color: var(--accent-blue); }
    .tone-muted { color: var(--text-muted); }

    /* ---------- Topbar (2-Row: Title + Horizontal Sliding Nav) ---------- */
    .topbar {
      position: sticky;
      top: 0;
      z-index: 50;
      background: rgba(245, 245, 247, 0.86);
      backdrop-filter: saturate(180%) blur(20px);
      -webkit-backdrop-filter: saturate(180%) blur(20px);
      border-bottom: 1px solid var(--border-hairline);
    }

    .topbar-inner {
      max-width: 1140px;
      margin: 0 auto;
      padding: 11px 24px 10px;
      display: flex;
      flex-direction: column;
      align-items: stretch;
      gap: 8px;
    }

    .topbar-row-title {
      display: flex;
      align-items: center;
      min-width: 0;
    }

    .brand-title {
      font-size: 15.5px;
      font-weight: 600;
      line-height: 1.3;
      letter-spacing: -0.015em;
      color: var(--text-primary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 100%;
    }

    .topbar-row-nav {
      display: flex;
      align-items: center;
      min-width: 0;
    }

    .nav-capsule-wrap {
      flex: 0 1 auto;
      max-width: 100%;
      min-width: 0;
      display: flex;
      justify-content: flex-start;
      position: relative;
      overflow: hidden;
      border-radius: 999px;
    }

    .nav-capsule {
      position: relative;
      display: flex;
      align-items: center;
      gap: 2px;
      padding: 4px;
      border-radius: 999px;
      background: rgba(0, 0, 0, 0.045);
      overflow-x: auto;
      overscroll-behavior-x: contain;
      -webkit-overflow-scrolling: touch;
      scroll-padding-inline: 18px;
      scrollbar-width: none;
      max-width: 100%;
      min-width: 0;
    }

    .nav-capsule::-webkit-scrollbar { display: none; }

    .nav-capsule-wrap.fade-right .nav-capsule {
      -webkit-mask-image: linear-gradient(90deg, #000 0, #000 calc(100% - 28px), transparent 100%);
      mask-image: linear-gradient(90deg, #000 0, #000 calc(100% - 28px), transparent 100%);
    }

    .nav-capsule-wrap.fade-left .nav-capsule {
      -webkit-mask-image: linear-gradient(90deg, transparent 0, #000 28px, #000 100%);
      mask-image: linear-gradient(90deg, transparent 0, #000 28px, #000 100%);
    }

    .nav-capsule-wrap.fade-left.fade-right .nav-capsule {
      -webkit-mask-image: linear-gradient(90deg, transparent 0, #000 28px, #000 calc(100% - 28px), transparent 100%);
      mask-image: linear-gradient(90deg, transparent 0, #000 28px, #000 calc(100% - 28px), transparent 100%);
    }

    .nav-pill {
      padding: 6px 14px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 500;
      color: var(--text-secondary);
      white-space: nowrap;
      flex: 0 0 auto;
      transition: background 200ms var(--ease-out), color 200ms var(--ease-out), box-shadow 200ms var(--ease-out);
    }

    .nav-pill:hover {
      color: var(--text-primary);
    }

    .nav-pill.active {
      background: var(--bg-card);
      color: var(--text-primary);
      font-weight: 600;
      box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
    }

    .scroll-progress {
      height: 2px;
      width: 100%;
      background: transparent;
      overflow: hidden;
    }

    .scroll-progress-bar {
      height: 100%;
      width: 100%;
      background: var(--accent-blue);
      transform-origin: left center;
      transform: scaleX(0);
      transition: transform 80ms linear;
    }

    /* ---------- Right-Side Floating Scroll Rail ---------- */
    .scroll-rail {
      position: fixed;
      right: 18px;
      top: 50%;
      transform: translateY(-50%);
      z-index: 40;
      display: flex;
      flex-direction: column;
      gap: 10px;
      padding: 10px 7px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.72);
      backdrop-filter: blur(12px);
      -webkit-backdrop-filter: blur(12px);
      border: 1px solid var(--border-hairline);
      box-shadow: 0 6px 20px -10px rgba(0, 0, 0, 0.14);
    }

    .rail-dot {
      position: relative;
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: rgba(0, 0, 0, 0.18);
      transition: height 240ms var(--ease-out), background 240ms var(--ease-out), transform 200ms var(--ease-out);
    }

    .rail-dot:hover {
      background: rgba(0, 0, 0, 0.42);
      transform: scale(1.15);
    }

    .rail-dot.active {
      height: 22px;
      background: var(--accent-blue);
    }

    @media (max-width: 1260px) {
      .scroll-rail { display: none; }
    }

    /* ---------- Smooth Vertical Slide Stage ---------- */
    .stage {
      width: 100%;
    }

    .slide {
      position: relative;
      max-width: 1140px;
      margin: 0 auto;
      padding: 48px 24px 68px;
      display: flex;
      flex-direction: column;
      justify-content: flex-start;
      scroll-margin-top: 94px;
      opacity: 0;
      transform: translateY(18px);
      transition: opacity 520ms var(--ease-out), transform 520ms var(--ease-out);
    }

    .slide:first-child {
      min-height: calc(100vh - 94px);
      justify-content: center;
      padding-top: 32px;
      padding-bottom: 56px;
    }

    .slide:last-child {
      padding-bottom: 132px;
    }

    .slide.is-visible {
      opacity: 1;
      transform: translateY(0);
    }

    .slide + .slide::before {
      content: "";
      position: absolute;
      top: 0;
      left: 24px;
      right: 24px;
      height: 1px;
      background: linear-gradient(90deg, transparent, rgba(0, 0, 0, 0.08) 18%, rgba(0, 0, 0, 0.08) 82%, transparent);
    }

    /* ---------- Typography & Section Headers ---------- */
    .slide-head {
      display: flex;
      align-items: flex-end;
      justify-content: space-between;
      gap: 16px;
      flex-wrap: wrap;
      margin-bottom: 28px;
    }

    .slide-title {
      margin: 0;
      font-size: clamp(24px, 3vw, 32px);
      font-weight: 700;
      letter-spacing: -0.03em;
      line-height: 1.2;
      color: var(--text-primary);
    }

    .hero-block {
      margin-bottom: 32px;
    }

    .hero-meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      font-size: 13.5px;
      font-weight: 500;
      color: var(--text-muted);
      margin-bottom: 14px;
    }

    .meta-sep {
      color: rgba(0, 0, 0, 0.2);
    }

    .hero-headline {
      margin: 0;
      font-size: clamp(28px, 4vw, 44px);
      font-weight: 700;
      letter-spacing: -0.032em;
      line-height: 1.18;
      color: var(--text-primary);
      max-width: 920px;
      text-wrap: balance;
    }

    .inline-expand {
      margin-top: 14px;
    }

    .inline-trigger {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 13.5px;
      font-weight: 600;
      color: var(--accent-blue);
      padding: 4px 0;
      transition: opacity 160ms ease;
    }

    .inline-trigger:hover { opacity: 0.78; }

    .hero-subtext {
      margin: 10px 0 0;
      max-width: 820px;
      font-size: 14.5px;
      line-height: 1.7;
      color: var(--text-secondary);
    }

    /* ---------- Cards & Surfaces ---------- */
    .card, .kpi-card, .group-card, .funnel-card, .download-card, .action-card {
      background: var(--bg-card);
      border-radius: var(--radius-xl);
      border: 1px solid var(--border-hairline);
      box-shadow: var(--shadow-card);
      padding: 26px;
      min-width: 0;
    }

    .card-title {
      margin: 0 0 18px;
      font-size: 17px;
      font-weight: 600;
      letter-spacing: -0.015em;
      color: var(--text-primary);
    }

    /* ---------- KPI Grid (Slide 0) ---------- */
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 16px;
      margin-bottom: 20px;
    }

    @media (max-width: 1040px) {
      .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }

    .kpi-card {
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 14px;
      padding: 24px;
      transition: transform 220ms var(--ease-out), border-color 220ms ease;
    }

    .kpi-card:hover {
      transform: translateY(-2px);
      border-color: var(--border-strong);
    }

    .kpi-head {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 8px;
    }

    .kpi-label {
      font-size: 13.5px;
      font-weight: 600;
      line-height: 1.35;
      color: var(--text-secondary);
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    .kpi-status {
      font-size: 12px;
      font-weight: 600;
      white-space: nowrap;
      flex-shrink: 0;
      line-height: 1.35;
      padding-top: 1px;
    }

    .kpi-value {
      font-size: clamp(28px, 3vw, 40px);
      font-weight: 700;
      letter-spacing: -0.035em;
      line-height: 1.08;
      color: var(--text-primary);
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 2px 4px;
    }

    .kpi-unit {
      font-size: 15px;
      font-weight: 600;
      color: var(--text-muted);
      letter-spacing: 0;
    }

    .kpi-fact {
      font-size: 12.5px;
      color: var(--text-muted);
      line-height: 1.5;
      padding-top: 12px;
      border-top: 1px solid var(--border-hairline);
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    /* ---------- Denoise Funnel Card (Slide 0) ---------- */
    .funnel-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 18px;
    }

    .funnel-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 24px;
    }

    .funnel-item-top {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 4px 12px;
      margin-bottom: 9px;
    }

    .funnel-verdict {
      font-size: 14.5px;
      font-weight: 600;
      color: var(--text-primary);
      line-height: 1.4;
      overflow-wrap: anywhere;
    }

    .funnel-ratio {
      font-size: 12.5px;
      font-weight: 500;
      color: var(--text-muted);
      white-space: nowrap;
      margin-left: auto;
    }

    .bar-track {
      height: 8px;
      border-radius: 999px;
      background: var(--bg-subtle);
      overflow: hidden;
      display: flex;
    }

    .bar-fill {
      height: 100%;
      transition: width 600ms var(--ease-out);
    }

    .funnel-detail-box {
      margin-top: 18px;
      padding: 16px 18px;
      border-radius: var(--radius-lg);
      background: var(--bg-hover);
      border: 1px solid var(--border-hairline);
      display: flex;
      flex-direction: column;
      gap: 8px;
      font-size: 13px;
      color: var(--text-secondary);
      line-height: 1.65;
    }

    .funnel-detail-box strong {
      color: var(--text-primary);
    }

    /* ---------- Dispatch Console (Slide 1) ---------- */
    .tier-grid {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 14px;
      margin-bottom: 20px;
    }

    .tier-card {
      background: var(--bg-card);
      border-radius: 20px;
      border: 1.5px solid var(--border-hairline);
      padding: 18px 22px;
      text-align: left;
      height: 100%;
      min-width: 0;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 8px;
      transition: border-color 180ms ease, box-shadow 180ms ease, transform 180ms var(--ease-out);
    }

    .tier-card:hover {
      border-color: var(--border-strong);
      transform: translateY(-1px);
    }

    .tier-card.active {
      border-color: var(--text-primary);
      box-shadow: 0 10px 26px -14px rgba(0, 0, 0, 0.16);
    }

    .tier-card.active[data-tier="p0"] { border-color: var(--status-red); }
    .tier-card.active[data-tier="p1"] { border-color: var(--status-amber); }
    .tier-card.active[data-tier="p2"] { border-color: var(--accent-blue); }

    .tier-name {
      font-size: 13.5px;
      font-weight: 600;
      color: var(--text-secondary);
      line-height: 1.35;
    }

    .tier-count {
      font-size: clamp(24px, 2.8vw, 34px);
      font-weight: 700;
      letter-spacing: -0.03em;
      line-height: 1.1;
      white-space: nowrap;
    }

    .tier-count small {
      font-size: 13px;
      font-weight: 500;
      color: var(--text-muted);
      margin-left: 3px;
    }

    @keyframes panelSwap {
      from { opacity: 0; transform: translateY(6px); }
      to { opacity: 1; transform: translateY(0); }
    }

    .group-stack {
      display: flex;
      flex-direction: column;
      gap: 16px;
      animation: panelSwap 240ms var(--ease-out);
    }

    .group-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--border-hairline);
    }

    .group-title-wrap {
      display: flex;
      align-items: baseline;
      gap: 10px;
      flex-wrap: wrap;
      min-width: 0;
      flex: 1 1 240px;
    }

    .group-title {
      margin: 0;
      font-size: 16.5px;
      font-weight: 600;
      letter-spacing: -0.015em;
      color: var(--text-primary);
    }

    .group-count {
      font-size: 15px;
      font-weight: 700;
      white-space: nowrap;
    }

    .group-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
      flex-wrap: wrap;
    }

    .btn-soft {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      padding: 7px 14px;
      border-radius: 999px;
      font-size: 12.5px;
      font-weight: 600;
      background: var(--bg-subtle);
      color: var(--text-primary);
      white-space: nowrap;
      transition: background 160ms ease, transform 160ms var(--ease-out);
    }

    .btn-soft:hover { background: #E8E8ED; }
    .btn-soft:active { transform: scale(0.97); }

    .btn-primary-soft {
      background: var(--accent-blue-soft);
      color: var(--accent-blue);
    }

    .btn-primary-soft:hover { background: rgba(0, 113, 227, 0.14); }

    .btn-dark {
      background: var(--text-primary);
      color: #FFFFFF;
    }

    .btn-dark:hover { background: #000000; }

    .prep-row {
      border-bottom: 1px solid var(--border-hairline);
      padding: 8px 0;
    }

    .prep-trigger {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      text-align: left;
      font-size: 12.5px;
      font-weight: 500;
      color: var(--text-secondary);
      padding: 4px 0;
    }

    .prep-trigger > span {
      min-width: 0;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
      line-height: 1.45;
      overflow-wrap: anywhere;
    }

    .prep-trigger:hover { color: var(--text-primary); }

    .prep-detail {
      margin: 4px 0 8px;
      font-size: 13px;
      line-height: 1.65;
      color: var(--text-secondary);
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    /* ---------- 3-Element Clean List Rows & Accordions ---------- */
    .acc-item {
      border-bottom: 1px solid var(--border-hairline);
    }

    .acc-item:last-child {
      border-bottom: none;
    }

    .row-trigger {
      width: 100%;
      padding: 14px 0;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      text-align: left;
      transition: opacity 150ms ease;
    }

    .row-trigger:hover { opacity: 0.78; }

    .row-main {
      min-width: 0;
      flex: 1;
    }

    .row-name {
      font-size: 15px;
      font-weight: 600;
      line-height: 1.38;
      color: var(--text-primary);
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    .row-short {
      font-size: 12.5px;
      line-height: 1.42;
      color: var(--text-muted);
      margin-top: 3px;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    .row-right {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-shrink: 0;
      max-width: 44%;
      justify-content: flex-end;
    }

    .row-metric {
      font-size: 15.5px;
      font-weight: 700;
      letter-spacing: -0.02em;
      text-align: right;
      white-space: nowrap;
    }

    .acc-chevron {
      width: 16px;
      height: 16px;
      color: var(--text-muted);
      flex-shrink: 0;
      transition: transform 240ms var(--ease-out);
    }

    [data-acc-trigger][aria-expanded="true"] .acc-chevron {
      transform: rotate(180deg);
    }

    .acc-body {
      display: grid;
      grid-template-rows: 0fr;
      opacity: 0;
      transition: grid-template-rows 260ms var(--ease-out), opacity 200ms ease;
    }

    .acc-inner {
      overflow: hidden;
    }

    [data-acc-item].is-open > .acc-body {
      grid-template-rows: 1fr;
      opacity: 1;
    }

    .detail-panel {
      margin-bottom: 14px;
      padding: 14px 16px;
      border-radius: var(--radius-lg);
      background: var(--bg-hover);
      border: 1px solid var(--border-hairline);
      display: flex;
      flex-direction: column;
      gap: 9px;
      font-size: 13px;
      line-height: 1.6;
    }

    .kv-row {
      display: grid;
      grid-template-columns: var(--kv-col, 78px) minmax(0, 1fr);
      gap: 10px;
      align-items: start;
    }

    .kv-label {
      font-size: 12px;
      line-height: 1.45;
      color: var(--text-muted);
      padding-top: 2px;
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    .kv-val {
      color: var(--text-primary);
      overflow-wrap: anywhere;
      word-break: break-word;
      hyphens: auto;
    }

    .kv-val.muted {
      color: var(--text-secondary);
    }

    .detail-foot {
      margin-top: 4px;
      padding-top: 10px;
      border-top: 1px solid var(--border-hairline);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }

    /* ---------- Split & Insights Grids (Slides 2, 3, 4) ---------- */
    .split-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
      gap: 20px;
      align-items: start;
    }

    .split-grid.is-single {
      grid-template-columns: minmax(0, 0.82fr) minmax(0, 1.18fr);
      align-items: stretch;
    }

    .insights-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.18fr) minmax(0, 0.82fr);
      gap: 20px;
      align-items: start;
    }

    .insights-grid.is-balanced {
      grid-template-columns: repeat(2, minmax(0, 1fr));
      align-items: stretch;
    }

    .action-grid {
      display: grid;
      grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
      gap: 20px;
      align-items: start;
      margin-bottom: 20px;
    }

    .severe-row-body {
      flex: 1;
      min-width: 0;
      display: flex;
      flex-direction: column;
      gap: 7px;
    }

    .severe-top {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
      min-width: 0;
    }

    .severe-top .row-name {
      min-width: 0;
      flex: 1;
    }

    .sub-divider {
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px solid var(--border-hairline);
      font-size: 12px;
      font-weight: 600;
      color: var(--text-muted);
    }

    .alert-banner {
      margin-bottom: 12px;
      padding: 12px 14px;
      border-radius: var(--radius-md);
      background: var(--status-amber-bg);
      color: #92400E;
      font-size: 13.5px;
      font-weight: 600;
      line-height: 1.5;
    }

    /* ---------- Single-Site Mode (Slide 2) ---------- */
    .pile-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px;
    }

    .pile-card {
      border-radius: var(--radius-lg);
      background: var(--bg-hover);
      border: 1px solid var(--border-hairline);
      padding: 14px 16px;
      min-width: 0;
    }

    .pile-trigger {
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      text-align: left;
    }

    /* ---------- Donut & Root Causes (Slide 3) ---------- */
    .donut-wrap {
      display: flex;
      align-items: center;
      gap: 22px;
      margin-bottom: 18px;
      flex-wrap: wrap;
    }

    .donut-box {
      position: relative;
      width: 152px;
      height: 152px;
      flex-shrink: 0;
    }

    .donut-center {
      position: absolute;
      inset: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      pointer-events: none;
    }

    .donut-total {
      font-size: 28px;
      font-weight: 700;
      letter-spacing: -0.03em;
      line-height: 1.1;
    }

    .donut-caption {
      font-size: 12px;
      color: var(--text-muted);
      margin-top: 2px;
    }

    .cause-summary {
      flex: 1;
      min-width: 220px;
    }

    .cause-verdict {
      margin: 0;
      font-size: 15.5px;
      font-weight: 600;
      line-height: 1.55;
      color: var(--text-primary);
    }

    .zero-line {
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px solid var(--border-hairline);
      font-size: 12px;
      color: var(--text-muted);
      line-height: 1.6;
    }

    .sub-num {
      min-width: 66px;
      width: auto;
      flex-shrink: 0;
      font-size: 21px;
      font-weight: 700;
      letter-spacing: -0.03em;
      white-space: nowrap;
    }

    .sub-num small {
      font-size: 12px;
      font-weight: 500;
      color: var(--text-muted);
      margin-left: 2px;
    }

    /* ---------- Governance & Actions (Slide 4) ---------- */
    .asset-headline {
      margin: 0 0 20px;
      font-size: 16.5px;
      font-weight: 600;
      line-height: 1.45;
      color: var(--text-primary);
      overflow-wrap: anywhere;
      hyphens: auto;
    }

    .asset-metrics {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 18px;
      padding-bottom: 18px;
      border-bottom: 1px solid var(--border-hairline);
      align-items: stretch;
    }

    .asset-metrics > div {
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-width: 0;
    }

    .asset-metric-label {
      font-size: 12.5px;
      line-height: 1.4;
      color: var(--text-muted);
      font-weight: 500;
      overflow-wrap: anywhere;
    }

    .asset-metric-val {
      font-size: clamp(26px, 2.8vw, 32px);
      font-weight: 700;
      letter-spacing: -0.03em;
      line-height: 1.15;
      margin-top: 6px;
      white-space: nowrap;
    }

    .asset-metric-sub {
      font-size: 12px;
      color: var(--text-muted);
      margin-top: 3px;
      overflow-wrap: anywhere;
    }

    .batch-table-wrap {
      margin-top: 12px;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
    }

    .batch-table {
      width: 100%;
      min-width: 460px;
      border-collapse: collapse;
      font-size: 12px;
      text-align: left;
    }

    .batch-table th, .batch-table td {
      padding: 8px 6px;
      border-bottom: 1px solid var(--border-hairline);
    }

    .batch-table th {
      font-weight: 600;
      color: var(--text-muted);
      white-space: nowrap;
    }

    .batch-table tr:last-child td { border-bottom: none; }
    .batch-table .num { text-align: right; white-space: nowrap; }

    .action-stack {
      display: flex;
      flex-direction: column;
      gap: 14px;
    }

    .action-card {
      padding: 20px 24px;
    }

    .action-trigger {
      width: 100%;
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 14px;
      text-align: left;
    }

    .action-left {
      display: flex;
      align-items: flex-start;
      gap: 14px;
      min-width: 0;
    }

    .action-step {
      font-size: 24px;
      font-weight: 700;
      letter-spacing: -0.03em;
      line-height: 1.1;
      color: var(--accent-blue);
      flex-shrink: 0;
    }

    .action-title {
      margin: 0;
      font-size: 15.5px;
      font-weight: 600;
      color: var(--text-primary);
      line-height: 1.4;
    }

    .action-owner {
      font-size: 12.5px;
      color: var(--text-muted);
      margin-top: 4px;
    }

    .action-detail {
      margin: 12px 0 0;
      padding: 12px 0 0 38px;
      border-top: 1px solid var(--border-hairline);
      font-size: 13.5px;
      line-height: 1.68;
      color: var(--text-secondary);
    }

    .download-card {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 20px;
      flex-wrap: wrap;
    }

    .download-title {
      margin: 0;
      font-size: 18px;
      font-weight: 700;
      letter-spacing: -0.02em;
    }

    .download-desc {
      margin: 6px 0 0;
      font-size: 13.5px;
      color: var(--text-secondary);
      max-width: 640px;
    }

    .download-cta {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      padding: 12px 24px;
      border-radius: 999px;
      background: var(--text-primary);
      color: #FFFFFF;
      font-size: 14px;
      font-weight: 600;
      white-space: nowrap;
      box-shadow: 0 8px 20px -10px rgba(0, 0, 0, 0.35);
      transition: background 160ms ease, transform 160ms var(--ease-out);
    }

    .download-cta:hover { background: #000000; transform: translateY(-1px); }

    .report-footnote {
      margin-top: 22px;
      font-size: 12px;
      color: var(--text-muted);
      text-align: center;
    }

    /* ---------- Healthy Empty State ---------- */
    .empty-state {
      text-align: center;
      padding: 36px 20px;
    }

    .empty-icon {
      width: 44px;
      height: 44px;
      border-radius: 999px;
      background: var(--status-green-bg);
      color: var(--status-green);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      margin-bottom: 12px;
    }

    .empty-title {
      margin: 0;
      font-size: 16.5px;
      font-weight: 600;
      color: var(--text-primary);
    }

    .empty-sub {
      margin: 6px 0 0;
      font-size: 13px;
      color: var(--text-muted);
    }

    /* ---------- Slide-Over Drawer ---------- */
    .drawer-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.3);
      backdrop-filter: blur(4px);
      -webkit-backdrop-filter: blur(4px);
      z-index: 100;
      opacity: 0;
      pointer-events: none;
      transition: opacity 220ms ease;
    }

    .drawer-backdrop.open {
      opacity: 1;
      pointer-events: auto;
    }

    .drawer {
      position: fixed;
      top: 0;
      right: 0;
      bottom: 0;
      width: min(540px, 100vw);
      background: var(--bg-card);
      z-index: 110;
      display: flex;
      flex-direction: column;
      box-shadow: -16px 0 42px -12px rgba(0, 0, 0, 0.16);
      transform: translateX(100%);
      transition: transform 300ms var(--ease-out);
    }

    .drawer.open {
      transform: translateX(0);
    }

    .drawer-head {
      padding: 18px 22px;
      border-bottom: 1px solid var(--border-hairline);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-shrink: 0;
    }

    .drawer-title {
      margin: 0;
      font-size: 16px;
      font-weight: 600;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .drawer-close {
      width: 34px;
      height: 34px;
      border-radius: 999px;
      background: var(--bg-subtle);
      color: var(--text-secondary);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }

    .drawer-close:hover { background: #E5E5EA; color: var(--text-primary); }

    .drawer-toolbar {
      padding: 14px 22px;
      background: var(--bg-hover);
      border-bottom: 1px solid var(--border-hairline);
      display: flex;
      flex-direction: column;
      gap: 10px;
      flex-shrink: 0;
    }

    .search-box {
      display: flex;
      align-items: center;
      gap: 8px;
      background: var(--bg-card);
      border: 1px solid var(--border-strong);
      border-radius: 12px;
      padding: 9px 12px;
    }

    .search-box input {
      width: 100%;
      border: none;
      outline: none;
      background: transparent;
      font-size: 14px;
      color: var(--text-primary);
    }

    .region-tabs {
      display: flex;
      align-items: center;
      gap: 6px;
      overflow-x: auto;
      scrollbar-width: none;
    }

    .region-tabs::-webkit-scrollbar { display: none; }

    .region-tab {
      padding: 5px 12px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      background: var(--bg-card);
      border: 1px solid var(--border-hairline);
      color: var(--text-secondary);
      white-space: nowrap;
      flex-shrink: 0;
    }

    .region-tab.active {
      background: var(--text-primary);
      border-color: var(--text-primary);
      color: #FFFFFF;
    }

    .drawer-body {
      flex: 1;
      overflow-y: auto;
      padding: 6px 22px 16px;
    }

    .drawer-item {
      padding: 14px 0;
      border-bottom: 1px solid var(--border-hairline);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .drawer-item:last-child { border-bottom: none; }

    .drawer-item-top {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 10px;
    }

    .drawer-foot {
      padding: 14px 22px;
      background: var(--bg-hover);
      border-top: 1px solid var(--border-hairline);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-shrink: 0;
    }

    /* ---------- Toast ---------- */
    .toast {
      position: fixed;
      left: 50%;
      bottom: max(24px, env(safe-area-inset-bottom));
      transform: translateX(-50%) translateY(16px);
      background: rgba(29, 29, 31, 0.92);
      color: #FFFFFF;
      padding: 11px 20px;
      border-radius: 999px;
      font-size: 13.5px;
      font-weight: 500;
      z-index: 140;
      opacity: 0;
      pointer-events: none;
      transition: opacity 180ms var(--ease-out), transform 180ms var(--ease-out);
      white-space: nowrap;
      box-shadow: var(--shadow-float);
    }

    .toast.show { opacity: 1; transform: translateX(-50%) translateY(0); }

    @media (max-width: 1024px) {
      .nav-pill { padding: 5px 12px; font-size: 12.5px; }
      .brand-title { font-size: 15px; }
    }

    @media (max-width: 960px) {
      .split-grid, .split-grid.is-single, .insights-grid, .insights-grid.is-balanced, .action-grid {
        grid-template-columns: 1fr;
      }
    }

    @media (max-width: 767px) {
      .topbar-inner {
        padding: 9px 16px 9px;
        gap: 7px;
      }
      .brand-title {
        font-size: 14px;
      }
      .nav-capsule-wrap {
        width: 100%;
      }
      .nav-capsule {
        width: 100%;
        padding: 3px;
      }
      .nav-pill {
        flex: 0 0 auto;
        text-align: center;
        padding: 5px 12px;
        font-size: 12px;
      }
      .slide {
        min-height: auto;
        justify-content: flex-start;
        padding: 34px 16px 46px;
        scroll-margin-top: 94px;
      }
      .slide:first-child {
        min-height: auto;
        justify-content: flex-start;
        padding-top: 22px;
        padding-bottom: 42px;
      }
      .slide:last-child { padding-bottom: 112px; }
      .slide + .slide::before { left: 16px; right: 16px; }
      .card, .kpi-card, .group-card, .funnel-card, .download-card, .action-card {
        padding: 18px;
        border-radius: 20px;
      }
      .funnel-grid, .asset-metrics, .pile-grid { grid-template-columns: 1fr; gap: 14px; }
      .tier-grid { gap: 8px; }
      .tier-card { padding: 13px 11px; border-radius: 16px; }
      .tier-name { font-size: 11.5px; }
      .tier-count { font-size: 21px; }
      .action-detail { padding-left: 0; }
      .download-cta { width: 100%; white-space: normal; text-align: center; }
      .drawer {
        top: 8vh;
        width: 100vw;
        border-radius: 24px 24px 0 0;
        transform: translateY(100%);
      }
      .drawer.open { transform: translateY(0); }
      .drawer-foot { flex-wrap: wrap; }
    }

    @media (max-width: 540px) {
      .kpi-grid { grid-template-columns: 1fr; gap: 12px; }
      .group-actions { width: 100%; }
      .group-actions .btn-soft { flex: 1; }
      html:not([data-locale="zh-CN"]):not([data-locale="zh-Hant"]) .kv-row {
        grid-template-columns: 1fr;
        gap: 2px;
      }
    }

    @media (prefers-reduced-motion: reduce) {
      html { scroll-behavior: auto; }
      .slide { opacity: 1; transform: none; transition: none; }
      .acc-body, .acc-chevron, .drawer, .drawer-backdrop, .toast { transition: none; }
    }
  </style>
</head>
<body>
  <header class="topbar" id="topbar">
    <div class="topbar-inner">
      <div class="topbar-row-title">
        <div class="brand-title" id="topbar-title"></div>
      </div>
      <div class="topbar-row-nav">
        <div class="nav-capsule-wrap" id="nav-capsule-wrap">
          <nav class="nav-capsule"  id="desktop-nav"></nav>
        </div>
      </div>
    </div>
    <div class="scroll-progress" aria-hidden="true">
      <div class="scroll-progress-bar" id="scroll-progress-bar"></div>
    </div>
  </header>

  <nav class="scroll-rail"  id="scroll-rail"></nav>

  <main class="stage" id="stage">
    <section class="slide is-visible" id="slide-0" ></section>
    <section class="slide" id="slide-1" ></section>
    <section class="slide" id="slide-2" ></section>
    <section class="slide" id="slide-3" ></section>
    <section class="slide" id="slide-4" ></section>
  </main>

  <div class="drawer-backdrop" id="drawer-backdrop"></div>
  <aside class="drawer" id="drawer" aria-hidden="true">
    <div class="drawer-head">
      <h3 class="drawer-title" id="drawer-title"></h3>
      <button class="drawer-close" id="drawer-close" >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
      </button>
    </div>
    <div class="drawer-toolbar">
      <div class="search-box">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#86868B" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line></svg>
        <input id="drawer-search" type="search"  autocomplete="off" />
      </div>
      <div class="region-tabs" id="drawer-regions"></div>
    </div>
    <div class="drawer-body" id="drawer-body"></div>
    <div class="drawer-foot">
      <span class="row-short tabular" id="drawer-count-label" style="margin:0;"></span>
      <button class="btn-soft btn-primary-soft" id="drawer-copy-all"></button>
    </div>
  </aside>

  <div class="toast" id="toast" role="status" aria-live="polite"></div>

"""  # noqa: E501

_READER = r"""    (function () {
      const CHEVRON_SVG = '<svg class="acc-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"></polyline></svg>';
      const CHECK_SVG = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"></polyline></svg>';
      const SEARCH_SVG = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line></svg>';
      const DOWNLOAD_SVG = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line></svg>';

      const NAV_KEYS = [
        "nav.overview",
        "nav.dispatch",
        "nav.focus",
        "nav.insights",
        "nav.actions"
      ];

      function resolveInitialLocale() {
        const packs = window.REPORT_I18N || {};
        if (window.REPORT_LOCALE && packs[window.REPORT_LOCALE]) return window.REPORT_LOCALE;
        if (packs["zh-CN"]) return "zh-CN";
        const first = Object.keys(packs)[0];
        return first || "zh-CN";
      }

      const state = {
        locale: resolveInitialLocale(),
        activeSlide: 0,
        activeTier: "p0",
        isGliding: false,
        drawerOpen: false,
        drawerTitle: "",
        drawerPriority: "P0",
        drawerItems: [],
        drawerFiltered: [],
        drawerRenderedCount: 0,
        drawerQuery: "",
        drawerRegion: "__ALL__"
      };
      const DRAWER_BATCH_SIZE = 50;

      const elTopbar = document.getElementById("topbar");
      const elTopTitle = document.getElementById("topbar-title");
      const elNavWrap = document.getElementById("nav-capsule-wrap");
      const elDesktopNav = document.getElementById("desktop-nav");
      const elScrollRail = document.getElementById("scroll-rail");
      const elProgressBar = document.getElementById("scroll-progress-bar");
      const elDrawer = document.getElementById("drawer");
      const elBackdrop = document.getElementById("drawer-backdrop");
      const elDrawerTitle = document.getElementById("drawer-title");
      const elDrawerClose = document.getElementById("drawer-close");
      const elDrawerSearch = document.getElementById("drawer-search");
      const elDrawerRegions = document.getElementById("drawer-regions");
      const elDrawerBody = document.getElementById("drawer-body");
      const elDrawerCount = document.getElementById("drawer-count-label");
      const elDrawerCopyAll = document.getElementById("drawer-copy-all");
      const elToast = document.getElementById("toast");
      const slides = [0, 1, 2, 3, 4].map(function (i) { return document.getElementById("slide-" + i); });

      let toastTimer = null;
      let scrollRafId = null;
      let glideRafId = null;
      let slideObserver = null;
      const prefersReducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

      function currentPack() {
        const packs = window.REPORT_I18N || {};
        return packs[state.locale] || packs["zh-CN"] || {};
      }

      function t(key, vars) {
        const packs = window.REPORT_I18N || {};
        let val = currentPack()[key];
        if (val === undefined && packs["zh-CN"]) val = packs["zh-CN"][key];
        if (val === undefined) val = key;
        if (typeof val !== "string" || !vars) return val;
        return val.replace(/\{(\w+)\}/g, function (_, k) {
          return vars[k] !== undefined ? String(vars[k]) : "";
        });
      }

      function esc(str) {
        if (str === null || str === undefined) return "";
        return String(str)
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;")
          .replace(/'/g, "&#39;");
      }

      function showToast(msg) {
        elToast.textContent = msg;
        elToast.classList.add("show");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { elToast.classList.remove("show"); }, 2200);
      }

      function copyText(text, successMsg) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text)
            .then(function () { showToast(successMsg); })
            .catch(function () { fallbackCopy(text, successMsg); });
        } else {
          fallbackCopy(text, successMsg);
        }
      }

      function fallbackCopy(text, successMsg) {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        try {
          showToast(document.execCommand("copy") ? successMsg : t("toast.copyNotSupported"));
        } catch (e) {
          showToast(t("toast.copyNotSupported"));
        }
        document.body.removeChild(ta);
      }

      function firstSentence(text, maxLen) {
        if (!text) return "";
        const str = String(text).trim();
        const idx = str.search(/[。；;\.!\?]/);
        const first = idx > 8 ? str.slice(0, idx) : str;
        const limit = ["zh-CN", "zh-Hant"].includes(state.locale) ? (maxLen || 36) : Math.round((maxLen || 36) * 2.1);
        return first.length > limit ? (first.slice(0, limit) + "…") : first;
      }

      function formatSiteDispatchText(site, priorityLabel, dateRange) {
        return [
          "[" + priorityLabel + "] " + site.name,
          t("common.dateLabel") + ": " + dateRange,
          site.pile_code ? (t("dispatch.kvRegionPile") + ": " + site.pile_code) : null,
          t("dispatch.kvIssue") + ": " + site.metric_value + " · " + site.issue_plain,
          t("dispatch.kvSpare") + ": " + (site.spare_parts || "-"),
          t("dispatch.kvFirstAction") + ": " + site.first_action
        ].filter(Boolean).join("\n");
      }

      function joinMeta(parts) {
        return parts.filter(Boolean).map(esc).join(" · ") || "—";
      }

      function rateTone(rate, greenAt, amberAt, nullLabel) {
        if (rate === null || rate === undefined) return { cls: "tone-muted", label: nullLabel || t("kpi.toneNoOrder") };
        if (rate >= greenAt) return { cls: "tone-green", label: t("kpi.toneGood") };
        if (rate >= amberAt) return { cls: "tone-amber", label: t("kpi.toneImprove") };
        return { cls: "tone-red", label: t("kpi.toneLow") };
      }

      function countTone(n, hasOperatingAssets) {
        if (n === 0) return hasOperatingAssets ? { cls: "tone-green", label: t("kpi.toneHealthy") } : { cls: "tone-muted", label: "—" };
        if (n <= 5) return { cls: "tone-amber", label: t("kpi.tonePending") };
        return { cls: "tone-red", label: t("kpi.toneUrgent") };
      }

      /* ---------- Topbar Horizontal Scroll Sync & Edge Fade Masks ---------- */
      function updateCapsuleFades() {
        if (!elNavWrap || !elDesktopNav) return;
        const maxLeft = elDesktopNav.scrollWidth - elDesktopNav.clientWidth;
        const hasOverflow = maxLeft > 4;
        const leftFade = hasOverflow && elDesktopNav.scrollLeft > 4;
        const rightFade = hasOverflow && elDesktopNav.scrollLeft < maxLeft - 4;
        elNavWrap.classList.toggle("fade-left", leftFade);
        elNavWrap.classList.toggle("fade-right", rightFade);
      }

      function centerScrollChild(container, child, instant) {
        if (!container || !child) return;
        const maxLeft = Math.max(0, container.scrollWidth - container.clientWidth);
        if (maxLeft <= 2) {
          if (container === elDesktopNav) updateCapsuleFades();
          return;
        }
        const cRect = container.getBoundingClientRect();
        const eRect = child.getBoundingClientRect();
        const childCenter = (eRect.left - cRect.left) + container.scrollLeft + eRect.width / 2;
        const targetLeft = Math.max(0, Math.min(maxLeft, childCenter - container.clientWidth / 2));
        container.scrollTo({
          left: targetLeft,
          behavior: (instant || prefersReducedMotion) ? "auto" : "smooth"
        });
        if (container === elDesktopNav) {
          requestAnimationFrame(updateCapsuleFades);
          setTimeout(updateCapsuleFades, 260);
        }
      }

      function syncCapsuleScroll(idx, instant) {
        const activeBtn = elDesktopNav && elDesktopNav.querySelector('[data-go-slide="' + idx + '"]');
        centerScrollChild(elDesktopNav, activeBtn, instant);
      }

      /* ---------- Navigation & Smooth Scroll Glide ---------- */
      function renderNavChrome() {
        const labels = NAV_KEYS.map(function (k) { return t(k); });
        elDesktopNav.setAttribute("aria-label", t("nav.ariaLabel"));
        elScrollRail.setAttribute("aria-label", t("nav.railAriaLabel"));
        elDrawerClose.setAttribute("aria-label", t("drawer.closeAria"));
        elDrawerSearch.setAttribute("placeholder", t("drawer.searchPlaceholder"));
        elDrawerCopyAll.textContent = t("drawer.copyAll");

        elDesktopNav.innerHTML = labels.map(function (label, i) {
          return '<button type="button" class="nav-pill' + (i === state.activeSlide ? " active" : "") + '" data-go-slide="' + i + '">' + esc(label) + "</button>";
        }).join("");

        elScrollRail.innerHTML = labels.map(function (label, i) {
          return '<button type="button" class="rail-dot' + (i === state.activeSlide ? " active" : "") + '" data-go-slide="' + i + '" title="' + esc(label) + '" aria-label="' + esc(label) + '"></button>';
        }).join("");

        slides.forEach(function (s, i) {
          if (s && labels[i]) s.setAttribute("aria-label", labels[i]);
        });

        syncActiveNavUI(state.activeSlide, true);
        requestAnimationFrame(function () {
          syncCapsuleScroll(state.activeSlide, true);
          updateCapsuleFades();
        });
      }

      function syncActiveNavUI(idx, instantCapsule) {
        state.activeSlide = idx;
        elDesktopNav.querySelectorAll("[data-go-slide]").forEach(function (btn) {
          btn.classList.toggle("active", Number(btn.getAttribute("data-go-slide")) === idx);
        });
        elScrollRail.querySelectorAll("[data-go-slide]").forEach(function (dot) {
          dot.classList.toggle("active", Number(dot.getAttribute("data-go-slide")) === idx);
        });
        syncCapsuleScroll(idx, !!instantCapsule);
      }

      function cancelSmoothGlide() {
        if (glideRafId) {
          cancelAnimationFrame(glideRafId);
          glideRafId = null;
        }
        state.isGliding = false;
      }

      function revealVisibleSlides() {
        const vh = window.innerHeight || 800;
        slides.forEach(function (s, idx) {
          const rect = s.getBoundingClientRect();
          if (idx === 0 || (rect.top < vh + 80 && rect.bottom > -40)) {
            s.classList.add("is-visible");
          }
        });
      }

      function smoothScrollToSlide(idx, instant) {
        const clamped = Math.max(0, Math.min(slides.length - 1, idx));
        const target = slides[clamped];
        if (!target) return;
        target.classList.add("is-visible");
        const topbarH = elTopbar ? elTopbar.offsetHeight : 94;
        const targetTop = clamped === 0 ? 0 : Math.max(0, target.getBoundingClientRect().top + window.scrollY - topbarH);
        cancelSmoothGlide();
        const startY = window.scrollY || document.documentElement.scrollTop || 0;
        const delta = targetTop - startY;
        syncActiveNavUI(clamped, false);

        if (instant || prefersReducedMotion || Math.abs(delta) < 2) {
          window.scrollTo({ top: targetTop, behavior: "instant" });
          revealVisibleSlides();
          updateScrollSpy();
          return;
        }

        state.isGliding = true;
        const duration = Math.min(700, Math.max(420, Math.abs(delta) * 0.3));
        const startTime = performance.now();
        function step(now) {
          const tNorm = Math.min(1, (now - startTime) / duration);
          const eased = 1 - Math.pow(1 - tNorm, 3.6);
          window.scrollTo(0, Math.round(startY + delta * eased));
          if (tNorm < 1) {
            glideRafId = requestAnimationFrame(step);
          } else {
            glideRafId = null;
            state.isGliding = false;
            revealVisibleSlides();
            updateScrollSpy();
          }
        }
        glideRafId = requestAnimationFrame(step);
      }

      function initSlideObserver() {
        if (slideObserver) slideObserver.disconnect();
        if (!("IntersectionObserver" in window)) {
          slides.forEach(function (s) { s.classList.add("is-visible"); });
          return;
        }
        slideObserver = new IntersectionObserver(function (entries) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting) entry.target.classList.add("is-visible");
          });
        }, { threshold: 0.01, rootMargin: "0px 0px 80px 0px" });

        slides.forEach(function (s) { slideObserver.observe(s); });
        revealVisibleSlides();
      }

      function updateScrollSpy() {
        const doc = document.documentElement;
        const maxScroll = Math.max(1, doc.scrollHeight - window.innerHeight);
        const scrollY = Math.max(0, window.scrollY || doc.scrollTop || 0);
        const progress = Math.min(1, scrollY / maxScroll);
        if (elProgressBar) {
          elProgressBar.style.transform = "scaleX(" + progress.toFixed(4) + ")";
        }

        revealVisibleSlides();
        if (state.isGliding) return;

        const topbarH = elTopbar ? elTopbar.offsetHeight : 94;
        let current = 0;
        if (scrollY >= maxScroll - 24) {
          current = slides.length - 1;
        } else {
          const focusLine = topbarH + window.innerHeight * 0.28;
          slides.forEach(function (s, i) {
            if (s.getBoundingClientRect().top <= focusLine) current = i;
          });
        }
        if (current !== state.activeSlide) {
          syncActiveNavUI(current, false);
        }
      }

      /* ---------- Slide 0: Overview & Denoise Funnel ---------- */
      function renderSlide0(d) {
        const m = d.meta;
        const o = d.overview;
        const dn = o.denoise;
        const availTone = rateTone(o.availability_rate, 95, 88, "—");
        const orderTone = rateTone(o.order_success_rate, 95, 90);
        const hasOperatingAssets = m.pile_count > 0;
        const faultTone = countTone(o.unrecovered_faults, hasOperatingAssets);
        const offlineTone = countTone(o.offline_piles, hasOperatingAssets);

        const orderValHtml = o.order_success_rate === null
          ? '<span class="tone-muted">—</span>'
          : (o.order_success_rate.toFixed(2) + '<span class="kpi-unit">%</span>');

        const availFact = o.availability_rate === null || o.unavailable_days === null ? "—" : o.unavailable_days > 0 ? t("kpi.availFactLoss", { days: o.unavailable_days }) : t("kpi.availFactZero");
        const orderFact = o.valid_orders > 0
          ? t("kpi.orderFactSome", { done: o.completed_orders, valid: o.valid_orders, abn: o.effective_abnormal_orders })
          : t("kpi.orderFactZero");
        const faultFact = o.unrecovered_faults > 0
          ? t("kpi.faultFactSome", { p0: d.dispatch.p0_count })
          : hasOperatingAssets ? t("kpi.faultFactZero") : "—";
        const offlineFact = !hasOperatingAssets && !o.offline_piles
          ? "—"
          : o.offline_piles > 0
            ? (m.pile_count > 0 && o.offline_piles <= m.pile_count
                ? t("kpi.offlineFactSome", { total: m.pile_count, pct: ((o.offline_piles / m.pile_count) * 100).toFixed(1) })
                : "—")
            : t("kpi.offlineFactZero");

        const rawOrderBase = Math.max(1, dn.raw_abnormal_orders);
        const filteredOrderPct = Math.round((dn.filtered_business_stops / rawOrderBase) * 100);
        const effectiveOrderPct = Math.max(0, 100 - filteredOrderPct);

        const rawAlertBase = Math.max(1, dn.new_alerts);
        const mergedAlerts = Math.max(0, dn.new_alerts - dn.folded_fault_clusters);
        const mergedAlertPct = dn.new_alerts > 0 ? Math.round((mergedAlerts / rawAlertBase) * 100) : 100;
        const clusterPct = dn.new_alerts > 0 ? Math.max(0, 100 - mergedAlertPct) : 0;

        slides[0].innerHTML =
          '<div class="hero-block">' +
            '<div class="hero-meta tabular">' +
              "<span>" + esc(m.date_start) + " " + esc(t("common.dateTo")) + " " + esc(m.date_end) + "</span>" +
              '<span class="meta-sep">·</span>' +
              "<span>" + esc(m.site_count) + " " + esc(t("common.sitesUnit")) + " / " + esc(m.pile_count) + " " + esc(t("common.pilesUnit")) + " / " + esc(m.gun_count) + " " + esc(t("common.gunsUnit")) + "</span>" +
              '<span class="meta-sep">·</span>' +
              "<span>" + esc(m.scope_label) + "</span>" +
            "</div>" +
            '<h1 class="hero-headline">' + esc(o.headline) + "</h1>" +
            '<div class="inline-expand" data-acc-item>' +
              '<button type="button" class="inline-trigger" data-acc-trigger aria-expanded="false"><span>' + esc(t("hero.readDetailed")) + "</span>" + CHEVRON_SVG + "</button>" +
              '<div class="acc-body"><div class="acc-inner"><p class="hero-subtext">' + esc(o.subtext) + " (" + esc(t("hero.dataCutoff", { time: m.data_cutoff || m.generated_at })) + ")</p></div></div>" +
            "</div>" +
          "</div>" +

          '<div class="kpi-grid">' +
            '<article class="kpi-card">' +
              '<div class="kpi-head"><span class="kpi-label">' + esc(t("kpi.avail")) + '</span><span class="kpi-status ' + availTone.cls + '">' + esc(availTone.label) + "</span></div>" +
              '<div class="kpi-value tabular">' + (o.availability_rate === null ? "—" : o.availability_rate.toFixed(2) + '<span class="kpi-unit">%</span>') + "</div>" +
              '<div class="kpi-fact tabular">' + esc(availFact) + "</div>" +
            "</article>" +
            '<article class="kpi-card">' +
              '<div class="kpi-head"><span class="kpi-label">' + esc(t("kpi.order")) + '</span><span class="kpi-status ' + orderTone.cls + '">' + esc(orderTone.label) + "</span></div>" +
              '<div class="kpi-value tabular">' + orderValHtml + "</div>" +
              '<div class="kpi-fact tabular">' + esc(orderFact) + "</div>" +
            "</article>" +
            '<article class="kpi-card">' +
              '<div class="kpi-head"><span class="kpi-label">' + esc(t("kpi.fault")) + '</span><span class="kpi-status ' + faultTone.cls + '">' + esc(faultTone.label) + "</span></div>" +
              '<div class="kpi-value tabular ' + faultTone.cls + '">' + esc(o.unrecovered_faults) + '<span class="kpi-unit">' + esc(t("common.itemsUnit")) + "</span></div>" +
              '<div class="kpi-fact tabular">' + esc(faultFact) + "</div>" +
            "</article>" +
            '<article class="kpi-card">' +
              '<div class="kpi-head"><span class="kpi-label">' + esc(t("kpi.offline")) + '</span><span class="kpi-status ' + offlineTone.cls + '">' + esc(offlineTone.label) + "</span></div>" +
              '<div class="kpi-value tabular ' + offlineTone.cls + '">' + esc(o.offline_piles) + '<span class="kpi-unit">' + esc(t("common.pilesCountUnit")) + "</span></div>" +
              '<div class="kpi-fact tabular">' + esc(offlineFact) + "</div>" +
            "</article>" +
          "</div>" +

          '<article class="funnel-card" data-acc-item>' +
            '<div class="funnel-head">' +
              '<h2 class="card-title" style="margin:0;">' + esc(t("funnel.title")) + "</h2>" +
              '<button type="button" class="inline-trigger" data-acc-trigger aria-expanded="false"><span>' + esc(t("funnel.detailBtn")) + "</span>" + CHEVRON_SVG + "</button>" +
            "</div>" +
            '<div class="funnel-grid">' +
              "<div>" +
                '<div class="funnel-item-top"><span class="funnel-verdict">' + esc(t("funnel.orderVerdict", { n: dn.filtered_business_stops })) + '</span><span class="funnel-ratio tabular">' + esc(t("funnel.orderRatio", { raw: dn.raw_abnormal_orders, eff: o.effective_abnormal_orders })) + "</span></div>" +
                '<div class="bar-track"><div class="bar-fill" style="width:' + filteredOrderPct + '%;background:#D1D5DB;"></div><div class="bar-fill" style="width:' + effectiveOrderPct + '%;background:' + (o.effective_abnormal_orders > 0 ? "#0071E3" : "#16A34A") + ';"></div></div>' +
              "</div>" +
              "<div>" +
                '<div class="funnel-item-top"><span class="funnel-verdict">' + esc(mergedAlerts > 0 ? t("funnel.alertVerdict", { n: mergedAlerts }) : t("funnel.alertZero")) + '</span><span class="funnel-ratio tabular">' + esc(t("funnel.alertRatio", { raw: dn.new_alerts, eff: dn.folded_fault_clusters })) + "</span></div>" +
                '<div class="bar-track"><div class="bar-fill" style="width:' + mergedAlertPct + '%;background:#D1D5DB;"></div><div class="bar-fill" style="width:' + clusterPct + '%;background:' + (dn.folded_fault_clusters > 0 ? "#0071E3" : "#16A34A") + ';"></div></div>' +
              "</div>" +
            "</div>" +
            '<div class="acc-body"><div class="acc-inner">' +
              '<div class="funnel-detail-box tabular">' +
                "<div><strong>" + esc(t("funnel.orderExplainLabel")) + "</strong>" + esc(t("funnel.orderExplain", { raw: dn.raw_abnormal_orders, filtered: dn.filtered_business_stops, eff: o.effective_abnormal_orders })) + "</div>" +
                "<div><strong>" + esc(t("funnel.alertExplainLabel")) + "</strong>" + esc(t("funnel.alertExplain", { rawRec: dn.raw_fault_records.toLocaleString(state.locale), newAlerts: dn.new_alerts, clusters: dn.folded_fault_clusters, offline: dn.offline_events, eff: dn.effective_events })) + "</div>" +
              "</div>" +
            "</div></div>" +
          "</article>";
      }

      /* ---------- Slide 1: Dispatch Action Console (P0/P1/P2 Tier Switcher) ---------- */
      function pickDefaultTier(dp) {
        if (dp.p0_count > 0) return "p0";
        if (dp.p1_count > 0) return "p1";
        if (dp.p2_count > 0) return "p2";
        return "p0";
      }

      function renderSlide1(d) {
        const dp = d.dispatch;
        const totalIssues = (Number(dp.p0_count) || 0) + (Number(dp.p1_count) || 0) + (Number(dp.p2_count) || 0);

        if (totalIssues === 0) {
          const hasEvidence = d.meta.site_count > 0 && d.meta.gun_count > 0 &&
            Number.isFinite(d.overview.availability_rate);
          const statusHtml = hasEvidence
            ? '<div class="empty-icon">' + CHECK_SVG + "</div>" +
              '<h3 class="empty-title">' + esc(t("dispatch.healthyTitle")) + "</h3>" +
              '<p class="empty-sub tabular">' + esc(t("dispatch.healthySub")) + "</p>"
            : '<h3 class="empty-title">' + esc(t("dispatch.noEvidence")) + "</h3>";
          slides[1].innerHTML =
            '<div class="slide-head"><h2 class="slide-title">' + esc(t("dispatch.title")) + "</h2></div>" +
            '<article class="card empty-state">' +
              statusHtml +
            "</article>";
          return;
        }

        const activeGroups = dp[state.activeTier + "_groups"] || [];
        const tierTone = state.activeTier === "p0" ? "tone-red" : (state.activeTier === "p1" ? "tone-amber" : "tone-blue");

        const groupsHtml = activeGroups.length === 0
          ? '<article class="card empty-state"><div class="empty-icon">' + CHECK_SVG + '</div><h3 class="empty-title">' + esc(t("dispatch.tierEmpty")) + "</h3></article>"
          : activeGroups.map(function (g, gIdx) {
              const limit = g.preview_limit || 5;
              const previewSites = g.sites.slice(0, limit);
              const hasMore = g.sites.length > limit;
              const rowsHtml = previewSites.map(function (s, sIdx) {
                const shortText = s.short_action || firstSentence(s.first_action, 28) || g.title;
                return (
                  '<div class="acc-item" data-acc-item>' +
                    '<button type="button" class="row-trigger" data-acc-trigger aria-expanded="false">' +
                      '<div class="row-main">' +
                        '<div class="row-name">' + esc(s.name) + "</div>" +
                        '<div class="row-short">' + esc(shortText) + "</div>" +
                      "</div>" +
                      '<div class="row-right">' +
                        '<span class="row-metric tabular ' + tierTone + '">' + esc(s.metric_value) + "</span>" +
                        CHEVRON_SVG +
                      "</div>" +
                    "</button>" +
                    '<div class="acc-body"><div class="acc-inner">' +
                      '<div class="detail-panel">' +
                        '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvRegionPile")) + '</span><span class="kv-val tabular">' + joinMeta([s.region, s.pile_code]) + "</span></div>" +
                        '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvIssue")) + '</span><span class="kv-val muted">' + esc(s.issue_plain) + "</span></div>" +
                        '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvSpare")) + '</span><span class="kv-val">' + esc(s.spare_parts) + "</span></div>" +
                        '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvFirstAction")) + '</span><span class="kv-val"><strong>' + esc(s.first_action) + "</strong></span></div>" +
                        '<div class="detail-foot">' +
                          "<span>" + (s.raw_code ? ('<span class="mono-code">' + esc(t("common.rawCodeLabel")) + " " + esc(s.raw_code) + "</span>") : "") + "</span>" +
                          '<button type="button" class="btn-soft btn-dark" data-copy-site="' + state.activeTier + ":" + gIdx + ":" + sIdx + '">' + esc(t("dispatch.copyWechat")) + "</button>" +
                        "</div>" +
                      "</div>" +
                    "</div></div>" +
                  "</div>"
                );
              }).join("");

              return (
                '<article class="group-card">' +
                  '<div class="group-head">' +
                    '<div class="group-title-wrap">' +
                      '<h3 class="group-title">' + esc(g.title) + "</h3>" +
                      '<span class="group-count tabular ' + tierTone + '">' + esc(g.count) + " " + esc(t("common.sitesUnit")) + "</span>" +
                    "</div>" +
                    '<div class="group-actions">' +
                      '<button type="button" class="btn-soft" data-copy-group="' + state.activeTier + ":" + gIdx + '">' + esc(t("dispatch.copyGroup")) + "</button>" +
                      '<button type="button" class="btn-soft btn-primary-soft" data-open-group="' + state.activeTier + ":" + gIdx + '">' + esc(hasMore ? t("dispatch.allSitesBtn", { n: g.count }) : t("dispatch.searchDetailBtn")) + "</button>" +
                    "</div>" +
                  "</div>" +
                  '<div class="prep-row" data-acc-item>' +
                    '<button type="button" class="prep-trigger" data-acc-trigger aria-expanded="false"><span>' + esc(t("dispatch.prepPrefix")) + esc(g.spare_parts) + "</span>" + CHEVRON_SVG + "</button>" +
                    '<div class="acc-body"><div class="acc-inner"><p class="prep-detail">' + esc(g.action_summary) + "</p></div></div>" +
                  "</div>" +
                  "<div>" + rowsHtml + "</div>" +
                "</article>"
              );
            }).join("");

        slides[1].innerHTML =
          '<div class="slide-head">' +
            '<h2 class="slide-title">' + esc(t("dispatch.title")) + "</h2>" +
            '<button type="button" class="btn-soft btn-primary-soft" id="btn-global-search">' + SEARCH_SVG + "<span>" + esc(t("dispatch.searchAllBtn", { n: totalIssues })) + "</span></button>" +
          "</div>" +
          '<div class="tier-grid">' +
            '<button type="button" class="tier-card' + (state.activeTier === "p0" ? " active" : "") + '" data-tier="p0"><span class="tier-name">' + esc(t("dispatch.tierP0")) + '</span><span class="tier-count tabular tone-red">' + esc(dp.p0_count) + "<small>" + esc(t("common.sitesUnit")) + "</small></span></button>" +
            '<button type="button" class="tier-card' + (state.activeTier === "p1" ? " active" : "") + '" data-tier="p1"><span class="tier-name">' + esc(t("dispatch.tierP1")) + '</span><span class="tier-count tabular tone-amber">' + esc(dp.p1_count) + "<small>" + esc(t("common.sitesUnit")) + "</small></span></button>" +
            '<button type="button" class="tier-card' + (state.activeTier === "p2" ? " active" : "") + '" data-tier="p2"><span class="tier-name">' + esc(t("dispatch.tierP2")) + '</span><span class="tier-count tabular tone-blue">' + esc(dp.p2_count) + "<small>" + esc(t("common.sitesUnit")) + "</small></span></button>" +
          "</div>" +
          '<div class="group-stack">' + groupsHtml + "</div>";
      }

      /* ---------- Slide 2: High-Risk Focus & Fake-Online / Single-Site Diagnosis ---------- */
      function renderSlide2(d) {
        const f = d.focus;
        const isSingle = d.meta.site_count <= 1 || (!!f.single_site_detail && f.severe_sites.length === 0 && f.fake_online_sites.length === 0);

        if (isSingle && f.single_site_detail) {
          const sd = f.single_site_detail;
          const isHealthy = sd.status === "healthy";
          const isFault = sd.status === "fault";
          const statusTone = isHealthy ? "tone-green" : (isFault ? "tone-red" : "tone-muted");
          const statusKey = isHealthy ? "focus.singleHealthy" : (isFault ? "focus.singleFault" : "focus.singleUnknown");
          const pilesHtml = sd.piles.map(function (p) {
            const toneCls = p.status_tone === "green" ? "tone-green" : (p.status_tone === "amber" ? "tone-amber" : "tone-red");
            return (
              '<div class="pile-card" data-acc-item>' +
                '<button type="button" class="pile-trigger" data-acc-trigger aria-expanded="false">' +
                  '<div class="row-main"><div class="row-name tabular">' + esc(p.pile_code) + '</div><div class="row-short tabular">' + joinMeta([p.gun_code, p.duration_text]) + "</div></div>" +
                  '<div class="row-right"><span class="kpi-status ' + toneCls + '">' + esc(p.status_label) + "</span>" + CHEVRON_SVG + "</div>" +
                "</button>" +
                '<div class="acc-body"><div class="acc-inner">' +
                  '<div style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border-hairline);font-size:12.5px;line-height:1.6;">' +
                    "<div>" + esc(p.fault_plain) + (p.raw_code ? (' <span class="mono-code">' + esc(p.raw_code) + "</span>") : "") + "</div>" +
                    '<div style="color:var(--text-secondary);margin-top:4px;">' + esc(t("focus.advicePrefix")) + esc(p.first_action) + "</div>" +
                  "</div>" +
                "</div></div>" +
              "</div>"
            );
          }).join("");

          slides[2].innerHTML =
            '<div class="slide-head"><h2 class="slide-title">' + esc(sd.site_name) + " · " + esc(t("focus.singleDiagSuffix")) + "</h2></div>" +
            '<div class="split-grid is-single">' +
              '<article class="card">' +
                '<div class="kpi-status ' + statusTone + '" style="margin-bottom:10px;">' + esc(t(statusKey)) + "</div>" +
                '<div class="kpi-value tabular">' + (sd.online_rate === null ? "—" : sd.online_rate.toFixed(2) + '<span class="kpi-unit">' + esc(t("focus.onlineSuffix")) + "</span>") + "</div>" +
                '<div class="row-short tabular" style="margin-top:12px;-webkit-line-clamp:unset;">' + esc(sd.model_summary) + " · " + esc(t("focus.ordersPair", { valid: sd.valid_orders, abn: sd.abnormal_orders })) + "</div>" +
                '<p class="hero-subtext" style="margin-top:14px;">' + esc(sd.summary_note) + "</p>" +
                '<div class="kpi-fact" style="margin-top:16px;">' + esc(sd.unavailable_text) + "</div>" +
              "</article>" +
              '<article class="card">' +
                '<h3 class="card-title">' + esc(t("focus.pileDetailTitle")) + "</h3>" +
                '<div class="pile-grid">' + pilesHtml + "</div>" +
              "</article>" +
            "</div>";
          return;
        }

        const activeSevere = f.severe_sites.filter(function (s) { return !s.is_test_or_closed; });
        const closedSevere = f.severe_sites.filter(function (s) { return !!s.is_test_or_closed; });
        const maxDays = f.severe_sites.reduce(function (acc, item) { return Math.max(acc, item.offline_days || 0); }, 1);

        function renderSevereRow(s, muted) {
          const pct = Math.max(8, Math.min(100, Math.round((s.offline_days / maxDays) * 100)));
          const barColor = muted ? "#9CA3AF" : "#E11D48";
          const numCls = muted ? "tone-muted" : "tone-red";
          const shortFault = s.short_label || firstSentence(s.fault_label, 24);
          return (
            '<div class="acc-item" data-acc-item>' +
              '<button type="button" class="row-trigger" data-acc-trigger aria-expanded="false">' +
                '<div class="severe-row-body">' +
                  '<div class="severe-top"><span class="row-name">' + esc(s.name) + '</span><span class="row-metric tabular ' + numCls + '">' + (s.offline_days === null ? "—" : s.offline_days.toFixed(1)) + " " + esc(t("common.daysUnit")) + "</span></div>" +
                  '<div class="bar-track"><div class="bar-fill" style="width:' + pct + '%;background:' + barColor + ';border-radius:999px;"></div></div>' +
                  '<div class="row-short" style="margin-top:0;">' + esc(shortFault) + "</div>" +
                "</div>" +
                CHEVRON_SVG +
              "</button>" +
              '<div class="acc-body"><div class="acc-inner">' +
                '<div class="detail-panel">' +
                  '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvRegionPile")) + '</span><span class="kv-val tabular">' + joinMeta([s.region, s.pile_code]) + "</span></div>" +
                  '<div class="kv-row"><span class="kv-label">' + esc(t("focus.kvFaultDetail")) + '</span><span class="kv-val muted">' + esc(s.fault_label) + (s.raw_code ? (' <span class="mono-code">' + esc(s.raw_code) + "</span>") : "") + "</span></div>" +
                  '<div class="kv-row"><span class="kv-label">' + esc(t("focus.kvSiteAction")) + '</span><span class="kv-val"><strong>' + esc(s.action_hint) + "</strong></span></div>" +
                "</div>" +
              "</div></div>" +
            "</div>"
          );
        }

        const severeHtml = f.severe_sites.length === 0
          ? '<div class="empty-state"><p class="empty-sub">' + esc(t("focus.noSevere")) + "</p></div>"
          : (
              activeSevere.map(function (s) { return renderSevereRow(s, false); }).join("") +
              (closedSevere.length > 0
                ? ('<div class="sub-divider">' + esc(t("focus.closedDivider")) + "</div>" + closedSevere.map(function (s) { return renderSevereRow(s, true); }).join(""))
                : "")
            );

        const fakeHtml = f.fake_online_sites.length === 0
          ? '<div class="empty-state"><p class="empty-sub">' + esc(t("focus.noFake")) + "</p></div>"
          : f.fake_online_sites.map(function (s) {
              const shortStop = s.short_reason || firstSentence(s.top_stop_reason, 22);
              return (
                '<div class="acc-item" data-acc-item>' +
                  '<button type="button" class="row-trigger" data-acc-trigger aria-expanded="false">' +
                    '<div class="row-main">' +
                      '<div class="row-name">' + esc(s.name) + "</div>" +
                      '<div class="row-short tabular">' + esc(t("focus.onlineShort", { rate: (s.online_rate === null ? "—" : s.online_rate.toFixed(2)) })) + " · " + esc(shortStop) + "</div>" +
                    "</div>" +
                    '<div class="row-right">' +
                      '<span class="row-metric tabular tone-red">' + esc(s.abnormal_orders) + " / " + esc(s.total_orders) + "</span>" +
                      CHEVRON_SVG +
                    "</div>" +
                  "</button>" +
                  '<div class="acc-body"><div class="acc-inner">' +
                    '<div class="detail-panel">' +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("focus.kvStopReason")) + '</span><span class="kv-val muted">' + esc(s.top_stop_reason) + (s.raw_code ? (' <span class="mono-code">' + esc(s.raw_code) + "</span>") : "") + "</span></div>" +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("focus.kvCheckAction")) + '</span><span class="kv-val"><strong>' + esc(s.action_hint) + "</strong></span></div>" +
                    "</div>" +
                  "</div></div>" +
                "</div>"
              );
            }).join("");

        slides[2].innerHTML =
          '<div class="slide-head"><h2 class="slide-title">' + esc(t("focus.title")) + "</h2></div>" +
          '<div class="split-grid">' +
            '<article class="card"><h3 class="card-title">' + esc(t("focus.severeRankTitle")) + "</h3><div>" + severeHtml + "</div></article>" +
            '<article class="card"><h3 class="card-title">' + esc(t("focus.fakeOnlineTitle")) + "</h3>" +
              (f.fake_online_banner ? ('<div class="alert-banner">' + esc(firstSentence(f.fake_online_banner, 30)) + "</div>") : "") +
              "<div>" + fakeHtml + "</div>" +
            "</article>" +
          "</div>";
      }

      /* ---------- Slide 3: Root Causes & Subhealthy Devices ---------- */
      const safeColor = value => /^#[0-9A-Fa-f]{6}$/.test(value) ? value : "#64748B";
      const safeUrl = value => typeof value === "string" && !/[\\\s\x00-\x1f]/.test(value)
        && (/^\/(?!\/)/.test(value) || /^https?:\/\//i.test(value));

      function buildDonutSvg(causes) {
        const total = causes.reduce(function (sum, c) { return sum + (c.count || 0); }, 0);
        const r = 58;
        const circ = 2 * Math.PI * r;
        let offset = 0;

        if (total === 0) {
          return (
            '<div class="donut-box">' +
              '<svg width="152" height="152" viewBox="0 0 152 152"><circle cx="76" cy="76" r="' + r + '" fill="none" stroke="#E5E7EB" stroke-width="16"></circle></svg>' +
              '<div class="donut-center"><div class="donut-total tabular tone-green">0</div><div class="donut-caption">' + esc(t("insights.donutZero")) + "</div></div>" +
            "</div>"
          );
        }

        const segs = causes.filter(function (c) { return c.count > 0; }).map(function (c) {
          const frac = c.count / total;
          const dash = Math.max(2, frac * circ - 2.2);
          const svg = '<circle cx="76" cy="76" r="' + r + '" fill="none" stroke="' + safeColor(c.color) + '" stroke-width="16" stroke-dasharray="' + dash.toFixed(2) + " " + circ.toFixed(2) + '" stroke-dashoffset="' + (-offset).toFixed(2) + '" transform="rotate(-90 76 76)"></circle>';
          offset += frac * circ;
          return svg;
        }).join("");

        return (
          '<div class="donut-box">' +
            '<svg width="152" height="152" viewBox="0 0 152 152"><circle cx="76" cy="76" r="' + r + '" fill="none" stroke="#F3F4F6" stroke-width="16"></circle>' + segs + "</svg>" +
            '<div class="donut-center"><div class="donut-total tabular">' + esc(total) + '</div><div class="donut-caption">' + esc(t("insights.donutEvents")) + "</div></div>" +
          "</div>"
        );
      }

      function renderSlide3(d) {
        const ins = d.insights;
        const activeCauses = ins.root_causes.filter(function (c) { return c.count > 0 || c.affected_orders > 0; });
        const zeroCauses = ins.root_causes.filter(function (c) { return c.count === 0 && !c.affected_orders; });
        const subList = ins.subhealthy_devices || [];
        const shortCauseVerdict = ins.root_cause_short || firstSentence(ins.root_cause_summary, 44);

        const causesHtml = activeCauses.length === 0
          ? '<div class="empty-state"><p class="empty-sub">' + esc(t("insights.noRootCause")) + "</p></div>"
          : activeCauses.map(function (c) {
              const barW = Math.max(3, Math.min(100, c.ratio));
              const impactText = c.affected_orders > 0
                ? t("insights.eventsOrdersImpact", { count: c.count, orders: c.affected_orders })
                : t("insights.eventsImpact", { count: c.count });
              return (
                '<div class="acc-item" data-acc-item>' +
                  '<button type="button" class="row-trigger" data-acc-trigger aria-expanded="false">' +
                    '<div class="severe-row-body">' +
                      '<div class="severe-top"><span class="row-name">' + esc(c.name) + '</span><span class="row-metric tabular">' + c.ratio.toFixed(2) + "%</span></div>" +
                      '<div class="bar-track"><div class="bar-fill" style="width:' + barW + '%;background:' + safeColor(c.color) + ';border-radius:999px;"></div></div>' +
                    "</div>" +
                    CHEVRON_SVG +
                  "</button>" +
                  '<div class="acc-body"><div class="acc-inner">' +
                    '<div class="detail-panel">' +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("insights.kvScale")) + '</span><span class="kv-val tabular">' + esc(impactText) + "</span></div>" +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("insights.kvCause")) + '</span><span class="kv-val muted">' + esc(c.plain_explanation) + "</span></div>" +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("insights.kvEvidence")) + '</span><span class="kv-val">' + esc(c.evidence_plain) + (c.raw_codes ? (' <span class="mono-code">' + esc(c.raw_codes) + "</span>") : "") + "</span></div>" +
                    "</div>" +
                  "</div></div>" +
                "</div>"
              );
            }).join("");

        const zeroLineHtml = zeroCauses.length > 0
          ? '<div class="zero-line">' + esc(t("insights.zeroDetected")) + zeroCauses.map(function (c) { return esc(c.name); }).join(["zh-CN", "zh-Hant"].includes(state.locale) ? "、" : " · ") + "</div>"
          : "";

        const subHtml = subList.length === 0
          ? '<div class="empty-state"><div class="empty-icon">' + CHECK_SVG + '</div><h4 class="empty-title">' + esc(t("insights.noSubhealthy")) + "</h4></div>"
          : subList.map(function (item) {
              const numCls = item.severity === "high" ? "tone-red" : "tone-amber";
              const shortPrevent = item.short_action || firstSentence(item.preventive_action, 26);
              return (
                '<div class="acc-item" data-acc-item>' +
                  '<button type="button" class="row-trigger" data-acc-trigger aria-expanded="false">' +
                    '<div class="sub-num tabular ' + numCls + '">' + esc(item.trigger_count) + "<small>" + esc(t("common.timesUnit")) + "</small></div>" +
                    '<div class="row-main">' +
                      '<div class="row-name">' + esc(item.site_name) + "</div>" +
                      '<div class="row-short">' + esc(shortPrevent) + "</div>" +
                    "</div>" +
                    CHEVRON_SVG +
                  "</button>" +
                  '<div class="acc-body"><div class="acc-inner">' +
                    '<div class="detail-panel">' +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("insights.kvDevice")) + '</span><span class="kv-val tabular">' + esc(item.pile_code) + " · " + esc(item.pattern) + "</span></div>" +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("insights.kvSymptom")) + '</span><span class="kv-val muted">' + esc(item.reason_plain) + (item.raw_code ? (' <span class="mono-code">' + esc(item.raw_code) + "</span>") : "") + "</span></div>" +
                      '<div class="kv-row"><span class="kv-label">' + esc(t("insights.kvPrevent")) + '</span><span class="kv-val"><strong>' + esc(item.preventive_action) + "</strong></span></div>" +
                    "</div>" +
                  "</div></div>" +
                "</div>"
              );
            }).join("");

        const balancedInsights = activeCauses.length === 0 && subList.length === 0;
        slides[3].innerHTML =
          '<div class="slide-head"><h2 class="slide-title">' + esc(t("insights.title")) + "</h2></div>" +
          '<div class="insights-grid' + (balancedInsights ? " is-balanced" : "") + '">' +
            '<article class="card">' +
              '<h3 class="card-title">' + esc(t("insights.rootCauseTitle")) + "</h3>" +
              '<div class="donut-wrap">' +
                buildDonutSvg(ins.root_causes) +
                '<div class="cause-summary" data-acc-item>' +
                  '<p class="cause-verdict">' + esc(shortCauseVerdict) + "</p>" +
                  '<button type="button" class="inline-trigger" data-acc-trigger aria-expanded="false" style="margin-top:8px;"><span>' + esc(t("insights.fullCauseBtn")) + "</span>" + CHEVRON_SVG + "</button>" +
                  '<div class="acc-body"><div class="acc-inner"><p class="prep-detail" style="margin-top:8px;">' + esc(ins.root_cause_summary) + "</p></div></div>" +
                "</div>" +
              "</div>" +
              "<div>" + causesHtml + "</div>" +
              zeroLineHtml +
            "</article>" +
            '<article class="card">' +
              '<h3 class="card-title">' + esc(t("insights.subhealthyTitle")) + "</h3>" +
              "<div>" + subHtml + "</div>" +
            "</article>" +
          "</div>";
      }

      /* ---------- Slide 4: Asset Governance, Priority Actions & Archive Download ---------- */
      function renderSlide4(d) {
        const a = d.assets_and_actions;
        const f = d.report_file;
        const m = d.meta;
        const fwTone = a.firmware_missing_rate > 20 ? "tone-amber" : "tone-green";
        const brTone = a.brand_missing_rate > 20 ? "tone-amber" : "tone-green";

        const batchRows = (a.batches || []).map(function (b) {
          return (
            "<tr>" +
              "<td>" + esc(b.dimension) + "</td>" +
              "<td><strong>" + esc(b.attribute) + "</strong></td>" +
              '<td class="num tabular">' + esc(b.pile_count) + "</td>" +
              '<td class="num tabular">' + esc(b.fault_piles) + "</td>" +
              '<td class="num tabular">' + esc(b.offline_piles) + "</td>" +
              '<td class="num tabular"><strong>' + b.fault_pile_rate.toFixed(2) + "%</strong></td>" +
            "</tr>"
          );
        }).join("");

        const actionsHtml = (a.priority_actions || []).slice(0, 3).map(function (act) {
          return (
            '<article class="action-card" data-acc-item>' +
              '<button type="button" class="action-trigger" data-acc-trigger aria-expanded="false">' +
                '<div class="action-left">' +
                  '<span class="action-step tabular">' + esc(act.step) + "</span>" +
                  '<div class="row-main"><h3 class="action-title">' + esc(act.title) + '</h3><div class="action-owner">' + esc(act.owner_hint) + "</div></div>" +
                "</div>" +
                CHEVRON_SVG +
              "</button>" +
              '<div class="acc-body"><div class="acc-inner"><p class="action-detail">' + esc(act.detail) + "</p></div></div>" +
            "</article>"
          );
        }).join("");

        slides[4].innerHTML =
          '<div class="slide-head"><h2 class="slide-title">' + esc(t("actions.title")) + "</h2></div>" +
          '<div class="action-grid">' +
            '<article class="card">' +
              '<h3 class="asset-headline">' + esc(a.governance_headline) + "</h3>" +
              '<div class="asset-metrics">' +
                "<div>" +
                  '<div class="asset-metric-label">' + esc(t("actions.fwMissing")) + "</div>" +
                  '<div class="asset-metric-val tabular ' + fwTone + '">' + a.firmware_missing_rate.toFixed(1) + '<span class="kpi-unit">%</span></div>' +
                  '<div class="asset-metric-sub tabular">' + esc(t("actions.pilesOfTotal", { n: a.missing_firmware_piles, total: a.total_piles })) + "</div>" +
                "</div>" +
                "<div>" +
                  '<div class="asset-metric-label">' + esc(t("actions.brandMissing")) + "</div>" +
                  '<div class="asset-metric-val tabular ' + brTone + '">' + a.brand_missing_rate.toFixed(1) + '<span class="kpi-unit">%</span></div>' +
                  '<div class="asset-metric-sub tabular">' + esc(t("actions.pilesOfTotal", { n: a.missing_brand_piles, total: a.total_piles })) + "</div>" +
                "</div>" +
              "</div>" +
              '<div class="inline-expand" data-acc-item>' +
                '<button type="button" class="inline-trigger" data-acc-trigger aria-expanded="false"><span>' + esc(t("actions.govDetailBtn")) + "</span>" + CHEVRON_SVG + "</button>" +
                '<div class="acc-body"><div class="acc-inner">' +
                  '<p class="prep-detail" style="margin-top:10px;">' + esc(a.governance_detail) + "</p>" +
                  (batchRows
                    ? '<div class="batch-table-wrap"><table class="batch-table"><thead><tr><th>' + esc(t("actions.thDim")) + "</th><th>" + esc(t("actions.thAttr")) + '</th><th class="num">' + esc(t("actions.thPiles")) + '</th><th class="num">' + esc(t("actions.thFault")) + '</th><th class="num">' + esc(t("actions.thOffline")) + '</th><th class="num">' + esc(t("actions.thRate")) + "</th></tr></thead><tbody>" + batchRows + "</tbody></table></div>"
                    : "") +
                "</div></div>" +
              "</div>" +
            "</article>" +
            '<div class="action-stack">' + actionsHtml + "</div>" +
          "</div>" +
          '<article class="download-card">' +
            "<div>" +
              '<h3 class="download-title">' + esc(t("actions.archiveTitle")) + "</h3>" +
              '<p class="download-desc">' + esc(safeUrl(f.url) ? f.desc : t("actions.offlineArchiveHint")) + "</p>" +
            "</div>" +
            (safeUrl(f.url) ? '<a class="download-cta" href="' + esc(f.url) + '" download="' + esc(f.filename || "ops_report.pdf") + '">' + DOWNLOAD_SVG + "<span>" + esc(f.label) + '</span></a>' : '<strong>' + esc(t("actions.offlineArchiveBadge")) + "</strong>") +
          "</article>" +
          '<div class="report-footnote tabular">' + esc(m.report_id) + " · " + esc(m.date_start) + " " + esc(t("common.dateTo")) + " " + esc(m.date_end) + " · " + esc(t("hero.dataCutoff", { time: m.data_cutoff || m.generated_at })) + "</div>";
      }

      /* ---------- Drawer Logic ---------- */
      function openDrawer(title, priorityLabel, items) {
        state.drawerOpen = true;
        state.drawerTitle = title;
        state.drawerPriority = priorityLabel;
        state.drawerItems = items || [];
        state.drawerQuery = "";
        state.drawerRegion = "__ALL__";
        elDrawerTitle.textContent = title;
        elDrawerSearch.value = "";
        renderDrawerRegions();
        renderDrawerList();
        elBackdrop.classList.add("open");
        elDrawer.classList.add("open");
        elDrawer.setAttribute("aria-hidden", "false");
        document.body.style.overflow = "hidden";
      }

      function closeDrawer() {
        state.drawerOpen = false;
        elBackdrop.classList.remove("open");
        elDrawer.classList.remove("open");
        elDrawer.setAttribute("aria-hidden", "true");
        document.body.style.overflow = "";
      }

      function getFilteredDrawerItems() {
        const q = state.drawerQuery.trim().toLowerCase();
        return state.drawerItems.filter(function (item) {
          if (state.drawerRegion !== "__ALL__" && (item.region || t("drawer.otherRegion")) !== state.drawerRegion) return false;
          if (!q) return true;
          const hay = (item.name + " " + item.region + " " + (item.pile_code || "") + " " + item.issue_plain + " " + item.first_action + " " + (item.raw_code || "")).toLowerCase();
          return hay.indexOf(q) !== -1;
        });
      }

      function renderDrawerRegions() {
        const hasRegions = state.drawerItems.some(item => item.region);
        elDrawerRegions.style.display = hasRegions ? "" : "none";
        if (!hasRegions) { elDrawerRegions.replaceChildren(); return; }
        const counts = Object.create(null);
        state.drawerItems.forEach(function (it) {
          const r = it.region || t("drawer.otherRegion");
          counts[r] = (counts[r] || 0) + 1;
        });
        const regions = ["__ALL__"].concat(Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; }));
        elDrawerRegions.innerHTML = regions.map(function (r) {
          const label = r === "__ALL__" ? t("drawer.allRegion") : r;
          const cnt = r === "__ALL__" ? state.drawerItems.length : counts[r];
          return '<button type="button" class="region-tab' + (state.drawerRegion === r ? " active" : "") + '" data-region="' + esc(r) + '">' + esc(label) + " " + cnt + "</button>";
        }).join("");
        const activeTab = elDrawerRegions.querySelector(".region-tab.active");
        if (activeTab) centerScrollChild(elDrawerRegions, activeTab, false);
      }

      function renderDrawerItemHtml(s, idx) {
        return (
          '<div class="drawer-item">' +
            '<div class="drawer-item-top">' +
              '<div class="row-main">' +
                '<div class="row-name" style="-webkit-line-clamp:unset;">' + esc(s.name) + "</div>" +
                '<div class="row-short tabular" style="-webkit-line-clamp:unset;">' + joinMeta([s.region, s.pile_code, s.metric_value]) + (s.raw_code ? (' · <span class="mono-code">' + esc(s.raw_code) + "</span>") : "") + "</div>" +
              "</div>" +
              '<button type="button" class="btn-soft btn-dark" data-drawer-copy="' + idx + '">' + esc(t("dispatch.copyShort")) + "</button>" +
            "</div>" +
            '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvIssue")) + '</span><span class="kv-val muted">' + esc(s.issue_plain) + "</span></div>" +
            '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvSpare")) + '</span><span class="kv-val">' + esc(s.spare_parts) + "</span></div>" +
            '<div class="kv-row"><span class="kv-label">' + esc(t("dispatch.kvFirstAction")) + '</span><span class="kv-val"><strong>' + esc(s.first_action) + "</strong></span></div>" +
          "</div>"
        );
      }

      function appendDrawerBatch() {
        const list = state.drawerFiltered;
        const start = state.drawerRenderedCount;
        if (start >= list.length) return;
        const existingMore = elDrawerBody.querySelector("[data-drawer-load-more-wrap]");
        if (existingMore) existingMore.remove();
        const end = Math.min(start + DRAWER_BATCH_SIZE, list.length);
        const chunk = [];
        for (let idx = start; idx < end; idx += 1) {
          chunk.push(renderDrawerItemHtml(list[idx], idx));
        }
        state.drawerRenderedCount = end;
        if (end < list.length) {
          chunk.push(
            '<div data-drawer-load-more-wrap style="text-align:center;padding:12px 0;">' +
              '<button type="button" class="btn-soft btn-dark" data-drawer-load-more="1">' +
                esc(end + " / " + list.length + " · +" + Math.min(DRAWER_BATCH_SIZE, list.length - end)) +
              "</button>" +
            "</div>"
          );
        }
        elDrawerBody.insertAdjacentHTML("beforeend", chunk.join(""));
      }

      function renderDrawerList() {
        const list = getFilteredDrawerItems();
        state.drawerFiltered = list;
        state.drawerRenderedCount = 0;
        elDrawerCount.textContent = list.length + " " + t("common.sitesUnit");
        elDrawerBody.scrollTop = 0;
        if (list.length === 0) {
          elDrawerBody.innerHTML = '<div class="empty-state"><p class="empty-sub">' + esc(t("drawer.noMatch")) + "</p></div>";
          return;
        }
        elDrawerBody.innerHTML = "";
        appendDrawerBatch();
      }

      function openAllDispatchDrawer() {
        const dp = window.REPORT_DATA.dispatch;
        const allSites = []
          .concat(dp.p0_groups.flatMap(function (g) { return g.sites.map(function (s) { return Object.assign({}, s, { issue_plain: "[P0] " + s.issue_plain }); }); }))
          .concat(dp.p1_groups.flatMap(function (g) { return g.sites.map(function (s) { return Object.assign({}, s, { issue_plain: "[P1] " + s.issue_plain }); }); }))
          .concat(dp.p2_groups.flatMap(function (g) { return g.sites.map(function (s) { return Object.assign({}, s, { issue_plain: "[P2] " + s.issue_plain }); }); }));
        openDrawer(t("drawer.allSitesTitle", { n: allSites.length }), "DISPATCH", allSites);
      }

      function syncSlideOffsets() {
        const h = elTopbar ? elTopbar.offsetHeight : 94;
        slides.forEach(function (s) {
          s.style.scrollMarginTop = h + "px";
        });
      }

      function applyLocaleMeta() {
        document.documentElement.lang = state.locale;
        document.documentElement.setAttribute("data-locale", state.locale);
      }

      function setLocale(nextLocale) {
        if (!window.REPORT_I18N || !window.REPORT_I18N[nextLocale]) return;
        state.locale = nextLocale;
        window.REPORT_LOCALE = nextLocale;
        renderAll(window.REPORT_DATA, false);
        if (state.drawerOpen) {
          renderDrawerRegions();
          renderDrawerList();
        }
      }

      /* ---------- Master Render ---------- */
      function renderAll(data, resetScroll) {
        cancelSmoothGlide();
        window.REPORT_DATA = data;
        applyLocaleMeta();
        if (resetScroll || !data.dispatch[state.activeTier + "_groups"]) {
          state.activeTier = pickDefaultTier(data.dispatch);
        }
        const titleText = (data.meta && data.meta.title) || t("nav.pageTitleFallback");
        document.title = titleText + " (" + data.meta.date_start + " " + t("common.dateTo") + " " + data.meta.date_end + ")";
        elTopTitle.textContent = titleText;
        elTopTitle.setAttribute("title", titleText);
        if (!state.drawerOpen) elDrawerTitle.textContent = t("drawer.defaultTitle");

        renderNavChrome();
        renderSlide0(data);
        renderSlide1(data);
        renderSlide2(data);
        renderSlide3(data);
        renderSlide4(data);
        syncSlideOffsets();

        if (resetScroll) {
          window.scrollTo({ top: 0, behavior: "instant" });
          syncActiveNavUI(0, true);
        } else {
          syncCapsuleScroll(state.activeSlide, true);
        }
        initSlideObserver();
        requestAnimationFrame(function () {
          updateCapsuleFades();
          updateScrollSpy();
        });
      }

      /* ---------- Event Delegation ---------- */
      document.addEventListener("click", function (e) {
        const navBtn = e.target.closest("[data-go-slide]");
        if (navBtn) {
          smoothScrollToSlide(Number(navBtn.getAttribute("data-go-slide")), false);
          return;
        }

        const tierBtn = e.target.closest("[data-tier]");
        if (tierBtn) {
          const nextTier = tierBtn.getAttribute("data-tier");
          if (nextTier !== state.activeTier) {
            const topbarH = elTopbar ? elTopbar.offsetHeight : 94;
            const slideRectBefore = slides[1].getBoundingClientRect();
            state.activeTier = nextTier;
            renderSlide1(window.REPORT_DATA);
            if (slideRectBefore.top < topbarH) {
              const targetTop = Math.max(0, slides[1].getBoundingClientRect().top + window.scrollY - topbarH);
              window.scrollTo({ top: targetTop, behavior: "instant" });
            }
            revealVisibleSlides();
            requestAnimationFrame(updateScrollSpy);
          }
          return;
        }

        const accTrigger = e.target.closest("[data-acc-trigger]");
        if (accTrigger) {
          const item = accTrigger.closest("[data-acc-item]");
          if (item) {
            const nextOpen = !item.classList.contains("is-open");
            item.classList.toggle("is-open", nextOpen);
            accTrigger.setAttribute("aria-expanded", nextOpen ? "true" : "false");
            setTimeout(function () { requestAnimationFrame(updateScrollSpy); }, 280);
          }
          return;
        }

        const openGroupBtn = e.target.closest("[data-open-group]");
        if (openGroupBtn) {
          const parts = openGroupBtn.getAttribute("data-open-group").split(":");
          const group = window.REPORT_DATA.dispatch[parts[0] + "_groups"][Number(parts[1])];
          if (group) openDrawer(group.title + " (" + group.count + " " + t("common.sitesUnit") + ")", parts[0].toUpperCase(), group.sites);
          return;
        }

        const copyGroupBtn = e.target.closest("[data-copy-group]");
        if (copyGroupBtn) {
          const parts = copyGroupBtn.getAttribute("data-copy-group").split(":");
          const group = window.REPORT_DATA.dispatch[parts[0] + "_groups"][Number(parts[1])];
          if (group) {
            const dr = window.REPORT_DATA.meta.date_start + " " + t("common.dateTo") + " " + window.REPORT_DATA.meta.date_end;
            const header = "[" + parts[0].toUpperCase() + "] " + group.title + " (" + group.count + " " + t("common.sitesUnit") + ")\n" + dr + "\n" + t("dispatch.kvSpare") + ": " + group.spare_parts + "\n" + group.action_summary + "\n";
            const body = group.sites.map(function (s, i) {
              return (i + 1) + ". " + s.name + (s.pile_code ? (" (" + s.pile_code + ")") : "") + " - " + s.metric_value;
            }).join("\n");
            copyText(header + "\n" + body, t("toast.copiedGroup", { title: group.title, count: group.count }));
          }
          return;
        }

        const copySiteBtn = e.target.closest("[data-copy-site]");
        if (copySiteBtn) {
          const parts = copySiteBtn.getAttribute("data-copy-site").split(":");
          const group = window.REPORT_DATA.dispatch[parts[0] + "_groups"][Number(parts[1])];
          const site = group && group.sites[Number(parts[2])];
          if (site) {
            const dr = window.REPORT_DATA.meta.date_start + " " + t("common.dateTo") + " " + window.REPORT_DATA.meta.date_end;
            copyText(formatSiteDispatchText(site, parts[0].toUpperCase(), dr), t("toast.copiedSite", { name: site.name }));
          }
          return;
        }

        if (e.target.closest("#btn-global-search")) {
          openAllDispatchDrawer();
          return;
        }

        const regionBtn = e.target.closest("[data-region]");
        if (regionBtn) {
          state.drawerRegion = regionBtn.getAttribute("data-region");
          renderDrawerRegions();
          renderDrawerList();
          return;
        }

        const drawerLoadMoreBtn = e.target.closest("[data-drawer-load-more]");
        if (drawerLoadMoreBtn) {
          appendDrawerBatch();
          return;
        }

        const drawerCopyBtn = e.target.closest("[data-drawer-copy]");
        if (drawerCopyBtn) {
          const site = state.drawerFiltered[Number(drawerCopyBtn.getAttribute("data-drawer-copy"))];
          if (site) {
            const dr = window.REPORT_DATA.meta.date_start + " " + t("common.dateTo") + " " + window.REPORT_DATA.meta.date_end;
            copyText(formatSiteDispatchText(site, state.drawerPriority, dr), t("toast.copiedSite", { name: site.name }));
          }
        }
      });

      elDrawerBody.addEventListener("scroll", function () {
        if (!state.drawerOpen || state.drawerRenderedCount >= state.drawerFiltered.length) return;
        if (elDrawerBody.scrollTop + elDrawerBody.clientHeight >= elDrawerBody.scrollHeight - 240) {
          appendDrawerBatch();
        }
      }, { passive: true });

      elBackdrop.addEventListener("click", closeDrawer);
      elDrawerClose.addEventListener("click", closeDrawer);

      elDesktopNav.addEventListener("scroll", updateCapsuleFades, { passive: true });
      elDesktopNav.addEventListener("wheel", function (e) {
        if (elDesktopNav.scrollWidth > elDesktopNav.clientWidth && Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
          e.preventDefault();
          elDesktopNav.scrollLeft += e.deltaY;
        }
      }, { passive: false });

      elDrawerSearch.addEventListener("input", function (e) {
        state.drawerQuery = e.target.value;
        renderDrawerList();
      });

      elDrawerCopyAll.addEventListener("click", function () {
        const list = getFilteredDrawerItems();
        if (list.length === 0) { showToast(t("toast.drawerEmpty")); return; }
        const dr = window.REPORT_DATA.meta.date_start + " " + t("common.dateTo") + " " + window.REPORT_DATA.meta.date_end;
        const header = "[" + state.drawerTitle + " · " + list.length + " " + t("common.sitesUnit") + "]\n" + dr + "\n";
        const body = list.map(function (s, i) {
          return (i + 1) + ". " + s.name + (s.pile_code ? (" (" + s.pile_code + ")") : "") + " | " + s.metric_value + " | " + s.first_action;
        }).join("\n");
        copyText(header + "\n" + body, t("toast.copiedFiltered", { count: list.length }));
      });

      window.addEventListener("wheel", cancelSmoothGlide, { passive: true });
      window.addEventListener("touchstart", cancelSmoothGlide, { passive: true });

      window.addEventListener("scroll", function () {
        if (scrollRafId) return;
        scrollRafId = requestAnimationFrame(function () {
          scrollRafId = null;
          updateScrollSpy();
        });
      }, { passive: true });

      window.addEventListener("resize", function () {
        syncSlideOffsets();
        syncCapsuleScroll(state.activeSlide, true);
        updateCapsuleFades();
        requestAnimationFrame(updateScrollSpy);
      }, { passive: true });

      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && state.drawerOpen) { closeDrawer(); return; }
        if (state.drawerOpen || e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
        if (e.key === "PageDown") { e.preventDefault(); smoothScrollToSlide(state.activeSlide + 1, false); }
        if (e.key === "PageUp") { e.preventDefault(); smoothScrollToSlide(state.activeSlide - 1, false); }
      });

      window.addEventListener("message", function (event) {
        if (window.location.origin !== "null" && event.origin !== window.location.origin) return;
        if (window.location.origin === "null" && event.source !== window) return;
        if (event.data && event.data.type === "SET_REPORT_DATA" && event.data.payload) {
          if (state.drawerOpen) closeDrawer();
          renderAll(event.data.payload, true);
        } else if (event.data && event.data.type === "GO_TO_SLIDE" && typeof event.data.index === "number") {
          smoothScrollToSlide(event.data.index, false);
        } else if (event.data && event.data.type === "SET_LOCALE" && typeof event.data.locale === "string") {
          setLocale(event.data.locale);
        } else if (event.data && event.data.type === "SET_I18N_PACKS" && event.data.packs) {
          window.REPORT_I18N = event.data.packs;
          renderAll(window.REPORT_DATA, false);
        }
      });

      renderAll(window.REPORT_DATA, true);
    })();"""  # noqa: E501
