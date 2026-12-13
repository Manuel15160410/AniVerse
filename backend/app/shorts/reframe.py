"""Reencuadre vertical 9:16 (Fase 4).

Matemática centralizada y testeable SIN FFmpeg: dado un origen WxH y un
destino (1080×1920 exportación o 720×1280 previsualización) calcula escala y
recorte exactos, más la cadena de filtros FFmpeg equivalente.

Modos:
- ``center``: recorte centrado horizontal.
- ``smart``: el centro horizontal se fija por clip (centro de masa del
  movimiento — aproximación honesta; el seguimiento de rostros llega en la
  Fase 5).
- ``blur``: contenido completo encajado + fondo desenfocado que llena 9:16.
- ``manual``: como center/smart pero con offsets del usuario (-100..100 % del
  margen horizontal/vertical).

Nunca se recorta automáticamente si el modo ``blur`` protege la composición.
"""

from __future__ import annotations

from dataclasses import dataclass

EXPORT_WIDTH = 1080
EXPORT_HEIGHT = 1920
PREVIEW_WIDTH = 720
PREVIEW_HEIGHT = 1280

REFRAME_MODES = ("center", "smart", "blur", "manual")


@dataclass
class ReframePlan:
    """Plan de reencuadre calculado (todo en píxeles del espacio escalado)."""

    mode: str
    src_width: int
    src_height: int
    dst_width: int
    dst_height: int
    x_offset: float = 0.0  # -100..100 (% del margen horizontal)
    y_offset: float = 0.0
    scale_width: int = 0
    scale_height: int = 0
    crop_x: int = 0
    crop_y: int = 0
    crop_width: int = 0
    crop_height: int = 0
    smart_center: float | None = None  # 0..1 dentro del fotograma fuente

    def validate(self) -> None:
        if self.mode not in REFRAME_MODES:
            raise ValueError(f"Modo de reencuadre inválido: {self.mode}")
        if not (-100 <= self.x_offset <= 100) or not (-100 <= self.y_offset <= 100):
            raise ValueError("Los offsets deben estar entre -100 y 100.")
        if self.src_width <= 0 or self.src_height <= 0:
            raise ValueError("Dimensiones de origen inválidas.")

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "src_width": self.src_width,
            "src_height": self.src_height,
            "dst_width": self.dst_width,
            "dst_height": self.dst_height,
            "x_offset": self.x_offset,
            "y_offset": self.y_offset,
            "scale_width": self.scale_width,
            "scale_height": self.scale_height,
            "crop_x": self.crop_x,
            "crop_y": self.crop_y,
            "crop_width": self.crop_width,
            "crop_height": self.crop_height,
            "smart_center": self.smart_center,
        }


def compute_plan(
    src_width: int,
    src_height: int,
    *,
    dst_width: int = EXPORT_WIDTH,
    dst_height: int = EXPORT_HEIGHT,
    mode: str = "center",
    x_offset: float = 0.0,
    y_offset: float = 0.0,
    smart_center: float | None = None,
) -> ReframePlan:
    """Calcula el plan completo (escala + recorte) para llegar a dst WxH."""
    plan = ReframePlan(
        mode=mode,
        src_width=int(src_width),
        src_height=int(src_height),
        dst_width=int(dst_width),
        dst_height=int(dst_height),
        x_offset=min(100.0, max(-100.0, float(x_offset))),
        y_offset=min(100.0, max(-100.0, float(y_offset))),
        smart_center=smart_center,
    )
    plan.validate()

    # Escala para CUBRIR el destino (el exceso se recorta).
    scale = max(plan.dst_width / plan.src_width, plan.dst_height / plan.src_height)
    plan.scale_width = int(round(plan.src_width * scale))
    plan.scale_height = int(round(plan.src_height * scale))
    slack_x = max(0, plan.scale_width - plan.dst_width)
    slack_y = max(0, plan.scale_height - plan.dst_height)

    if mode in ("center", "manual"):
        base_x = slack_x / 2
    elif mode == "smart":
        center = 0.5 if smart_center is None else min(1.0, max(0.0, float(smart_center)))
        base_x = (plan.scale_width * center) - plan.dst_width / 2
    else:  # blur: sin recorte real
        base_x = 0.0

    x = base_x + (slack_x / 2) * (plan.x_offset / 100.0) if mode != "smart" else base_x + (slack_x / 2) * (plan.x_offset / 100.0)
    x = min(max(0.0, x), slack_x)
    y = (slack_y / 2) + (slack_y / 2) * (plan.y_offset / 100.0)
    y = min(max(0.0, y), slack_y)

    plan.crop_x = int(round(x))
    plan.crop_y = int(round(y))
    plan.crop_width = plan.dst_width
    plan.crop_height = plan.dst_height
    return plan


def motion_center_of_mass(
    motion_samples: list[tuple[float, float]],
    clip_start: float,
    clip_end: float,
) -> float | None:
    """Centro temporal de masa del movimiento → posición horizontal relativa.

    En la Fase 3 el movimiento se mide por fotograma completo (sin posición
    horizontal), así que el modo ``smart`` de esta fase usa el centro de masa
    TEMPORAL como estimación conservadora (0,5 si no hay datos).
    """
    values = [(ts, value) for ts, value in motion_samples if clip_start <= ts <= clip_end]
    if not values:
        return None
    total = sum(value for _, value in values)
    if total <= 0:
        return None
    weighted = sum((ts - clip_start) * value for ts, value in values)
    return min(1.0, max(0.0, weighted / (total * max(0.001, clip_end - clip_start))))


def _escape_filter_path(path: str) -> str:
    """Escapa una ruta de Windows para un filtro FFmpeg (ass=...)."""
    normalized = path.replace("\\", "/")
    normalized = normalized.replace(":", "\\:")
    return normalized.replace("'", "\\'")


def video_filter_chain(plan: ReframePlan, *, subtitles_path: str | None = None) -> str:
    """Cadena ``-vf`` para los modos center/smart/manual."""
    plan.validate()
    chain = (
        f"scale={plan.scale_width}:{plan.scale_height},"
        f"crop={plan.crop_width}:{plan.crop_height}:{plan.crop_x}:{plan.crop_y},"
        "setsar=1"
    )
    if subtitles_path:
        chain += f",ass='{_escape_filter_path(subtitles_path)}'"
    return chain


def blur_filter_complex(plan: ReframePlan, *, subtitles_path: str | None = None) -> str:
    """``-filter_complex`` para el modo blur (encajar + fondo desenfocado)."""
    plan.validate()
    blur_radius = max(6, int(plan.dst_width * 0.03))
    base = (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={plan.dst_width}:{plan.dst_height}:force_original_aspect_ratio=increase,"
        f"crop={plan.dst_width}:{plan.dst_height},"
        f"boxblur=luma_radius={blur_radius}:luma_power=2[bgout];"
        f"[fg]scale={plan.dst_width}:{plan.dst_height}:force_original_aspect_ratio=decrease[fgout];"
        f"[bgout][fgout]overlay=(W-w)/2:(H-h)/2,setsar=1[out]"
    )
    if subtitles_path:
        base = base.replace(
            "setsar=1[out]",
            f"setsar=1,ass='{_escape_filter_path(subtitles_path)}'[out]",
        )
    return base


def build_render_filter(
    plan: ReframePlan, *, subtitles_path: str | None = None
) -> tuple[str | None, str | None]:
    """Devuelve (vf, filter_complex) según el modo (exactamente uno es None)."""
    if plan.mode == "blur":
        return None, blur_filter_complex(plan, subtitles_path=subtitles_path)
    return video_filter_chain(plan, subtitles_path=subtitles_path), None
