"""report.py - HTML 报告生成器（前端）。

输入：各分析模块的 dataclass / dict
输出：单文件 HTML（内嵌 CSS + Chart.js CDN，含电量时间线曲线图、ANR 分布条形图）。
"""
from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

from .anr import AnrSummary
from .battery import BatteryHealth, BatteryEvent
from .device import DeviceInfo
from .power import PowerSummary


def _esc(s) -> str:
    return html.escape(str(s if s is not None else "-"))


def _pct_color(pct: float | None) -> str:
    if pct is None:
        return "#888780"
    if pct >= 85:
        return "#1D9E75"
    if pct >= 70:
        return "#BA7517"
    return "#E24B4A"


def _metric_card(label: str, value: str, sub: str = "", color: str = "#2C2C2A") -> str:
    return f"""
    <div style="background:var(--bg2);border-radius:12px;padding:16px 18px;">
      <div style="font-size:12px;color:var(--muted);margin-bottom:6px;">{_esc(label)}</div>
      <div style="font-size:24px;font-weight:500;color:{color};">{_esc(value)}</div>
      <div style="font-size:12px;color:var(--muted);margin-top:4px;">{_esc(sub)}</div>
    </div>"""


def build_timeline_series(events: list[BatteryEvent]) -> dict:
    """转换为 Chart.js 折线图数据：横轴小时、纵轴电量；另附充电区间。

    充电区间界定：status=charging 出现 -> 该时段起；status=discharging 出现 -> 止。
    """
    pts = [{"t": round(e.t / 3600, 3), "level": e.level} for e in events]
    charge_zones: list[list[float]] = []
    cur: list[float] | None = None
    for e in events:
        if e.status == "charging" or e.plug in ("ac", "usb", "wireless"):
            if cur is None:
                cur = [round(e.t / 3600, 3), round(e.t / 3600, 3)]
            else:
                cur[1] = round(e.t / 3600, 3)
        elif e.status == "discharging":
            if cur is not None:
                cur[1] = round(e.t / 3600, 3)
                charge_zones.append(cur)
                cur = None
    if cur is not None:
        charge_zones.append(cur)
    # 合并重叠/相邻区间，过滤过小片段（<2 分钟）
    merged: list[list[float]] = []
    for z in sorted(charge_zones):
        if merged and z[0] <= merged[-1][1] + 0.03:
            merged[-1][1] = max(merged[-1][1], z[1])
        else:
            merged.append(list(z))
    charge_zones = [z for z in merged if z[1] - z[0] >= 2 / 60]
    return {"points": pts, "charge_zones": charge_zones}


