"""윈도우 시작 시 자동 실행을 켜고 끈다.

사용법: python autostart.py on | off

현재 사용자의 시작 프로그램 레지스트리(HKCU\\...\\Run)에 등록하며 관리자 권한은 필요 없다.
창 없이 실행되도록 pythonw.exe로 실행한다.
"""

import subprocess
import sys
import winreg
from pathlib import Path

import line_pdf_saver

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "LinePdfSaver"


def build_command():
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        sys.exit(f"pythonw.exe를 찾을 수 없습니다: {pythonw}")
    script = Path(line_pdf_saver.__file__).resolve()
    return [str(pythonw), str(script)]


def turn_on():
    # 설정이 덜 된 상태로 등록하면 부팅할 때마다 조용히 실패하므로 먼저 확인한다
    try:
        line_pdf_saver.load_config()
    except line_pdf_saver.FatalError as e:
        sys.exit(f"자동 실행을 등록하지 않았습니다.\n{e}")

    command = build_command()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command))
    print("자동 실행을 등록했습니다. 다음 로그인부터 자동으로 시작됩니다.")

    # 재부팅 없이 지금 바로 백그라운드로 시작
    subprocess.Popen(command, creationflags=subprocess.DETACHED_PROCESS)
    print("지금 백그라운드에서 실행을 시작했습니다. 상태는 line_pdf_saver.log에서 확인하세요.")


def turn_off():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
        print("자동 실행을 해제했습니다. (실행 중인 프로그램은 stop.bat으로 종료하세요)")
    except FileNotFoundError:
        print("자동 실행이 등록되어 있지 않습니다.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("on", "off"):
        sys.exit("사용법: python autostart.py on | off")
    turn_on() if sys.argv[1] == "on" else turn_off()
