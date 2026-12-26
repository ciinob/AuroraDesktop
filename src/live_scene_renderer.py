# -*- coding: utf-8 -*-
"""Aurora Native Real-Time GPU GLSL Wallpaper Scene Engine.

Renders continuous, infinite, loop-free live wallpaper scenes directly on the GPU
using PySide6 QOpenGLWidget + GLSL 330 core fragment shaders:
  - Zero loop boundary / zero video demuxer stutter (monotonic continuous `u_time`)
  - Lossless original textures & masks unpacked from local scene folders (`*.aurorascene`)
  - Minimal RAM footprint (textures live in GPU VRAM; no multi-hundred-MB video decoder queues)
  - Automatic pause to 0% GPU when occluded by fullscreen/maximized windows or paused by user
"""
from __future__ import annotations

import json
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QImageReader, QSurfaceFormat
from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture, QOpenGLVertexArrayObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from win32_utils import (
    attach_window_to_wallpaper_layer,
    detach_window_from_wallpaper_layer,
)

# OpenGL constants (avoid needing PyOpenGL dependency)
_GL_COLOR_BUFFER_BIT = 0x00004000
_GL_TRIANGLE_STRIP = 0x0005
_GL_TEXTURE0 = 0x84C0
_GL_TEXTURE1 = 0x84C1
_GL_TEXTURE2 = 0x84C2

_VERTEX_SHADER = """
#version 330 core
const vec2 POS[4] = vec2[](
    vec2(-1.0, -1.0),
    vec2( 1.0, -1.0),
    vec2(-1.0,  1.0),
    vec2( 1.0,  1.0)
);
out vec2 v_uv;
void main() {
    vec2 p = POS[gl_VertexID];
    // Flip Y so uv (0,0) is top-left matching standard image coordinates
    v_uv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5);
    gl_Position = vec4(p, 0.0, 1.0);
}
"""

_COMMON_GLSL = """
uniform sampler2D u_bg;
uniform sampler2D u_mask;
uniform sampler2D u_normal;
uniform float u_time;
uniform float u_img_aspect;
uniform float u_view_aspect;
uniform int u_fit_mode; // 0 = fill (cover), 1 = contain

float hash21(vec2 p) {
    p = fract(p * vec2(234.34, 435.345));
    p += dot(p, p + 34.23);
    return fract(p.x * p.y);
}

float vnoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 4; i++) {
        v += a * vnoise(p);
        p = p * 2.03 + vec2(13.7, 7.3);
        a *= 0.5;
    }
    return v;
}

vec2 map_uv(vec2 uv, out bool inside) {
    inside = true;
    vec2 out_uv = uv;
    if (u_fit_mode == 1) {
        // Contain (letterbox)
        if (u_view_aspect > u_img_aspect) {
            float s = u_view_aspect / u_img_aspect;
            out_uv.x = (uv.x - 0.5) * s + 0.5;
        } else {
            float s = u_img_aspect / u_view_aspect;
            out_uv.y = (uv.y - 0.5) * s + 0.5;
        }
        if (out_uv.x < 0.0 || out_uv.x > 1.0 || out_uv.y < 0.0 || out_uv.y > 1.0) {
            inside = false;
        }
    } else {
        // Fill (center-crop)
        if (u_view_aspect > u_img_aspect) {
            float s = u_img_aspect / u_view_aspect;
            out_uv.y = (uv.y - 0.5) * s + 0.5;
        } else {
            float s = u_view_aspect / u_img_aspect;
            out_uv.x = (uv.x - 0.5) * s + 0.5;
        }
    }
    return out_uv;
}
"""