def render_report(
    device: DeviceInfo,
    battery: BatteryHealth,
    events: list[BatteryEvent],
    anr: AnrSummary,
    power: PowerSummary,
    healthd_samples: list[dict],
    output: str | Path,
    source_zip: str = "",
    generated_at: str | None = None,
) -> Path:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    generated_at = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    dev = device.to_dict()
    bh = battery.to_dict()
    ts = build_timeline_series(events)
    anr_d = anr.to_dict()
    pwr = power.to_dict()

    # ---------- 设备信息表 ----------
    model_display = dev.get("model", "") or dev.get("codename", "-")
    if dev.get("codename") and model_display and model_display != dev.get("codename"):
        model_display = f"{model_display}（{dev.get('codename')}）"
    device_rows = [
        ("机型", model_display),
        ("澎湃OS 版本", dev.get("os_version", "-")),
        ("Android 版本", dev.get("android_version", "-")),
        ("SDK", dev.get("android_sdk", "-")),
        ("Build 号", dev.get("build", "-")),
        ("内核", dev.get("kernel", "-")[:120]),
        ("序列号", dev.get("serialno", "-")),
        ("硬件版本", dev.get("hwversion", "-")),
    ]
    device_rows_html = "".join(
        f"<tr><td style='color:var(--muted);width:140px;'>{_esc(k)}</td><td style='font-family:var(--mono);'>{_esc(v)}</td></tr>"
        for k, v in device_rows
    )

    # ---------- 电池指标卡片 ----------
    health_pct = bh.get("health_pct")
    hcolor = _pct_color(health_pct)
    cards = "".join([
        _metric_card("循环次数", f"{bh.get('cycle_count') or '-'} 次", "cycle count", "#993C1D"),
        _metric_card("满充容量", f"{bh.get('full_charge_mah') or '-'} mAh", "full charge", "#185FA5"),
        _metric_card("设计容量", f"{bh.get('design_capacity_mah') or '-'} mAh", "design capacity", "#185FA5"),
        _metric_card("健康度", f"{health_pct if health_pct is not None else '-'}%", "满充 ÷ 设计", hcolor),
    ])

    learned_html = "".join(
        f"<div style='background:var(--bg2);border-radius:8px;padding:10px 12px;'>"
        f"<div style='font-size:12px;color:var(--muted);'>{_esc(label)}</div>"
        f"<div style='font-weight:500;'>{_esc(v)} mAh</div></div>"
        for label, v in [
            ("上次学习容量", bh.get("last_learned_mah")),
            ("最小学习容量", bh.get("min_learned_mah")),
            ("最大学习容量", bh.get("max_learned_mah")),
        ]
    )

    live_rows = "".join(
        f"<tr><td style='color:var(--muted);width:110px;'>{_esc(k)}</td><td>{_esc(v)}</td></tr>"
        for k, v in [
            ("当前电量", f"{bh.get('level')}%" if bh.get("level") is not None else "-"),
            ("电压", f"{bh.get('voltage_mv')} mV" if bh.get("voltage_mv") is not None else "-"),
            ("温度", f"{bh.get('temperature_c')} ℃" if bh.get("temperature_c") is not None else "-"),
            ("状态", bh.get("status_text", "-")),
            ("电池健康", bh.get("health_text", "-")),
            ("电流", f"{bh.get('current_ua', 0) / 1000:.0f} mA" if bh.get("current_ua") is not None else "-"),
        ]
    )

    # ---------- 充放电历史表 ----------
    hist_rows = ""
    if events:
        start_t = events[0].t
        prev_level = events[0].level
        for i, e in enumerate(events):
            dt = e.t - start_t
            label = f"+{dt / 3600:.1f}h"
            tag = ""
            if e.plug in ("ac", "usb", "wireless"):
                tag = f'<span style="color:#1D9E75;">▲ 插电充电</span>'
            elif e.status == "charging":
                tag = f'<span style="color:#1D9E75;">▲ 充电中</span>'
            elif e.status == "discharging":
                tag = f'<span style="color:#185FA5;">▼ 放电</span>'
            if i > 0 and e.level != prev_level:
                hist_rows += (
                    f"<tr><td style='font-family:var(--mono);'>{_esc(label)}</td>"
                    f"<td>{e.level}%</td>"
                    f"<td>{_esc(e.volt_mv if e.volt_mv is not None else '-')} mV</td>"
                    f"<td>{_esc(e.temp_c if e.temp_c is not None else '-')} ℃</td>"
                    f"<td>{tag}</td></tr>"
                )
            prev_level = e.level

    # ---------- ANR 表格 ----------
    anr_rows = "".join(
        f"<tr><td>{_esc(p['process'])}</td><td style='text-align:right;'>{p['count']}</td>"
        f"<td style='text-align:right;'>{round(p['count'] / max(anr_d['total'], 1) * 100)}%</td></tr>"
        for p in anr_d["top_processes"]
    )

    # ---------- 唤醒原因 ----------
    wake_rows = "".join(
        f"<tr><td style='font-family:var(--mono);font-size:12px;'>{_esc(r['reason'][:80])}</td>"
        f"<td style='text-align:right;'>{r['count']}</td></tr>"
        for r in pwr["wake_reasons"]
    ) or "<tr><td colspan='2' style='color:var(--muted);'>未捕获到 wake_reason</td></tr>"

    # ---------- healthd 采样表 ----------
    hd_rows = "".join(
        f"<tr><td>{s['level']}%</td><td>{s['volt_mv']} mV</td><td>{s['temp_c']} ℃</td>"
        f"<td>{s['current_ua'] / 1000:.0f} mA</td></tr>"
        for s in healthd_samples
    ) or "<tr><td colspan='4' style='color:var(--muted);'>无 healthd 采样</td></tr>"

    # ---------- 折叠表格助手：默认展示前 collapsed 条，其余收纳于隐藏 tbody，
    #           由 JS toggle 展开/收起。返回 (前段 tbody, 后段 tbody, 折叠条数)。
    def _fold_table(rows_html: str, collapsed: int = 10) -> tuple[str, str, int]:
        rows = [r for r in rows_html.split("</tr>") if r.strip()]
        if len(rows) <= collapsed:
            return "</tr>".join(rows) + "</tr>", "", 0
        visible = "</tr>".join(rows[:collapsed]) + "</tr>"
        rest = "</tr>".join(rows[collapsed:]) + "</tr>"
        return visible, rest, len(rows) - collapsed

    hist_rows, hist_rest, hist_folded = _fold_table(hist_rows)
    hd_rows, hd_rest, hd_folded = _fold_table(hd_rows, collapsed=10)

    # 组装折叠区：隐藏 tbody + 展开按钮
    def _fold_parts(prefix: str, rest: str, folded: int) -> tuple[str, str]:
        if not rest:
            return "", ""
        tbody = f'<tbody id="{prefix}More" hidden>{rest}</tbody>'
        btn = (
            f'<button type="button" id="{prefix}Btn" onclick="toggleMore(\'{prefix}\')" '
            f'style="margin-top:8px;font-size:12px;cursor:pointer;color:var(--accent);'
            f'background:none;border:none;padding:0;">展开其余 {folded} 条明细</button>'
        )
        return tbody, btn

    hist_more_tbody, hist_more_btn = _fold_parts("hist", hist_rest, hist_folded)
    hd_more_tbody, hd_more_btn = _fold_parts("hd", hd_rest, hd_folded)

    # ---------- JSON 数据（供图表） ----------
    ts_json = json.dumps(ts, ensure_ascii=False)
    anr_chart_json = json.dumps(
        {
            "labels": [p["process"] for p in anr_d["top_processes"][:10]],
            "counts": [p["count"] for p in anr_d["top_processes"][:10]],
        },
        ensure_ascii=False,
    )

    # ---------- 健康度解读（无序列表） ----------
    health_note_items = []
    if health_pct is not None:
        if health_pct >= 95:
            level_desc = "极佳"
        elif health_pct >= 85:
            level_desc = "良好"
        elif health_pct >= 70:
            level_desc = "正常老化"
        else:
            level_desc = "建议关注"

        learned_note = ""
        if (
            bh.get("last_learned_mah") is not None
            and bh.get("min_learned_mah") is not None
            and bh.get("max_learned_mah") is not None
            and abs(bh["last_learned_mah"] - bh["min_learned_mah"]) < 1
            and abs(bh["last_learned_mah"] - bh["max_learned_mah"]) < 1
        ):
            learned_note = "Last / Min / Max learned 三者均为 %s mAh，说明系统容量学习机制已收敛稳定（无跳变、无历史峰值回落）。" % (
                _esc(bh["last_learned_mah"])
            )
        else:
            learned_note = "Last / Min / Max 学习容量存在差异，说明电池容量学习仍处于调整期，读数可能还会小幅变化。"

        # 官方分级
        health_note_items.append(
            "<li><b>官方分级参考</b>：95%~100% 极佳、85%~94% 良好、70%~84% 正常老化、"
            "<b>&lt;70% 建议关注/更换</b>。</li>"
        )
        # 本机结果
        learned_display = bh.get("last_learned_mah")
        learned_extra = (
            f"（学习容量 {_esc(learned_display)} mAh）" if learned_display is not None else ""
        )
        health_note_items.append(
            f"<li><b>本机健康度</b> <b>{_esc(health_pct)}%</b>{_esc(learned_extra)}，"
            f"已处于 <b>{_esc(level_desc)}</b> 区间；循环 <b>{_esc(bh.get('cycle_count'))}</b> 次也印证了长期重度使用。</li>"
        )
        # 学习容量说明
        health_note_items.append(f"<li>{_esc(learned_note)}</li>")
        # 建议
        if health_pct < 70:
            advice = "健康度已低于 70% 的官方建议线，属于明显老化：日常续航会显著缩短，高负载（游戏/拍摄/低温）下可能出现掉电加速甚至异常关机。建议尽快备份数据，并在合适时机到小米官方服务中心检测/更换电池。"
        elif health_pct < 85:
            advice = "电池处于正常老化区间，续航相比新机会有可感知的下降，但尚无需立即更换；如续航已影响使用体验，可考虑送检。"
        else:
            advice = "电池状态良好，当前无需特别处理，注意避免长期满电存放与高温环境即可。"
        health_note_items.append(f"<li><b>建议</b>：{_esc(advice)}</li>")
    health_note_html = (
        "<ul>" + "".join(health_note_items) + "</ul>"
        if health_note_items
        else "<p>未获取到电池健康数据。</p>"
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>小米 bugreport 电池健康分析报告</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script>
<style>
:root {{
  --bg:#f6f6f4; --bg2:#eef0ec; --card:#ffffff;
  --text:#22221f; --muted:#6b6a64; --line:#e2e2dc;
  --accent:#185FA5; --green:#1D9E75; --red:#E24B4A; --amber:#BA7517;
  --mono:"SF Mono",Consolas,Menlo,monospace; --sans:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--text); font-family:var(--sans); font-size:14px; line-height:1.6; }}
