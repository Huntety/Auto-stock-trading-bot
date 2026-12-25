from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

root = Path(SPECPATH)
datas = [
    (str(root / "dashboard.py"), "."),
    (str(root / "configs/config.yaml"), "configs"),
    (str(root / ".streamlit/config.toml"), ".streamlit"),
]
datas += collect_data_files("streamlit", includes=["static/**"]) + copy_metadata("streamlit")
datas += collect_data_files("altair", includes=["vegalite/**/schema/*.json"])
datas += collect_data_files("lightgbm", includes=["VERSION.txt"])

analysis = Analysis(
    [str(root / "desktop.py")],
    pathex=[str(root / "src")],
    datas=datas,
    binaries=collect_dynamic_libs("lightgbm"),
    hiddenimports=[
        "trading_system.ui.dashboard",
        "streamlit.runtime.scriptrunner.magic_funcs",
        *collect_submodules("uvicorn"),
        *collect_submodules("streamlit.web.server.starlette"),
    ],
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython"],
)

exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    name="AutoStock",
    upx=False,
    console=False,
)
