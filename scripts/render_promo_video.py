#!/usr/bin/env python3
"""Render a 1280x720 @ 30fps bilingual (EN/ES) promo video for Sihiza HUD using Cairo + GStreamer."""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import cairo

W, H = 1280, 720
FPS = 30
DURATION_SEC = 20
TOTAL_FRAMES = FPS * DURATION_SEC

# Sihiza Brand Blues & Accents
BG_DARK = (0.024, 0.075, 0.149)      # #061326
BG_NAVY = (0.043, 0.173, 0.365)      # #0B2C5D
COBALT = (0.106, 0.459, 0.737)       # #1B75BC
SKY = (0.220, 0.741, 0.973)          # #38BDF8
SKY_LIGHT = (0.729, 0.902, 0.992)    # #BAE6FD
GOLD = (0.886, 0.659, 0.231)         # #E2A83B
GREEN = (0.247, 0.725, 0.314)        # #3FB950
WHITE = (0.973, 0.980, 0.988)        # #F8FAFC
MUTED = (0.580, 0.639, 0.722)        # #94A3B8


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def rounded_rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def draw_text(
    ctx: cairo.Context,
    text: str,
    x: float,
    y: float,
    size: int = 22,
    bold: bool = False,
    color: tuple[float, float, float] = WHITE,
    alpha: float = 1.0,
    width: int | None = None,
    align: str = "left",
) -> None:
    ctx.save()
    ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size * 1.33)
    ctx.set_source_rgba(*color, alpha)
    ext = ctx.text_extents(text)
    tx = x
    if width is not None:
        if align == "center":
            tx = x + (width - ext.width) / 2.0 - ext.x_bearing
        elif align == "right":
            tx = x + width - ext.width - ext.x_bearing
    ctx.move_to(tx, y + size * 1.1)
    ctx.show_text(text)
    ctx.restore()


def draw_background(ctx: cairo.Context, t_global: float) -> None:
    pat = cairo.LinearGradient(0, 0, W, H)
    pat.add_color_stop_rgb(0.0, *BG_DARK)
    pat.add_color_stop_rgb(0.55, *BG_NAVY)
    pat.add_color_stop_rgb(1.0, 0.055, 0.200, 0.420)
    ctx.set_source(pat)
    ctx.rectangle(0, 0, W, H)
    ctx.fill()

    # Subtle animated grid
    ctx.set_source_rgba(*SKY, 0.05)
    ctx.set_line_width(1.0)
    offset = (t_global * 18) % 64
    for gx in range(-64, W + 64, 64):
        ctx.move_to(gx + offset, 0)
        ctx.line_to(gx + offset, H)
    for gy in range(0, H, 64):
        ctx.move_to(0, gy)
        ctx.line_to(W, gy)
    ctx.stroke()


def draw_shield_emblem(ctx: cairo.Context, cx: float, cy: float, scale: float, pulse_p: float) -> None:
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(scale, scale)

    rounded_rect(ctx, -64, -64, 128, 128, 28)
    ctx.set_source_rgba(*BG_DARK, 0.92)
    ctx.fill_preserve()
    ctx.set_source_rgba(*SKY, 0.9)
    ctx.set_line_width(4.0)
    ctx.stroke()

    # Inner shield
    ctx.move_to(0, -44)
    ctx.line_to(38, -28)
    ctx.line_to(38, 0)
    ctx.curve_to(38, 24, 22, 38, 0, 46)
    ctx.curve_to(-22, 38, -38, 24, -38, 0)
    ctx.line_to(-38, -28)
    ctx.close_path()
    ctx.set_source_rgba(*COBALT, 0.28)
    ctx.fill_preserve()
    ctx.set_source_rgba(*SKY, 0.5)
    ctx.set_line_width(2.0)
    ctx.stroke()

    # Telemetry pulse
    pts = [(-38, 6), (-20, 6), (-11, -22), (1, 24), (13, -10), (21, 6), (36, -18)]
    ctx.move_to(*pts[0])
    for px, py in pts[1:]:
        ctx.line_to(px, py)
    ctx.set_source_rgba(*SKY, 0.95)
    ctx.set_line_width(6.0)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.stroke()

    # Gold arrow tip
    ctx.move_to(26, -19)
    ctx.line_to(38, -20)
    ctx.line_to(36, -8)
    ctx.set_source_rgba(*GOLD, 1.0)
    ctx.set_line_width(5.5)
    ctx.stroke()

    # Status dot
    r = 6.5 + 1.5 * math.sin(pulse_p * math.pi * 2)
    ctx.arc(36, -38, r, 0, math.pi * 2)
    ctx.set_source_rgba(*SKY, 1.0)
    ctx.fill()
    ctx.restore()


