"""사무실 PC용 설치 패키지(zip)를 만든다.

현재 config.json(봇 토큰, 등록된 방)이 그대로 들어가므로, 방을 추가하는 등 설정을 바꾼 뒤에는 다시 실행하면 된다.
결과물: dist/LinePdfSaver_Setup.zip  (포터블 파이썬, cloudflared 포함 → 받는 PC에 아무것도 설치할 필요 없음)

사용법: python build_installer.py
"""

import shutil
import urllib.request
import zipfile
from pathlib import Path

import line_pdf_saver

PY_VERSION = "3.12.10"
EMBED_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
PKG = DIST / "LinePdfSaver_Setup"
APP = PKG / "app"
APP_FILES = [
    "line_pdf_saver.py", "autostart.py", "install.py", "config.json",
    "run.bat", "stop.bat", "autostart_on.bat", "autostart_off.bat",
]

INSTALL_BAT = r"""@echo off
chcp 65001 > nul
cd /d "%~dp0"
if not exist "%~dp0app\python\python.exe" (
    echo.
    echo  Please extract the ZIP file first: right-click the ZIP - "Extract All",
    echo  then run install.bat inside the extracted folder.
    echo.
    pause
    exit /b 1
)
"%~dp0app\python\python.exe" "%~dp0app\install.py"
pause
"""

GUIDE = """LINE PDF 자동 저장기 - 설치 방법
==================================

1. 이 폴더 안의 install.bat 을 더블클릭합니다.
   (ZIP 파일을 열어서 바로 실행하지 말고, 반드시 '압축 풀기'를 한 뒤에 실행하세요)
2. 검은 창에서 설치가 진행되고 "설치 완료!"가 나오면 창을 닫으면 됩니다.
   - "Windows의 PC 보호" 파란 창이 뜨면 [추가 정보] → [실행]을 누르세요.

설치가 끝나면
- 단톡방에 올라온 PDF가 '문서\\LINE_PDF\\방이름' 폴더에 자동 저장됩니다.
- 바탕화면의 'LINE PDF 저장폴더' 바로가기로 열 수 있습니다.
- 컴퓨터를 켜고 로그인하면 자동으로 실행됩니다. (PC가 켜져 있어야 저장됩니다)

프로그램 위치: C:\\Users\\(사용자)\\LinePdfSaver
- 동작 확인:      line_pdf_saver.log 열어보기
- 잠시 끄기:      stop.bat
- 자동 실행 해제: autostart_off.bat 실행 후 stop.bat

주의
- 이 패키지에는 봇 비밀키가 들어 있습니다. 설치할 PC 외에는 공유하지 마세요.
- 같은 봇을 두 대의 PC에서 동시에 실행하면 나중에 켠 PC만 PDF를 받습니다.
"""


def get_python_embed():
    cached = DIST / f"python-{PY_VERSION}-embed-amd64.zip"
    if not cached.exists():
        print(f"포터블 파이썬 다운로드: {EMBED_URL}")
        with urllib.request.urlopen(EMBED_URL, timeout=120) as resp:
            cached.write_bytes(resp.read())
    target = APP / "python"
    with zipfile.ZipFile(cached) as z:
        z.extractall(target)
    # 포터블 파이썬은 ._pth 파일에 적힌 경로만 import하므로 프로그램 폴더(python의 상위)를 추가한다
    pth = next(target.glob("python*._pth"))
    pth.write_text(pth.read_text(encoding="utf-8").rstrip() + "\n..\n", encoding="utf-8")


def make_zip():
    out = DIST / "LinePdfSaver_Setup.zip"
    out.unlink(missing_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(PKG.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                z.write(path, path.relative_to(DIST))
    return out


def main():
    cfg = line_pdf_saver.load_config()  # 설정이 덜 됐으면 여기서 멈춘다
    if not cfg["save_all_chats"] and not cfg["allowed_chats"]:
        print("경고: config.json에 등록된 방(allowed_chats)이 없습니다.")

    cloudflared = line_pdf_saver.find_cloudflared()
    if not cloudflared:
        raise SystemExit("cloudflared가 이 PC에 설치되어 있어야 패키지에 넣을 수 있습니다.")

    DIST.mkdir(exist_ok=True)
    shutil.rmtree(PKG, ignore_errors=True)
    APP.mkdir(parents=True)

    for name in APP_FILES:
        shutil.copy2(ROOT / name, APP / name)
    shutil.copy2(cloudflared, APP / "cloudflared.exe")
    get_python_embed()
    (PKG / "install.bat").write_text(INSTALL_BAT.replace("\n", "\r\n"), encoding="utf-8")
    (PKG / "설치방법.txt").write_text(GUIDE.replace("\n", "\r\n"), encoding="utf-8-sig")

    out = make_zip()
    print(f"완료: {out}  ({out.stat().st_size / 1024 / 1024:.1f} MB)")
    if cfg["save_all_chats"]:
        print("봇이 들어가 있는 모든 방의 PDF를 저장하도록 설정되어 있습니다.")
    else:
        print(f"등록된 방 {len(cfg['allowed_chats'])}개가 포함되었습니다.")


if __name__ == "__main__":
    main()
