"""Reencuadre vertical 9:16 (Fase 4).

Matemática centralizada y testeable SIN FFmpeg: dado un origen WxH y un
destino (1080×1920 exportación o 720×1280 previsualización) calcula escala y
recorte exactos, más la cadena de filtros FFmpeg equivalente.

Modos:
- ``center``: recorte centrado horizontal.
- ``smart``: el centro horizontal se fija POR PLANO según dónde se concentra el
  movimiento (``tracking.py``); el encuadre solo salta en los cambios de plano.
- ``framed``: como smart, pero dentro de un marco con barras negras arriba y
  abajo; enseña casi un 50 % más de escena y deja sitio para los textos.
- ``blur``: contenido completo encajado + fondo desenfocado que llena 9:16.
- ``manual``: como center/smart pero con offsets del usuario (-100..100 % del
  margen horizontal/vertical).

Nunca se recorta automáticamente si el modo ``blur`` protege la composición.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

#: Fuentes incluidas (Poppins, licencia OFL): iguales en cualquier equipo.
FONTS_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"

EXPORT_WIDTH = 1080
EXPORT_HEIGHT = 1920
PREVIEW_WIDTH = 720
PREVIEW_HEIGHT = 1280

REFRAME_MODES = ("center", "smart", "blur", "manual", "framed")
#: Modos que siguen la acción plano a plano (``tracking.py``).
TRACKED_MODES = ("smart", "framed")

#: Modo framed: alto y posición de la imagen respecto al vídeo 9:16.
FRAME_HEIGHT_RATIO = 0.684
FRAME_TOP_RATIO = 0.158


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
    #: Modo smart: (segundo de inicio del plano, crop_x) en orden temporal.
    crop_track: list[tuple[float, int]] = field(default_factory=list)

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


def _even(value: float) -> int:
    return int(round(value / 2)) * 2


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
    track: list[tuple[float, float]] | None = None,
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
    # (El destino es el marco, no el vídeo entero, en el modo framed.)
    box_height = _even(plan.dst_height * FRAME_HEIGHT_RATIO) if mode == "framed" else plan.dst_height
    scale = max(plan.dst_width / plan.src_width, box_height / plan.src_height)
    plan.scale_width = int(round(plan.src_width * scale))
    plan.scale_height = int(round(plan.src_height * scale))
    slack_x = max(0, plan.scale_width - plan.dst_width)
    slack_y = max(0, plan.scale_height - box_height)

    def crop_x_for(center: float | None) -> int:
        if center is None:
            base_x = slack_x / 2
        else:
            base_x = plan.scale_width * min(1.0, max(0.0, float(center))) - plan.dst_width / 2
        x = base_x + (slack_x / 2) * (plan.x_offset / 100.0)
        return int(round(min(max(0.0, x), slack_x)))

    y = (slack_y / 2) + (slack_y / 2) * (plan.y_offset / 100.0)
    y = min(max(0.0, y), slack_y)

    if mode in TRACKED_MODES:
        plan.crop_track = [(float(start), crop_x_for(center)) for start, center in track or []]
        plan.crop_x = plan.crop_track[0][1] if plan.crop_track else crop_x_for(smart_center)
    elif mode == "blur":  # sin recorte real
        plan.crop_x = 0
    else:
        plan.crop_x = crop_x_for(None)
    plan.crop_y = int(round(y))
    plan.crop_width = plan.dst_width
    plan.crop_height = box_height
    return plan


def _escape_filter_path(path: str) -> str:
    """Escapa una ruta de Windows para un filtro FFmpeg (ass=...)."""
    normalized = path.replace("\\", "/")
    normalized = normalized.replace(":", "\\:")
    # Dentro de comillas simples no hay escapes: cerrar, escapar y reabrir.
    return normalized.replace("'", "'\\\\\\''")


def _crop_x_expression(plan: ReframePlan) -> str:
    """``x`` del filtro crop: constante, o escalonada en cada cambio de plano."""
    if len(plan.crop_track) < 2:
        return str(plan.crop_x)
    terms = [str(plan.crop_track[0][1])]
    for (_, previous), (start, current) in zip(plan.crop_track, plan.crop_track[1:]):
        terms.append(f"{current - previous:+d}*gte(t,{start:.3f})")
    return "'" + "".join(terms) + "'"


def _finishing_filters(
    subtitles_path: str | None, color: str | None, extra_filters: list[str] | None
) -> str:
    """Color → subtítulos (para no teñirlos) → velocidad y fundidos."""
    filters = ["setsar=1"]
    if color:
        filters.append(color)
    if subtitles_path:
        filters.append(
            f"ass='{_escape_filter_path(subtitles_path)}'"
            f":fontsdir='{_escape_filter_path(str(FONTS_DIR))}'"
        )
    return ",".join([*filters, *(extra_filters or [])])


def video_filter_chain(
    plan: ReframePlan,
    *,
    subtitles_path: str | None = None,
    color: str | None = None,
    extra_filters: list[str] | None = None,
) -> str:
    """Cadena ``-vf`` para los modos center/smart/manual."""
    plan.validate()
    chain = (
        f"scale={plan.scale_width}:{plan.scale_height},"
        f"crop={plan.crop_width}:{plan.crop_height}:{_crop_x_expression(plan)}:{plan.crop_y},"
    )
    if plan.mode == "framed":
        top = _even(plan.dst_height * FRAME_TOP_RATIO)
        # Antes del pad: el realce y el color no deben tocar las barras.
        chain += f"{color}," if color else ""
        chain += f"pad={plan.dst_width}:{plan.dst_height}:0:{top}:black,"
        color = None
    return chain + _finishing_filters(subtitles_path, color, extra_filters)


def blur_filter_complex(
    plan: ReframePlan,
    *,
    subtitles_path: str | None = None,
    color: str | None = None,
    extra_filters: list[str] | None = None,
) -> str:
    """``-filter_complex`` para el modo blur (encajar + fondo desenfocado)."""
    plan.validate()
    blur_radius = max(6, int(plan.dst_width * 0.03))
    base = (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={plan.dst_width}:{plan.dst_height}:force_original_aspect_ratio=increase,"
        f"crop={plan.dst_width}:{plan.dst_height},"
        f"boxblur=luma_radius={blur_radius}:luma_power=2[bgout];"
        f"[fg]scale={plan.dst_width}:{plan.dst_height}:force_original_aspect_ratio=decrease[fgout];"
        f"[bgout][fgout]overlay=(W-w)/2:(H-h)/2,"
    )
    return base + _finishing_filters(subtitles_path, color, extra_filters) + "[out]"


def build_render_filter(
    plan: ReframePlan,
    *,
    subtitles_path: str | None = None,
    color: str | None = None,
    extra_filters: list[str] | None = None,
) -> tuple[str | None, str | None]:
    """Devuelve (vf, filter_complex) según el modo (exactamente uno es None)."""
    options = {"subtitles_path": subtitles_path, "color": color, "extra_filters": extra_filters}
    if plan.mode == "blur":
        return None, blur_filter_complex(plan, **options)
    return video_filter_chain(plan, **options), None