_FRAGMENT_AURORA_LAKE = (
    "#version 330 core\n"
    "in vec2 v_uv;\n"
    "out vec4 fragColor;\n"
    + _COMMON_GLSL
    + """
void main() {
    bool inside;
    vec2 uv = map_uv(v_uv, inside);
    if (!inside) {
        fragColor = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }

    float t = u_time;
    float wmask = texture(u_mask, uv).r;

    // 1. Dual counter-scrolling normal-map lake water ripples (matches WE waterripple)
    vec2 n_uv1 = uv * vec2(3.6, 8.2) + vec2(t * 0.018, t * 0.036);
    vec2 n_uv2 = uv * vec2(6.2, 13.5) + vec2(-t * 0.015, t * 0.048);
    vec2 n1 = texture(u_normal, n_uv1).rg * 2.0 - 1.0;
    vec2 n2 = texture(u_normal, n_uv2).rg * 2.0 - 1.0;
    vec2 ripple = (n1 * 0.62 + n2 * 0.38);

    // Stronger gentle perspective ripple towards foreground of lake
    float depth_boost = smoothstep(0.54, 0.98, uv.y) * 0.65 + 0.55;
    vec2 disp = ripple * vec2(0.0042, 0.0026) * wmask * depth_boost;
    vec2 sample_uv = clamp(uv + disp, vec2(0.001), vec2(0.999));

    vec3 col = texture(u_bg, sample_uv).rgb;

    // Subtle specular shimmer on water crests
    float glint = pow(max(0.0, ripple.y * 0.7 + ripple.x * 0.3), 3.0) * wmask * 0.075;
    col += vec3(0.32, 0.72, 0.85) * glint;

    // 2. Living aurora luminescence & soft drifting high clouds in sky
    float sky_mask = (1.0 - wmask) * smoothstep(0.62, 0.14, uv.y);
    float cloud_n = fbm(vec2(uv.x * 2.6 + t * 0.014, uv.y * 3.4 - t * 0.008));
    float cloud_n2 = fbm(vec2(uv.x * 4.2 - t * 0.011, uv.y * 2.2 + t * 0.006));
    float aurora_wave = 0.5 + 0.5 * sin(uv.x * 4.8 + cloud_n * 3.2 + t * 0.32);
    float sky_luma = dot(col, vec3(0.25, 0.55, 0.35));
    // Gently pulse existing bright teal/violet aurora regions without washing out dark mountains
    float aurora_boost = sky_mask * smoothstep(0.14, 0.52, sky_luma) * (aurora_wave - 0.45) * 0.14;
    col += vec3(0.18, 0.78, 0.72) * max(0.0, aurora_boost);
    col += vec3(0.30, 0.16, 0.58) * max(0.0, -aurora_boost * 0.65);

    // Subtle soft mist drift over valley horizon
    float mist_band = smoothstep(0.60, 0.45, uv.y) * smoothstep(0.24, 0.44, uv.y) * (1.0 - wmask);
    col += vec3(0.16, 0.22, 0.34) * (cloud_n2 - 0.5) * 0.045 * mist_band;

    // 3. Twinkling starfield across dark upper sky (never loops)
    if (sky_mask > 0.05) {
        vec2 grid = vec2(96.0, 54.0);
        vec2 cell = floor(uv * grid);
        vec2 f = fract(uv * grid) - 0.5;
        float rnd = hash21(cell);
        if (rnd > 0.915) {
            vec2 jitter = (vec2(hash21(cell + 17.3), hash21(cell + 41.9)) - 0.5) * 0.55;
            float d = length(f - jitter);
            float phase = hash21(cell + 73.1) * 6.28318 + t * (1.1 + hash21(cell + 9.2) * 1.9);
            float twinkle = 0.35 + 0.65 * pow(0.5 + 0.5 * sin(phase), 2.5);
            float star = smoothstep(0.14, 0.0, d) * twinkle;
            // Suppress stars over dark foreground left cliff using sky brightness/position
            float cliff_guard = smoothstep(0.08, 0.26, sky_luma + smoothstep(0.32, 0.45, uv.x) * 0.25);
            vec3 star_col = mix(vec3(0.80, 0.94, 1.0), vec3(0.95, 0.86, 1.0), hash21(cell + 3.1));
            col += star_col * star * 0.48 * sky_mask * cliff_guard;
        }
    }

    fragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
"""
)

