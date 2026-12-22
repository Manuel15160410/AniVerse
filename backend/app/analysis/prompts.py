"""Catálogo de categorías semánticas y prompts multi-formulación (SigLIP).

Decisiones documentadas:
- Cada categoría tiene VARIAS formulaciones en inglés (el modelo fue entrenado
  en inglés); su puntuación es la MEDIA de las mejores k formulaciones (k=2)
  para no depender de una sola frase.
- Las etiquetas de WD14 usadas como señales de acción/efecto se FILTRAN contra
  el diccionario real del modelo (selected_tags.csv): si una etiqueta no
  existe en el vocabulario del modelo, se descarta y se registra. Nada se
  inventa.
- SigLIP NO es un detector de anime: sus valores se usan como señales
  relativas dentro de cada episodio, nunca como verdad absoluta.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SemanticCategory:
    """Categoría semántica comprensible para la interfaz (label_es)."""

    id: str
    label_es: str
    prompts: tuple[str, ...]
    # Peso en la señal de "acción/evento" de la puntuación (0-1).
    action_relevance: float = 0.5


#: 13 categorías iniciales (especificación de Fase 3), con formulaciones
#: alternativas evaluables y reemplazables sin tocar código de modelo.
SEMANTIC_CATEGORIES: tuple[SemanticCategory, ...] = (
    SemanticCategory(
        "fight", "Pelea",
        (
            "an anime fight scene",
            "two anime characters battling with fists and kicks",
            "hand to hand combat in an anime battle",
        ),
        action_relevance=1.0,
    ),
    SemanticCategory(
        "action", "Acción intensa",
        (
            "an intense action sequence in anime",
            "high speed action motion in an anime scene",
            "chaotic battle action with debris flying",
        ),
        action_relevance=0.9,
    ),
    SemanticCategory(
        "transformation", "Transformación",
        (
            "an anime character transforming with glowing energy",
            "a magical transformation sequence with light effects",
            "character powered up surrounded by an aura of light",
        ),
        action_relevance=0.9,
    ),
    SemanticCategory(
        "power_up", "Aumento de poder",
        (
            "a power up scene with an energy aura in anime",
            "a character charging energy with a screaming pose",
            "glowing energy rising around an anime character",
        ),
        action_relevance=0.9,
    ),
    SemanticCategory(
        "special_attack", "Ataque especial",
        (
            "a powerful special attack beam in anime",
            "an anime character launching an energy blast attack",
            "a signature attack with an explosion of light",
        ),
        action_relevance=1.0,
    ),
    SemanticCategory(
        "explosion", "Explosión",
        (
            "a large explosion destroying a city in anime",
            "a fiery explosion with debris in an anime scene",
            "a massive blast wave with smoke and fire",
        ),
        action_relevance=0.9,
    ),
    SemanticCategory(
        "chase", "Persecución",
        (
            "a fast paced chase scene in anime",
            "a character running away while being pursued",
            "a high speed pursuit with motion blur",
        ),
        action_relevance=0.8,
    ),
    SemanticCategory(
        "drama", "Dramático",
        (
            "a dramatic confrontation between two anime characters",
            "an intense serious conversation with emotional tension",
            "a tense standoff with determined faces",
        ),
        action_relevance=0.4,
    ),
    SemanticCategory(
        "emotional", "Emocional",
        (
            "an emotional anime scene with a crying character",
            "a sad touching moment between characters",
            "an emotional confession or farewell scene",
        ),
        action_relevance=0.2,
    ),
    SemanticCategory(
        "reveal", "Revelación",
        (
            "a suspenseful reveal in anime",
            "a shocking plot twist moment",
            "a surprised character discovering something important",
        ),
        action_relevance=0.3,
    ),
    SemanticCategory(
        "tension", "Tensión",
        (
            "a suspenseful tense scene in anime",
            "a dark ominous atmosphere with hidden danger",
            "a suspenseful moment before something happens",
        ),
        action_relevance=0.3,
    ),
    SemanticCategory(
        "visual_impact", "Visualmente impactante",
        (
            "a visually stunning anime scene with spectacular art",
            "breathtaking scenery with dramatic lighting in anime",
            "an epic beautiful wide shot of an anime scene",
        ),
        action_relevance=0.3,
    ),
    SemanticCategory(
        "no_dialogue_impact", "Impacto sin diálogo",
        (
            "an impressive anime scene without dialogue",
            "a visual storytelling moment with no words",
            "a silent but powerful anime scene",
        ),
        action_relevance=0.4,
    ),
    SemanticCategory(
        "comedy", "Comedia",
        (
            "a comedic anime scene with a funny exaggerated expression",
            "a silly humorous moment in anime",
            "characters laughing in a lighthearted scene",
        ),
        action_relevance=0.1,
    ),
)

#: Etiquetas WD14 candidatas como señales de acción/efecto. El módulo wd14
#: las intersecta con el vocabulario real del modelo y registra descartes:
#: ninguna etiqueta de esta lista se usa si no existe en selected_tags.csv.
WD14_ACTION_CANDIDATES: tuple[str, ...] = (
    "fighting_stance", "fighting", "explosion", "motion_lines", "speed_lines",
    "motion_blur", "smoke", "fire", "sword", "weapon", "gun", "magic",
    "energy", "light_rays", "debris", "dust", "sparks", "glowing", "running",
    "jumping", "flying", "punching", "kicking", "aura",
    "battle", "energy_ball", "energy_beam", "lightning", "electricity",
    "emphasis_lines", "clenched_teeth", "screaming", "shouting", "angry",
    "blood", "injury", "blood_on_face", "torn_clothes", "incoming_attack",
    "rubble", "midair", "super_saiyan", "crying", "streaming_tears",
    "surprised", "wide-eyed", "scared",
)

#: Etiquetas WD14 de contenido de escena útiles para describir la escena
#: (también filtradas contra el vocabulario real).
WD14_SCENE_CANDIDATES: tuple[str, ...] = (
    "night", "city", "school", "indoors", "outdoors", "sky", "clouds",
    "nature", "forest", "ocean", "mountain", "rain", "snow", "sunset",
    "sunrise", "building", "road", "forest_fire", "twilight",
)


def get_category(category_id: str) -> SemanticCategory | None:
    return next((c for c in SEMANTIC_CATEGORIES if c.id == category_id), None)
