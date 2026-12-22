# PyInstaller: motor de AniVerse como carpeta autónoma (sin Python instalado).
#   pyinstaller --noconfirm aniverse-backend.spec
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, collect_submodules

datas = [("app/assets", "app/assets")]
# DirectML.dll y los proveedores; sus submódulos de conversión sobran.
binaries = collect_dynamic_libs("onnxruntime")
hiddenimports = collect_submodules("app") + collect_submodules("uvicorn")
# Traen bibliotecas nativas o datos (VAD) que el análisis estático no ve.
for package in ("faster_whisper", "ctranslate2", "tokenizers"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports

a = Analysis(
    ["run.py"],
    pathex=["."],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pytest", "torch", "tensorflow", "onnxruntime.quantization", "onnxruntime.tools", "onnxruntime.transformers"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="aniverse-backend", console=True, upx=False)
COLLECT(exe, a.binaries, a.datas, name="aniverse-backend", upx=False)
