@echo off
rem 打包 Windows 单文件 exe（无界面，拖放转换）。需要 Python 3.7+。
rem 用法：在仓库根目录运行 scripts\build_exe.bat，输出 dist\sut2abr.exe
cd /d "%~dp0.."
python -m pip install -r requirements.txt "pyinstaller<6" || exit /b 1
python -m PyInstaller --noconfirm --clean --onefile --console --name sut2abr ^
  --icon docs\logo.ico ^
  --exclude-module tkinter --exclude-module unittest --exclude-module pydoc ^
  sut2abr.py || exit /b 1
echo.
echo 输出：dist\sut2abr.exe