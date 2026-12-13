"""Motor de análisis de anime (Fase 3).

Señales multimodales 100% locales:
- Escenas: TransNetV2 (ONNX, MIT) con respaldo PySceneDetect (BSD-3).
- Visión: WD14 wd-vit-tagger-v3 (Apache-2.0) y SigLIP base (Apache-2.0).
- Movimiento: OpenCV (Apache-2.0).
- Audio: RMS/onset con NumPy + Silero VAD (MIT) + faster-whisper (MIT).

Todo se ejecuta de forma secuencial (un modelo cargado a la vez) con
medición y liberación explícita de VRAM.
"""