.wrap {{ max-width:960px; margin:0 auto; padding:32px 20px 60px; }}
header {{ margin-bottom:28px; }}
header h1 {{ font-size:22px; font-weight:600; margin:0 0 6px; }}
header .sub {{ color:var(--muted); font-size:13px; }}
.section {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:22px 24px; margin-bottom:20px; }}
.section h2 {{ font-size:16px; font-weight:600; margin:0 0 14px; padding-bottom:10px; border-bottom:1px solid var(--line); }}
.grid4 {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }}
.grid3 {{ display:grid; grid-template-columns:repeat(3,1fr); gap:10px; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th,td {{ text-align:left; padding:7px 10px; border-bottom:1px solid var(--line); }}
th {{ color:var(--muted); font-weight:500; font-size:12px; }}
.note {{ background:#FAEEDA33; border-left:3px solid var(--amber); padding:10px 16px 10px 18px; border-radius:6px; font-size:13px; margin-top:12px; }}
.note ul {{ margin:0; padding-left:18px; }}
.note li {{ margin:4px 0; line-height:1.7; }}
.note b {{ font-weight:500; color:var(--text); }}
.chartbox {{ position:relative; width:100%; height:320px; }}
.legend {{ display:flex; gap:16px; flex-wrap:wrap; font-size:12px; color:var(--muted); margin-bottom:8px; }}
.dot {{ display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:4px; vertical-align:-1px; }}
.badge {{ display:inline-block; background:#185FA51a; color:#185FA5; border:0.5px solid #185FA555; border-radius:999px; padding:2px 10px; font-size:12px; }}
footer {{ color:var(--muted); font-size:12px; text-align:center; margin-top:24px; }}
@media (max-width:720px) {{ .grid4 {{ grid-template-columns:repeat(2,1fr); }} .grid3 {{ grid-template-columns:repeat(2,1fr); }} }}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>小米 bugreport 电池健康分析报告</h1>
  <div class="sub">数据来源：{_esc(source_zip or "bugreport zip")} · 生成时间：{_esc(generated_at)}</div>
</header>

<div class="section">
  <h2>设备与系统</h2>
  <table>{device_rows_html}</table>
</div>

<div class="section">
  <h2>电池健康核心指标</h2>
  <div class="grid4">{cards}</div>
  <div style="margin-top:14px;">
    <div style="font-size:13px;font-weight:500;margin-bottom:8px;">学习容量（batterystats 容量学习机制）</div>
    <div class="grid3">{learned_html}</div>
    <p style="font-size:12px;color:var(--muted);margin:10px 0 0;line-height:1.7;">
      学习容量是系统通过库仑计累计真实充放电量，在完整充电循环（放到低电量→充满至 100%）后
      重新估算的<b>当前实际满充容量</b>——随电池老化动态修正，而非出厂标称值。Last / Min / Max
      分别记录最近一次、历史最小、历史最大的学习结果；三者一致说明学习已收敛、读数可信。
      若长期"随用随充不充满"，系统缺少满电参考点，学习容量会停留在旧值，建议偶尔完整充放电一次校准。
    </p>
  </div>
  <div class="note">{health_note_html}</div>
</div>

<div class="section">
  <h2>抓取时刻实时状态 <span class="badge">{_esc(bh.get('status_text','-'))}</span></h2>
  <table>{live_rows}</table>
</div>

<div class="section">
  <h2>电量变化时间线（Battery History）</h2>
  <div class="legend">
    <span><span class="dot" style="background:#185FA5;"></span>电量 %</span>
    <span><span class="dot" style="background:#1D9E75;"></span>插电充电时段</span>
  </div>
  <div class="chartbox"><canvas id="battChart" role="img" aria-label="电量随时间变化折线图">电量时间线</canvas></div>
  <div style="margin-top:16px;">
    <div style="font-size:13px;font-weight:500;margin-bottom:8px;">充放电事件明细（电量变化点）</div>
    <table id="histTable">
      <thead><tr><th>相对时间</th><th>电量</th><th>电压</th><th>温度</th><th>事件</th></tr></thead>
      <tbody id="histBody">{hist_rows or "<tr><td colspan='5' style='color:var(--muted);'>无电池历史数据</td></tr>"}</tbody>
      {hist_more_tbody}
    </table>
    {hist_more_btn}
  </div>
</div>

<div class="section">
  <h2>healthd 内核采样（共 {len(healthd_samples)} 条，默认显示 10 条）</h2>
  <p style="font-size:12px;color:var(--muted);margin-top:0;">格式：healthd: battery l=电量 v=电压 t=温度 h=健康 st=状态 c=电流</p>
  <table id="hdTable">
    <thead><tr><th>电量</th><th>电压</th><th>温度</th><th>电流</th></tr></thead>
    <tbody id="hdBody">{hd_rows}</tbody>
    {hd_more_tbody}
  </table>
  {hd_more_btn}
</div>

<div class="section">
  <h2>ANR 统计（共 {anr_d['total']} 个文件）</h2>
  <div class="chartbox" style="height:{max(200, min(len(anr_chart_json and anr_d['top_processes'] or []),10)*36+70)}px;">
    <canvas id="anrChart" role="img" aria-label="ANR 进程分布条形图">ANR 分布</canvas>
  </div>
  <table style="margin-top:14px;">
    <tr><th>进程</th><th style="text-align:right;">次数</th><th style="text-align:right;">占比</th></tr>
    {anr_rows or "<tr><td colspan='3' style='color:var(--muted);'>无 ANR 数据</td></tr>"}
  </table>
</div>

<div class="section">
  <h2>唤醒原因 TOP（Battery History wake_reason）</h2>
  <table>
    <tr><th>唤醒原因</th><th style="text-align:right;">次数</th></tr>
    {wake_rows}
  </table>
</div>

<div class="section">
  <h2>日志分析方法论（常用检索命令）</h2>
  <table>
    <tr><th style="width:200px;">想查什么</th><th>检索方式</th></tr>
    <tr><td>循环次数 / 满充 / 设计容量</td><td style="font-family:var(--mono);font-size:12px;">grep "getHealthInfo" bugreport-*.txt</td></tr>
    <tr><td>学习容量（Last/Min/Max）</td><td style="font-family:var(--mono);font-size:12px;">grep "learned battery capacity" bugreport-*.txt</td></tr>
    <tr><td>实时电量 / 电压 / 温度</td><td style="font-family:var(--mono);font-size:12px;">grep "DUMP OF SERVICE battery:" bugreport-*.txt</td></tr>
    <tr><td>充放电时间线</td><td style="font-family:var(--mono);font-size:12px;">grep -E "plug=ac|status=charging|status=discharging" bugreport-*.txt</td></tr>
    <tr><td>内核侧电池采样</td><td style="font-family:var(--mono);font-size:12px;">grep "healthd: battery" bugreport-*.txt（主报告内核段）</td></tr>
    <tr><td>单位换算</td><td>容量 µAh ÷ 1000 = mAh；温度"十分之一℃"（399 = 39.9℃）；status 2=充电中 3=放电中</td></tr>
    <tr><td>交叉验证原则</td><td>同一指标至少两个来源（health HAL 与 batterystats）数值一致才可信</td></tr>
  </table>
</div>

<footer>由 bugreport-analyzer 自动生成 · 仅供分析参考</footer>
</div>

<script>
const ts = {ts_json};
(function() {{
  const pts = ts.points.map(p => ({{x: p.t, y: p.level}}));
  const zones = ts.charge_zones;
  const chart = new Chart(document.getElementById('battChart'), {{
    type: 'line',
    data: {{
      datasets: [{{
        label: '电量 %',
        data: pts,
        borderColor: '#185FA5',
        backgroundColor: 'rgba(24,95,165,0.08)',
        borderWidth: 2,
        pointRadius: 0,
        pointHitRadius: 8,
        fill: true,
        tension: 0.15,
        parsing: {{ xAxisKey: 'x', yAxisKey: 'y' }}
      }}]
    }},
    options: {{
      responsive: true, maintainAspectRatio: false,
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            title: it => '累计 ' + it[0].parsed.x.toFixed(1) + ' 小时',
            label: it => '电量 ' + it[0].parsed.y + '%'
          }}
        }}
      }},
      scales: {{
        x: {{
          type: 'linear', min: 0,
          ticks: {{ color:'#6b6a64', font:{{size:11}}, callback: v => v + 'h', maxTicksLimit: 10 }},
          grid: {{ color:'rgba(0,0,0,0.05)' }}
        }},
        y: {{ min:0, max:100, ticks:{{ stepSize:20, color:'#6b6a64', font:{{size:11}} }}, grid:{{ color:'rgba(0,0,0,0.05)' }} }}
      }}
    }}
  }});
  if (zones.length) {{
    const zoneDs = zones.map((z, i) => ({{
      label: '充电',
      data: [{{x:z[0],y:100}}, {{x:z[1],y:100}}],
      type: 'line',
      borderColor: '#1D9E75',
      borderWidth: 3,
      pointRadius: 0,
      spanGaps: true,
      fill: false
    }}));
    zoneDs.forEach(ds => chart.data.datasets.push(ds));
    chart.update();
  }}
}})();