def draw_card(ctx: cairo.Context, x: float, y: float, w: float, h: float, title: str, badge: str, rows: list[tuple[str, str, tuple]], alpha: float = 1.0) -> None:
    ctx.save()
    rounded_rect(ctx, x, y, w, h, 14)
    ctx.set_source_rgba(0.035, 0.095, 0.190, 0.88 * alpha)
    ctx.fill_preserve()
    ctx.set_source_rgba(*SKY, 0.38 * alpha)
    ctx.set_line_width(1.8)
    ctx.stroke()

    draw_text(ctx, title, x + 18, y + 14, size=14, bold=True, color=SKY, alpha=alpha)
    draw_text(ctx, badge, x + w - 110, y + 14, size=12, bold=True, color=GOLD, alpha=alpha, width=92, align="right")

    ctx.set_source_rgba(*SKY, 0.18 * alpha)
    ctx.move_to(x + 16, y + 44)
    ctx.line_to(x + w - 16, y + 44)
    ctx.set_line_width(1.0)
    ctx.stroke()

    ry = y + 56
    for k, v, col in rows:
        draw_text(ctx, k, x + 18, ry, size=13, color=MUTED, alpha=alpha)
        draw_text(ctx, v, x + 160, ry, size=13, bold=True, color=col, alpha=alpha, width=int(w - 178), align="right")
        ry += 30
    ctx.restore()


