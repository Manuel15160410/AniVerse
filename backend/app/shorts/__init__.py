"""Constructor inteligente de Shorts (Fase 4).

Submódulos:
- ``grouping``   : agrupa escenas contiguas relacionadas en «momentos».
- ``candidates`` : construye y puntúa candidatos a Short (0-100 explicable).
- ``subtitles``  : SRT/ASS/VTT a partir de la transcripción de la Fase 3.
- ``reframe``    : matemática del reencuadre vertical 9:16.
- ``render``     : motor FFmpeg con progreso real y cancelación.
- ``ollama_client`` : cliente local de Ollama (opcional, con guardián de VRAM).
- ``selector``   : selección final (heurística siempre; LLM opcional).
- ``service``    : orquestación del trabajo ``build_shorts`` para el TaskManager.
"""