const anrData = {anr_chart_json};
new Chart(document.getElementById('anrChart'), {{
  type: 'bar',
  data: {{
    labels: anrData.labels,
    datasets: [{{
      label: 'ANR 次数',
      data: anrData.counts,
      backgroundColor: '#E24B4A99',
      borderColor: '#E24B4A',
      borderWidth: 1,
      borderRadius: 4
    }}]
  }},
  options: {{
    indexAxis: 'y',
    responsive: true, maintainAspectRatio: false,
    plugins: {{ legend: {{ display: false }} }},
    scales: {{
      x: {{ ticks:{{ color:'#6b6a64', font:{{size:11}}, precision:0 }}, grid:{{ color:'rgba(0,0,0,0.05)' }} }},
      y: {{ ticks:{{ color:'#6b6a64', font:{{size:11}} }}, grid:{{ display:false }} }}
    }}
  }}
}});

function toggleMore(prefix) {{
  var body = document.getElementById(prefix + 'More');
  var btn = document.getElementById(prefix + 'Btn');
  if (body.hidden) {{
    body.hidden = false;
    btn.textContent = '收起明细';
  }} else {{
    body.hidden = true;
    btn.textContent = '展开其余 ' + body.rows.length + ' 条明细';
  }}
}}
</script>
</body>
</html>"""

    output.write_text(html_doc, encoding="utf-8")
    return output