def render_frame(ctx: cairo.Context, frame_idx: int) -> None:
    t = frame_idx / FPS
    draw_background(ctx, t)

    # Top subtle brand bar
    draw_text(ctx, "SIHIZA TECH · OPEN SOURCE", 48, 28, size=11, bold=True, color=SKY_LIGHT, alpha=0.65)
    draw_text(ctx, "sihiza-hud v1.0.0", W - 260, 28, size=11, bold=True, color=GOLD, alpha=0.8, width=212, align="right")

    scene = int(t // 4)
    st = (t % 4.0) / 4.0
    p = ease_out(min(1.0, st * 2.2))

    if scene == 0:
        # Scene 1: Hero Intro
        draw_shield_emblem(ctx, W / 2, 235 + (1 - p) * 24, 1.15 * (0.85 + 0.15 * p), t)
        draw_text(ctx, "Sihiza HUD", 0, 345, size=48, bold=True, color=WHITE, alpha=p, width=W, align="center")
        draw_text(
            ctx,
            "Minimalist Linux Desktop, Network & Cloud Infrastructure HUD",
            0, 422, size=20, bold=False, color=SKY_LIGHT, alpha=p, width=W, align="center",
        )
        draw_text(
            ctx,
            "Monitor minimalista para escritorio Linux, Red e Infraestructura Cloud",
            0, 458, size=17, bold=False, color=MUTED, alpha=p, width=W, align="center",
        )
        # Pills
        pills = ["GTK 3 + Wayland", "Zero Telemetry", "~45 MB PSS", "MIT License"]
        px = 270
        for idx, pl in enumerate(pills):
            rounded_rect(ctx, px + idx * 188, 525, 172, 38, 19)
            ctx.set_source_rgba(*COBALT, 0.35 * p)
            ctx.fill_preserve()
            ctx.set_source_rgba(*SKY, 0.6 * p)
            ctx.set_line_width(1.4)
            ctx.stroke()
            draw_text(ctx, pl, px + idx * 188, 534, size=12, bold=True, color=WHITE, alpha=p, width=172, align="center")

    elif scene == 1:
        # Scene 2: Unified & Split Glass HUD
        draw_text(ctx, "Unified & Split Glass HUD  |  Modo Unificado y Separado", 60, 74, size=24, bold=True, color=WHITE, alpha=p)
        draw_text(ctx, "Pin to Wayland desktop wallpaper or float on top · Anclado al fondo o flotante", 60, 114, size=15, color=SKY_LIGHT, alpha=p)

        slide = (1.0 - p) * 40
        draw_card(
            ctx, 64, 175 + slide, 370, 230, "💻 PC LOCAL", "CPU 18%",
            [("CPU", "18.4% (49°C)", WHITE), ("RAM", "42% (6.7/16 GB)", WHITE), ("ISP / Red", "Online (14ms) · Cable 1000M", GREEN), ("NVMe /", "14% (182G free)", WHITE)],
            alpha=p,
        )
        draw_card(
            ctx, 456, 175 + slide * 1.4, 370, 230, "🌐 WEBSITES & APIs", "3/3 OK",
            [("api.example.com", "SSL 78d · 180ms", GREEN), ("/health", "● 200 OK (92ms)", GREEN), ("app.example.com", "SSL 64d · 210ms", GREEN), ("TLS", "Let's Encrypt", SKY_LIGHT)],
            alpha=p,
        )
        draw_card(
            ctx, 848, 175 + slide * 1.8, 370, 230, "🚨 ALERTAS ACTIVAS", "0",
            [("Status", "Sin alertas activas", GREEN), ("Confirmaciones", "2 muestras seguidas", SKY_LIGHT), ("Notificaciones", "Iconos por severidad", GOLD), ("Tray", "Ayatana AppIndicator", WHITE)],
            alpha=p,
        )
        draw_text(ctx, "Click ✕ on a card in Split Mode to hide only that card · Cierra tarjetas individuales sin salir", 60, 455, size=15, color=MUTED, alpha=p)

    elif scene == 2:
        # Scene 3: Root-Cause Connectivity Decision Tree
        draw_text(ctx, "Smart Root-Cause Connectivity Tree  |  Árbol de Causa Raíz", 60, 74, size=24, bold=True, color=WHITE, alpha=p)
        draw_text(ctx, "Detects Wi-Fi vs. Wired Ethernet, Router, System DNS vs. 1.1.1.1 / 8.8.8.8, and ISP saturation", 60, 114, size=15, color=SKY_LIGHT, alpha=p)

        nodes = [
            ("1. Enlace Físico", "Wi-Fi (dBm) vs Cable (Mbps)", SKY),
            ("2. Router / GW", "/proc/net/route · Local LAN", SKY),
            ("3. DNS Equipo", "Auto-detect vs 1.1.1.1 / 8.8.8.8", GOLD),
            ("4. Latencia ISP", "Suprime falsas alertas web", GREEN),
        ]
        nx = 65
        for i, (nt, nd, ncol) in enumerate(nodes):
            np = ease_out(max(0.0, min(1.0, (st - i * 0.12) * 3.0)))
            draw_card(ctx, nx + i * 295, 200 + (1 - np) * 25, 265, 165, nt, "AUTO", [(nd, "", ncol), ("Sin dependencias", "Kernel /proc & /sys", WHITE)], alpha=np)
            if i < 3:
                ctx.set_source_rgba(*GOLD, 0.85 * np)
                ctx.set_line_width(3.0)
                ctx.move_to(nx + i * 295 + 268, 282)
                ctx.line_to(nx + i * 295 + 292, 282)
                ctx.stroke()

        draw_card(
            ctx, 65, 415, 1150, 120,
            "DIAGNÓSTICO ACCIONABLE  ·  ACTIONABLE DIAGNOSTICS", "ZERO SPAM",
            [("Si DNS del equipo cae pero 1.1.1.1 responde:", "Sugiere cambiar DNS a 1.1.1.1 / 8.8.8.8 y bloquea falsas alertas web", GOLD)],
            alpha=p,
        )

    elif scene == 3:
        # Scene 4: Zabbix Templates & Performance Profiles
        draw_text(ctx, "Accumulable Zabbix Templates & Power Profiles", 60, 74, size=24, bold=True, color=WHITE, alpha=p)
        draw_text(ctx, "Stack multiple templates per host · Per-item Active/Alert toggles · Live Eco / Balanced / Turbo", 60, 114, size=15, color=SKY_LIGHT, alpha=p)

        draw_card(
            ctx, 65, 180, 560, 320,
            "📦 TEMPLATES ACUMULABLES", "Zabbix XML/JSON/YAML",
            [
                ("Template Original", "Base Sihiza HUD (siempre activo)", GREEN),
                ("+ Adicional 1", "Docker Host & Containers (15s timeout)", SKY_LIGHT),
                ("+ Adicional 2", "PostgreSQL (:5432) [Activo ✓ | Alerta ✓]", SKY_LIGHT),
                ("+ Adicional 3", "Nginx Reverse Proxy [Activo ✓ | Alerta ✕]", GOLD),
                ("Descubridor", "Escaneo automático de puertos y endpoints", WHITE),
            ],
            alpha=p,
        )
        draw_card(
            ctx, 655, 180, 560, 320,
            "⚡ PERFILES DE RENDIMIENTO", "LIVE SWITCH",
            [
                ("🌱 Eco / Batería", "Local 5s · Cloud 60s · ss pausado oculto", SKY_LIGHT),
                ("⚖ Balanceado", "Local 3s · Cloud 30s · ~45 MB PSS", GREEN),
                ("🚀 Turbo / En vivo", "Local 1s · Cloud 10s · Tiempo real", GOLD),
                ("Histéresis", "2 confirmaciones seguidas (anti-falsas)", WHITE),
                ("Timeouts", "Configurables por host, template e ítem", WHITE),
            ],
            alpha=p,
        )

    else:
        # Scene 5: Install & Open Source
        draw_text(ctx, "Ready in Seconds  |  Instalación en 1 Comando", 60, 74, size=24, bold=True, color=WHITE, alpha=p)
        draw_text(ctx, "Debian / Ubuntu / Pop!_OS / Mint · .deb · AppImage · Source", 60, 114, size=15, color=SKY_LIGHT, alpha=p)

        draw_card(
            ctx, 65, 180, 1150, 195,
            "$_ ONE-LINE LINUX INSTALLER", "BASH",
            [
                ("$", "curl -fsSL https://raw.githubusercontent.com/sihizatech-oss/sihiza-hud/main/scripts/install-online.sh | bash", SKY_LIGHT),
                ("Package .deb", "sudo apt install ./sihiza-hud_1.0.0_all.deb", GREEN),
                ("AppImage", "./SihizaHUD-1.0.0-x86_64.AppImage", GOLD),
            ],
            alpha=p,
        )
        draw_shield_emblem(ctx, 130, 495, 0.72, t)
        draw_text(ctx, "github.com/sihizatech-oss/sihiza-hud", 215, 455, size=26, bold=True, color=WHITE, alpha=p)
        draw_text(ctx, "Open Source (MIT) · Built with care by Sihiza Tech  |  Hecho con dedicación para la comunidad", 215, 502, size=15, color=SKY_LIGHT, alpha=p)

    # Bottom progress bar
    ctx.set_source_rgba(*SKY, 0.22)
    ctx.rectangle(48, H - 34, W - 96, 4)
    ctx.fill()
    ctx.set_source_rgba(*SKY, 0.95)
    ctx.rectangle(48, H - 34, (W - 96) * (frame_idx / max(1, TOTAL_FRAMES - 1)), 4)
    ctx.fill()


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    out_mp4 = root / "assets" / "sihiza-hud-promo.mp4"
    tmp_dir = Path(tempfile.mkdtemp(prefix="sihiza_promo_"))
    try:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        ctx = cairo.Context(surf)
        for i in range(TOTAL_FRAMES):
            render_frame(ctx, i)
            surf.write_to_png(str(tmp_dir / f"frame_{i:04d}.png"))

        cmd = [
            "gst-launch-1.0", "-q",
            "multifilesrc", f"location={tmp_dir}/frame_%04d.png", "index=0",
            f"caps=image/png,framerate={FPS}/1",
            "!", "pngdec",
            "!", "videoconvert",
            "!", "video/x-raw,format=I420",
            "!", "openh264enc", "bitrate=1800000",
            "!", "h264parse",
            "!", "mp4mux",
            "!", "filesink", f"location={out_mp4}",
        ]
        subprocess.run(cmd, check=True)
        sz_kb = out_mp4.stat().st_size // 1024
        print(f"Rendered MP4: {out_mp4} ({sz_kb} KB)")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