_FRAGMENT_MOUNT_FUJI = (
    "#version 330 core\n"
    "in vec2 v_uv;\n"
    "out vec4 fragColor;\n"
    + _COMMON_GLSL
    + """
float shooting_star_layer(vec2 uv, float t, float period, float offset, vec2 start_pt, vec2 dir, float len_trail) {
    float cycle = floor((t + offset) / period);
    float local_t = fract((t + offset) / period);
    // Meteor flashes briskly during first 18% of its cycle
    float active_dur = 0.16;
    if (local_t > active_dur) return 0.0;

    float prog = local_t / active_dur;
    // Slight deterministic per-cycle variation in starting position
    vec2 jitter = vec2(hash21(vec2(cycle, period)) - 0.5, hash21(vec2(period, cycle + 5.0)) - 0.5) * vec2(0.34, 0.14);
    vec2 origin = start_pt + jitter;
    vec2 ndir = normalize(dir);
    vec2 head = origin + ndir * (prog * 0.28);

    // Aspect-corrected projection onto meteor segment
    vec2 asp = vec2(u_view_aspect, 1.0);
    vec2 rel = (uv - head) * asp;
    vec2 d_asp = normalize(ndir * asp);
    float along = dot(rel, -d_asp);
    if (along < -0.004 || along > len_trail) return 0.0;

    float perp = length(rel + d_asp * along);
    float fade = smoothstep(0.0, 0.15, prog) * (1.0 - smoothstep(0.65, 1.0, prog));
    float trail_falloff = pow(max(0.0, 1.0 - along / len_trail), 2.2);
    float core = exp(-perp * 520.0) * trail_falloff;
    float halo = exp(-perp * 150.0) * trail_falloff * 0.35;
    float head_glow = exp(-length(rel) * 190.0) * 0.9;
    return (core + halo + head_glow) * fade;
}

void main() {
    bool inside;
    vec2 uv = map_uv(v_uv, inside);
    if (!inside) {
        fragColor = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }

    float t = u_time;
    float wmask = texture(u_mask, uv).r;

    // 1. Silky Mount Fuji lake water ripples (masked around wooden posts & shoreline!)
    vec2 n_uv1 = uv * vec2(4.0, 9.0) + vec2(t * 0.020, t * 0.032);
    vec2 n_uv2 = uv * vec2(7.0, 14.5) + vec2(-t * 0.016, t * 0.044);
    vec2 n1 = texture(u_normal, n_uv1).rg * 2.0 - 1.0;
    vec2 n2 = texture(u_normal, n_uv2).rg * 2.0 - 1.0;
    vec2 ripple = (n1 * 0.6 + n2 * 0.4);
    float depth_boost = smoothstep(0.70, 0.99, uv.y) * 0.6 + 0.55;
    vec2 disp = ripple * vec2(0.0045, 0.0024) * wmask * depth_boost;
    vec2 sample_uv = clamp(uv + disp, vec2(0.001), vec2(0.999));

    vec3 col = texture(u_bg, sample_uv).rgb;

    // Gentle purple-pink water surface glint
    float glint = pow(max(0.0, ripple.y * 0.75 + ripple.x * 0.25), 3.0) * wmask * 0.065;
    col += vec3(0.88, 0.65, 1.0) * glint;

    // 2. Breathing Milky Way galaxy & subtle twilight glow in upper sky
    float sky_zone = smoothstep(0.60, 0.15, uv.y) * (1.0 - wmask);
    float gal_n = fbm(vec2(uv.x * 3.0 + t * 0.012, uv.y * 3.6 - t * 0.007));
    float luma = dot(col, vec3(0.3, 0.5, 0.2));
    // Highlight bright purple Milky Way clouds softly without brightening the dark mountain silhouette
    float mt_guard = smoothstep(0.18, 0.42, luma);
    float gal_pulse = (0.5 + 0.5 * sin(t * 0.45 + gal_n * 3.5)) - 0.45;
    col += vec3(0.72, 0.42, 0.98) * max(0.0, gal_pulse) * 0.11 * sky_zone * mt_guard;

    // Subtle soft twilight ray breathe from left horizon
    float left_glow = smoothstep(0.42, 0.0, uv.x) * smoothstep(0.68, 0.40, uv.y) * smoothstep(0.15, 0.48, uv.y);
    col += vec3(0.95, 0.68, 0.98) * left_glow * (0.025 + 0.020 * sin(t * 0.55));

    // 3. Twinkling stars in upper purple sky
    if (sky_zone > 0.05) {
        vec2 grid = vec2(88.0, 52.0);
        vec2 cell = floor(uv * grid);
        vec2 f = fract(uv * grid) - 0.5;
        float rnd = hash21(cell);
        if (rnd > 0.91) {
            vec2 jitter = (vec2(hash21(cell + 11.7), hash21(cell + 29.3)) - 0.5) * 0.55;
            float d = length(f - jitter);
            float phase = hash21(cell + 57.1) * 6.28318 + t * (1.2 + hash21(cell + 4.8) * 2.1);
            float twinkle = 0.25 + 0.75 * pow(0.5 + 0.5 * sin(phase), 3.0);
            float cross_glint = (exp(-abs(f.x - jitter.x) * 42.0) * exp(-abs(f.y - jitter.y) * 9.0) +
                                 exp(-abs(f.y - jitter.y) * 42.0) * exp(-abs(f.x - jitter.x) * 9.0)) * 0.35;
            float star = (smoothstep(0.12, 0.0, d) + cross_glint) * twinkle;
            col += vec3(0.96, 0.88, 1.0) * star * 0.45 * sky_zone * mt_guard;
        }
    }

    // 4. Asynchronous diagonal shooting stars across the night sky (never loop!)
    if (sky_zone > 0.05 && mt_guard > 0.15) {
        float s = 0.0;
        s += shooting_star_layer(uv, t, 6.7,  1.2, vec2(0.74, 0.10), vec2(0.52, 0.62), 0.13);
        s += shooting_star_layer(uv, t, 9.3,  4.8, vec2(0.56, 0.08), vec2(0.48, 0.58), 0.11);
        s += shooting_star_layer(uv, t, 12.9, 8.1, vec2(0.32, 0.12), vec2(0.55, 0.60), 0.12);
        s += shooting_star_layer(uv, t, 16.3, 2.5, vec2(0.82, 0.18), vec2(0.46, 0.58), 0.10);
        col += vec3(0.97, 0.92, 1.0) * min(1.3, s) * sky_zone * mt_guard;
    }

    // 5. Drifting glowing fireflies near shoreline & lake reflection
    if (uv.y > 0.52) {
        vec2 asp = vec2(u_view_aspect, 1.0);
        float ff_sum = 0.0;
        for (int i = 0; i < 14; i++) {
            float fi = float(i);
            float bx = fract(0.09 + fi * 0.173);
            float by = 0.62 + fract(fi * 0.317) * 0.32;
            vec2 pos = vec2(
                bx + 0.045 * sin(t * (0.28 + fi * 0.023) + fi * 2.1),
                by + 0.024 * cos(t * (0.35 + fi * 0.019) + fi * 1.7)
            );
            float d = length((uv - pos) * asp);
            float pulse = 0.25 + 0.75 * pow(0.5 + 0.5 * sin(t * (1.1 + fract(fi * 0.41) * 1.3) + fi * 3.7), 2.5);
            float core = exp(-d * 340.0) * 0.9;
            float halo = exp(-d * 85.0) * 0.28;
            ff_sum += (core + halo) * pulse;
        }
        col += vec3(0.96, 0.86, 1.0) * min(0.85, ff_sum);
    }

    fragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
"""
)

