"""Render a compact offline report. Use --demo only for the labeled example."""
import argparse
import json
from html import escape
from pathlib import Path

from event_review import coverage

STYLE = """*{box-sizing:border-box}body{margin:0;padding:3.5vw 14px;background:#edf1f4;color:#16304a;font:16px/1.55 system-ui,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{max-width:850px;margin:auto;background:white;border-radius:20px;overflow:hidden;box-shadow:0 10px 40px #152d4910}
header,section,footer{padding:26px clamp(18px,5vw,44px)}
header{background:#102b43;color:#fff;border-top:6px solid var(--bright)}
small,footer{font-size:13px;color:#52657b}header small{color:#bccee0}header strong{color:var(--bright);font-size:14px;letter-spacing:.08em}
h1{font-size:clamp(24px,4vw,34px);line-height:1.35;letter-spacing:-.02em;margin:14px 0 8px;text-wrap:balance}
h2{font-size:19px;line-height:1.4;margin:0 0 6px}p{margin:4px 0}
header p{color:#deebf5}section{padding-bottom:14px}footer{padding-top:8px}
.inset{background:#f0f6f8;border-left:4px solid var(--tone);padding:14px 18px;margin:20px 0 0}
.inset b{display:block;font-size:14px;color:var(--tone);margin-bottom:3px}
.row,.inset{break-inside:avoid}.line{display:flex;align-items:baseline;gap:6px 14px;justify-content:space-between;flex-wrap:wrap}
@media(max-width:540px){body{padding:0}main{border-radius:0}header,section{padding-top:20px}.line{gap:4px 10px}}
@media print{@page{margin:12mm}body{padding:0;background:white}main{box-shadow:none;border-radius:0}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


DEMO = {
    "title": "铜精矿供应  /  库存衔接",
    "source": "虚构情景 · 本周一早上起算",
    "decision": "补给晚一天，下周六就可能断料",
    "reason": "现有库存可用 12 天，能撑到下周五结束。判断是否出现缺口，要看首批原料何时能投料。",
    "next": "核实放行和入厂时间，再查替代料、排产调整与实际投料记录。",
    "limit": "假设每日用量稳定、没有其他补给。只测算首次补给前的缺口，之后的库存和产量未知。情景演示不代表实际减产或预测准确率。",
    "start": 1, "days": 12, "first": 8,
    "labels": ["周一", "周二", "周三", "周四", "周五", "周六", "周日"],
    "cases": [["周六早上可投料", 13], ["周日早上可投料", 14]]
}

STYLE += """
:root{--bright:#ffce82;--tone:#9d4c12}
.row{border-bottom:1px solid #dbe2eb;padding:20px 0}
.days{display:grid;gap:5px;margin:12px 0 0;text-align:center}
.days span{font-size:13px;color:#52657b}.days b{display:block;background:#ddf3eb;color:#126551;border-radius:6px;padding:12px 0;margin-top:5px;font-size:15px}
.days .risk{background:#ffdfb3;color:#84390a;border:1px dashed #b96728;padding:11px 0}
.days .ready{background:#214972;color:white}.days .later{background:#f1f4f6;color:#52657b}
em{font-style:normal;color:#99500e;font-weight:bold}
@media(max-width:540px){.days{gap:3px}.days b,.days span{font-size:12px}}
"""


def chart(data):
    start, days, first = (data[k] for k in ("start", "days", "first"))
    labels = [label(x, 8) for x in data["labels"]]
    if not 1 <= len(labels) <= 7 or not 1 <= len(data["cases"]) <= 4:
        raise ValueError("展示一至七天和一至四种情景")
    parts = ['<h2>首批补给前，哪天可能缺料？</h2>']
    for name, ready in data["cases"]:
        result = coverage(start, days, ready, first, first + len(labels) - 1)
        gap = result["uncovered_days_before_arrival"]
        risk = f"<em>补给前缺 {gap} 天</em>" if gap else "补给前无缺口"
        parts.append(f'<div class="row"><div class="line"><b>{label(name,32)}</b><strong>{risk}</strong></div>'
                     f'<div class="days" style="grid-template-columns:repeat({len(labels)},1fr)">')
        for day, text in enumerate(labels, first):
            if day == ready:
                style, status = "ready", "投料"
            elif day > ready:
                style, status = "later", "待核"
            elif day >= result["first_day_needing_supply"]:
                style, status = "risk", "缺口"
            else:
                style, status = "ok", "库存"
            parts.append(f'<span>{text}<b class="{style}">{status}</b></span>')
        parts.append('</div></div>')
    parts.append('<p><small>库存表示原料够用，投料标记首次可用日，待核表示还需查补给数量。</small></p>')
    return "".join(parts)


def label(value, maximum=96):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= maximum:
        raise ValueError("请核对文字和长度")
    return escape(value.strip())


def render(data):
    title, source, decision, reason, action, limit = (
        label(data[k]) for k in ("title", "source", "decision", "reason", "next", "limit")
    )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>{title}</title><style>{STYLE}</style></head>
<body><main><header><div class="line"><strong>{title}</strong><small>{source}</small></div>
<h1>{decision}</h1><p>{reason}</p></header>
<section>{chart(data)}<div class="inset"><b>下一步核实</b>{action}</div></section>
<footer>{limit}</footer></main></body></html>"""


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--demo", action="store_true")
    cli.add_argument("source", nargs="?", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    if args.demo == bool(args.source) or args.output.suffix.lower() != ".html":
        cli.error("请提供输入 JSON 或 --demo，并指定新 HTML 路径")
    data = DEMO if args.demo else json.loads(args.source.read_text(encoding="utf-8"))
    page = render(data)
    with args.output.open("x", encoding="utf-8") as f:
        f.write(page)


if __name__ == "__main__":
    main()
