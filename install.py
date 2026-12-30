"""사무실 PC 설치 스크립트. 설치 패키지의 install.bat이 같이 들어 있는 포터블 파이썬으로 실행한다.

1. 이미 실행 중인 저장기가 있으면 종료
2. 프로그램을 %USERPROFILE%\\LinePdfSaver 에 복사 (config.json의 save_dir은 이 PC의 문서\\LINE_PDF)
3. 전원 연결 시 절전 모드 끄기
4. 윈도우 시작 시 자동 실행 등록 + 바로 시작
5. 바탕화면에 저장 폴더 바로가기
6. 로그를 지켜보며 정상 시작되는지 확인
"""

import ctypes
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent
TARGET = Path.home() / "LinePdfSaver"
SKIP = {"install.py", "__pycache__", "line_pdf_saver.log"}
TOTAL_STEPS = 6


def step(n, msg):
    print(f"\n[{n}/{TOTAL_STEPS}] {msg}")


def documents_dir():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)  # 5 = 내 문서 (OneDrive로 옮겨진 경우도 반영)
    return Path(buf.value) if buf.value else Path.home() / "Documents"


def powershell(command):
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True)


def stop_running():
    powershell(
        "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and "
        "($_.CommandLine -like '*line_pdf_saver.py*' -or "
        "($_.Name -eq 'cloudflared.exe' -and $_.CommandLine -like '*--url http://127.0.0.1:*')) } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
    )
    time.sleep(1)  # 종료된 프로세스가 파일을 놓을 때까지 잠깐 대기


def copy_program():
    old_config = TARGET / "config.json"
    old_save_dir = None
    if old_config.exists():  # 재설치라면 이전에 쓰던 저장 폴더를 유지
        try:
            old_save_dir = json.loads(old_config.read_text(encoding="utf-8")).get("save_dir")
        except (OSError, json.JSONDecodeError):
            pass

    TARGET.mkdir(parents=True, exist_ok=True)
    for item in SRC.iterdir():
        if item.name in SKIP:
            continue
        if item.is_dir():
            shutil.copytree(item, TARGET / item.name, dirs_exist_ok=True)
        else:
            shutil.copy2(item, TARGET / item.name)

    cfg = json.loads((SRC / "config.json").read_text(encoding="utf-8"))
    cfg["save_dir"] = old_save_dir or str(documents_dir() / "LINE_PDF")
    (TARGET / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    Path(cfg["save_dir"]).mkdir(parents=True, exist_ok=True)
    return Path(cfg["save_dir"])


def disable_sleep():
    ok = True
    for setting in ("standby-timeout-ac", "hibernate-timeout-ac"):
        ok &= subprocess.run(["powercfg", "/change", setting, "0"], capture_output=True).returncode == 0
    return ok


def enable_autostart():
    python = TARGET / "python" / "python.exe"
    result = subprocess.run([str(python), str(TARGET / "autostart.py"), "on"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError((result.stdout + result.stderr).strip())


def create_shortcut(save_dir):
    quoted = str(save_dir).replace("'", "''")  # PowerShell 작은따옴표 문자열 이스케이프
    result = powershell(
        "$d = [Environment]::GetFolderPath('Desktop'); "
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'LINE PDF 저장폴더.lnk')); "
        f"$s.TargetPath = '{quoted}'; $s.Save()"
    )
    return result.returncode == 0


def wait_until_ready(log_path, start_offset, timeout=240):
    """새로 쓰인 로그를 보여주면서 준비 완료/오류가 나올 때까지 기다린다."""
    deadline = time.time() + timeout
    shown = 0
    while time.time() < deadline:
        time.sleep(2)
        if not log_path.exists():
            continue
        with open(log_path, "rb") as f:
            f.seek(start_offset)
            lines = f.read().decode("utf-8", "replace").splitlines()
        for line in lines[shown:]:
            print("    " + line)
        shown = len(lines)
        text = "\n".join(lines)
        if "[오류]" in text:
            return False
        if "기다리는 중" in text or "등록된 방이 없습니다" in text:
            return True
    print("    (시간 초과: 로그 파일을 확인해주세요)")
    return False


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    print("=" * 60)
    print(" LINE PDF 자동 저장기 설치")
    print("=" * 60)

    step(1, "실행 중인 저장기가 있으면 종료합니다")
    stop_running()

    step(2, f"프로그램을 복사합니다 → {TARGET}")
    save_dir = copy_program()
    print(f"    PDF 저장 폴더: {save_dir}")

    step(3, "전원 연결 시 절전 모드를 끕니다 (절전 중에는 PDF를 받을 수 없음)")
    print("    완료" if disable_sleep() else "    변경하지 못했습니다. 설정 > 시스템 > 전원에서 직접 '안 함'으로 바꿔주세요.")

    log_path = TARGET / "line_pdf_saver.log"
    start_offset = log_path.stat().st_size if log_path.exists() else 0

    step(4, "윈도우 시작 시 자동 실행을 등록하고 지금 시작합니다")
    enable_autostart()
    print("    완료")

    step(5, "바탕화면에 'LINE PDF 저장폴더' 바로가기를 만듭니다")
    print("    완료" if create_shortcut(save_dir) else "    바로가기를 만들지 못했습니다 (동작에는 지장 없음)")

    step(6, "정상 동작을 확인합니다 (1~2분 걸릴 수 있습니다)")
    ok = wait_until_ready(log_path, start_offset)

    print("\n" + "=" * 60)
    if ok:
        print(" 설치 완료! 이제 이 창을 닫아도 됩니다.")
        print(f"  - 단톡방에 올라온 PDF는 {save_dir} 에 저장됩니다.")
        print("  - 컴퓨터를 켜고 로그인하면 자동으로 실행됩니다.")
        print("  - 다른 PC에서 같은 봇을 실행하면 이 PC는 PDF를 받지 못하니 주의하세요.")
    else:
        print(" 설치는 되었지만 시작 중 문제가 있습니다. 위 메시지를 확인해주세요.")
        print(f"  로그 파일: {log_path}")
    print("=" * 60)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\n설치 중 오류가 발생했습니다: {e}")
        sys.exit(1)