SHADER_MAP = {
    "aurora_lake": _FRAGMENT_AURORA_LAKE,
    "mount_fuji": _FRAGMENT_MOUNT_FUJI,
}


def load_scene_metadata(scene_dir: Path) -> dict | None:
    """Read and validate `scene.json` inside a `.aurorascene` folder."""
    meta_path = Path(scene_dir) / "scene.json"
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        shader = str(data.get("shader", "")).strip().lower()
        if shader not in SHADER_MAP:
            return None
        return {
            "name": str(data.get("name") or scene_dir.stem),
            "shader": shader,
            "fps": max(15, min(60, int(data.get("fps", 30)))),
        }
    except Exception:
        return None


def _load_image_rgba(path: Path) -> QImage:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        return QImage()
    return img.convertToFormat(QImage.Format.Format_RGBA8888)


class AuroraLiveSceneSurface(QOpenGLWidget):
    """Per-monitor GPU GLSL live wallpaper surface embedded behind Win11 desktop icons."""

    def __init__(self, monitor_key: str, phys_rect: tuple[int, int, int, int], fit_mode: str = "fill"):
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setSwapInterval(0)
        self.setFormat(fmt) if False else None
        super().__init__(None)
        self.setFormat(fmt)

        self.monitor_key = monitor_key
        self.phys_rect = phys_rect
        self.fit_mode = fit_mode
        self._scene_dir: Path | None = None
        self._shader_key: str = "aurora_lake"
        self._fps: int = 30
        self._attached: bool = False
        self._paused_by_user: bool = False
        self._paused_by_occlusion: bool = False

        self._t_accum: float = 0.0
        self._last_tick: float = time.monotonic()

        self._prog: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._tex_bg: QOpenGLTexture | None = None
        self._tex_mask: QOpenGLTexture | None = None
        self._tex_normal: QOpenGLTexture | None = None
        self._img_aspect: float = 16.0 / 9.0
        self._gl_ready: bool = False
        self._pending_reload: bool = False

        self._loc_time = -1
        self._loc_img_aspect = -1
        self._loc_view_aspect = -1
        self._loc_fit_mode = -1
        self._loc_bg = -1
        self._loc_mask = -1
        self._loc_normal = -1

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

    def _ensure_attached(self) -> bool:
        pw = max(1, self.phys_rect[2] - self.phys_rect[0])
        ph = max(1, self.phys_rect[3] - self.phys_rect[1])
        if self.width() <= 1 or self.height() <= 1:
            self.resize(pw, ph)
        if not self.isVisible():
            self.show()
        hwnd = int(self.winId())
        ok = attach_window_to_wallpaper_layer(hwnd, self.phys_rect)
        self._attached = ok
        return ok

    def set_scene(
        self,
        scene_dir: Path,
        paused_by_user: bool = False,
        paused_by_occlusion: bool = False,
    ) -> bool:
        meta = load_scene_metadata(scene_dir)
        if meta is None:
            return False
        self._paused_by_user = bool(paused_by_user)
        self._paused_by_occlusion = bool(paused_by_occlusion)

        same = self._scene_dir == scene_dir
        self._scene_dir = scene_dir
        self._shader_key = meta["shader"]
        self._fps = int(meta["fps"])
        self._timer.setInterval(max(16, int(round(1000.0 / self._fps))))

        self._ensure_attached()
        if not same:
            if self._gl_ready:
                self.makeCurrent()
                self._upload_scene_resources()
                self.doneCurrent()
            else:
                self._pending_reload = True
        self._sync_timer()
        self.update()
        return True

    def update_geometry(self, phys_rect: tuple[int, int, int, int]):
        self.phys_rect = phys_rect
        self._ensure_attached()
        self.update()

    def set_fit_mode(self, fit_mode: str):
        if fit_mode not in ("fill", "contain"):
            return
        self.fit_mode = fit_mode
        self.update()

    def set_audio(self, muted: bool, volume: int):
        # Native shader scenes are silent by design
        pass

    def set_paused_flags(
        self,
        paused_by_user: bool | None = None,
        paused_by_occlusion: bool | None = None,
    ):
        if paused_by_user is not None:
            self._paused_by_user = bool(paused_by_user)
        if paused_by_occlusion is not None:
            self._paused_by_occlusion = bool(paused_by_occlusion)
        self._sync_timer()

    def _sync_timer(self):
        should_pause = self._paused_by_user or self._paused_by_occlusion
        if should_pause:
            self._timer.stop()
        else:
            self._last_tick = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()

    def is_video_active(self) -> bool:
        return self._scene_dir is not None

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def _on_tick(self):
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self._last_tick))
        self._last_tick = now
        self._t_accum += dt
        self.update()

    # ------------------------------------------------------------------
    # OpenGL Lifecycle
    # ------------------------------------------------------------------
    def initializeGL(self):
        self._gl_ready = True
        if self._scene_dir is not None or self._pending_reload:
            self._upload_scene_resources()
            self._pending_reload = False

    def _destroy_gl_resources(self):
        for attr in ("_tex_bg", "_tex_mask", "_tex_normal"):
            tex = getattr(self, attr, None)
            if tex is not None:
                try:
                    tex.destroy()
                except Exception:
                    pass
                setattr(self, attr, None)
        if self._vao is not None:
            try:
                self._vao.destroy()
            except Exception:
                pass
            self._vao = None
        if self._prog is not None:
            try:
                self._prog.deleteLater()
            except Exception:
                pass
            self._prog = None

    def _make_texture(self, img: QImage, repeat: bool = False) -> QOpenGLTexture:
        tex = QOpenGLTexture(img)
        tex.setMinificationFilter(QOpenGLTexture.Filter.Linear)
        tex.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
        wrap = QOpenGLTexture.WrapMode.Repeat if repeat else QOpenGLTexture.WrapMode.ClampToEdge
        tex.setWrapMode(wrap)
        return tex

    def _upload_scene_resources(self):
        self._destroy_gl_resources()
        if self._scene_dir is None:
            return

        frag_src = SHADER_MAP.get(self._shader_key, _FRAGMENT_AURORA_LAKE)
        prog = QOpenGLShaderProgram(self)
        prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERTEX_SHADER)
        prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, frag_src)
        if not prog.link():
            return
        self._prog = prog
        self._vao = QOpenGLVertexArrayObject(self)
        self._vao.create()
        self._loc_time = prog.uniformLocation("u_time")
        self._loc_img_aspect = prog.uniformLocation("u_img_aspect")
        self._loc_view_aspect = prog.uniformLocation("u_view_aspect")
        self._loc_fit_mode = prog.uniformLocation("u_fit_mode")
        self._loc_bg = prog.uniformLocation("u_bg")
        self._loc_mask = prog.uniformLocation("u_mask")
        self._loc_normal = prog.uniformLocation("u_normal")

        bg_img = _load_image_rgba(self._scene_dir / "bg.png")
        if bg_img.isNull():
            bg_img = QImage(4, 4, QImage.Format.Format_RGBA8888)
            bg_img.fill(Qt.black)
        self._img_aspect = max(0.1, float(bg_img.width()) / max(1.0, float(bg_img.height())))
        self._tex_bg = self._make_texture(bg_img, repeat=False)

        mask_img = _load_image_rgba(self._scene_dir / "water_mask.png")
        if mask_img.isNull():
            mask_img = QImage(4, 4, QImage.Format.Format_RGBA8888)
            mask_img.fill(Qt.black)
        self._tex_mask = self._make_texture(mask_img, repeat=False)

        norm_img = _load_image_rgba(self._scene_dir / "water_normal.png")
        if norm_img.isNull():
            norm_img = QImage(4, 4, QImage.Format.Format_RGBA8888)
            norm_img.fill(Qt.gray)
        self._tex_normal = self._make_texture(norm_img, repeat=True)

    def paintGL(self):
        ctx = self.context()
        if ctx is None:
            return
        f = ctx.functions()
        f.glClearColor(0.0, 0.0, 0.0, 1.0)
        f.glClear(_GL_COLOR_BUFFER_BIT)
        if self._prog is None or not self._prog.isLinked() or self._tex_bg is None:
            return

        dpr = max(1.0, float(self.devicePixelRatioF()))
        vw = max(1.0, float(self.width()) * dpr)
        vh = max(1.0, float(self.height()) * dpr)

        self._prog.bind()
        if self._vao is not None and self._vao.isCreated():
            self._vao.bind()
        if self._loc_time >= 0:
            f.glUniform1f(self._loc_time, float(self._t_accum))
        if self._loc_img_aspect >= 0:
            f.glUniform1f(self._loc_img_aspect, float(self._img_aspect))
        if self._loc_view_aspect >= 0:
            f.glUniform1f(self._loc_view_aspect, float(vw / vh))
        if self._loc_fit_mode >= 0:
            f.glUniform1i(self._loc_fit_mode, 1 if self.fit_mode == "contain" else 0)

        self._tex_bg.bind(0)
        if self._loc_bg >= 0:
            f.glUniform1i(self._loc_bg, 0)

        if self._tex_mask is not None:
            self._tex_mask.bind(1)
            if self._loc_mask >= 0:
                f.glUniform1i(self._loc_mask, 1)

        if self._tex_normal is not None:
            self._tex_normal.bind(2)
            if self._loc_normal >= 0:
                f.glUniform1i(self._loc_normal, 2)

        f.glDrawArrays(_GL_TRIANGLE_STRIP, 0, 4)
        if self._vao is not None and self._vao.isCreated():
            self._vao.release()
        self._prog.release()

    def detach_and_close(self):
        self._timer.stop()
        if self._gl_ready:
            try:
                self.makeCurrent()
                self._destroy_gl_resources()
                self.doneCurrent()
            except Exception:
                pass
        self._scene_dir = None
        if self._attached:
            detach_window_from_wallpaper_layer(int(self.winId()))
            self._attached = False
        self.hide()
        self.close()
        self.deleteLater()
